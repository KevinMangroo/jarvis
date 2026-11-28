"""JARVIS ears and mouth. Runs on the Raspberry Pi 5.

Listens for "Hey JARVIS" locally, records the command (Silero voice activity detection),
sends it to the Mac mini, plays the spoken reply. "Hey JARVIS" during thinking or speaking
cancels the current request on the Mac and starts a new one.
"""
import base64
import io
import json
import math
import os
import queue
import subprocess
import sys
import threading
import time
import uuid
import wave
from math import gcd
from pathlib import Path

import numpy as np
import requests
import sounddevice as sd
from scipy.signal import resample_poly
from openwakeword.model import Model
from openwakeword.vad import VAD

# ---------- config ----------
URL = os.environ.get("JARVIS_URL", "").rstrip("/")
TOKEN = os.environ.get("JARVIS_TOKEN", "")
MIC = os.environ.get("JARVIS_MIC", "USB")                   # substring of the mic's name
AUDIO_OUT = os.environ.get("JARVIS_AUDIO_OUT", "default")   # aplay -D device
WAKE_THRESHOLD = float(os.environ.get("JARVIS_WAKE_THRESHOLD", "0.5"))
SPEECH_THRESHOLD = float(os.environ.get("JARVIS_SPEECH_THRESHOLD", "0.5"))
END_SILENCE_S = float(os.environ.get("JARVIS_END_SILENCE", "0.9"))
RUN_DIR = Path(os.environ.get("XDG_RUNTIME_DIR", "/run/user/%d" % os.getuid()))
STATE_FILE = Path(os.environ.get("JARVIS_STATE_FILE", RUN_DIR / "jarvis_state.json"))
TRIGGER_FILE = Path(os.environ.get("JARVIS_TRIGGER_FILE", RUN_DIR / "jarvis_wake"))  # dashboard tap

RATE = 16000
CHUNK = 1280              # 80 ms at 16 kHz, what openWakeWord expects
STEP = CHUNK / RATE
MAX_COMMAND_S = 12
WAIT_FOR_SPEECH_S = 4

if not URL or not TOKEN or "PASTE" in TOKEN or "MAC_IP" in URL:
    sys.exit("Set JARVIS_URL and JARVIS_TOKEN in pi/.env")


# ---------- state shared with the dashboard (phase 2) ----------
def set_state(state: str, **extra):
    try:
        tmp = STATE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps({"state": state, "ts": time.time(), **extra}))
        tmp.replace(STATE_FILE)
    except OSError:
        pass
    print(f"[{state}]", extra or "", flush=True)


# ---------- microphone ----------
def find_mic() -> tuple[int, int]:
    inputs = [(i, d) for i, d in enumerate(sd.query_devices()) if d["max_input_channels"] > 0]
    for i, d in inputs:
        if MIC.lower() in d["name"].lower():
            return i, int(d["default_samplerate"])
    names = "\n  ".join(f"{i}: {d['name']}" for i, d in inputs) or "(none)"
    sys.exit(f"No input device matching JARVIS_MIC={MIC!r}. Available inputs:\n  {names}")


class Mic:
    """Captures at the device's native rate, hands out 16 kHz int16 chunks."""

    def __init__(self):
        self.device, self.native = find_mic()
        g = gcd(RATE, self.native)
        self.up, self.down = RATE // g, self.native // g
        self.q: queue.Queue = queue.Queue(maxsize=200)
        self.buf = np.zeros(0, dtype=np.int16)
        self.stream = sd.InputStream(device=self.device, samplerate=self.native, channels=1,
                                     dtype="int16", blocksize=int(self.native * 0.08),
                                     callback=self._cb)
        self.stream.start()
        print(f"Mic: device {self.device} ({sd.query_devices(self.device)['name']}) at {self.native} Hz", flush=True)

    def _cb(self, data, frames, t, st):
        try:
            self.q.put_nowait(data[:, 0].copy())
        except queue.Full:
            pass  # main loop stalled; drop audio rather than grow memory

    def read(self) -> np.ndarray:
        while len(self.buf) < CHUNK:
            x = self.q.get(timeout=5)
            if self.up != self.down:
                x = resample_poly(x.astype(np.float32), self.up, self.down)
                x = np.clip(x, -32768, 32767).astype(np.int16)
            self.buf = np.concatenate([self.buf, x])
        out, self.buf = self.buf[:CHUNK], self.buf[CHUNK:]
        return out

    def flush(self):
        while not self.q.empty():
            self.q.get_nowait()
        self.buf = np.zeros(0, dtype=np.int16)


# ---------- playback (streams to aplay over stdin, no temp files) ----------
class Player:
    def __init__(self):
        self.proc: subprocess.Popen | None = None
        self.lock = threading.Lock()

    def play(self, wav: bytes, wait=False):
        self.stop()
        with self.lock:
            proc = subprocess.Popen(["aplay", "-q", "-D", AUDIO_OUT, "-"],
                                    stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
            self.proc = proc

        def feed():
            try:
                proc.stdin.write(wav)
                proc.stdin.close()
            except (BrokenPipeError, ValueError, OSError):
                pass  # stopped mid-playback
        threading.Thread(target=feed, daemon=True).start()
        if wait:
            proc.wait()

    def playing(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def stop(self):
        with self.lock:
            if self.proc is not None and self.proc.poll() is None:
                self.proc.kill()
                self.proc.wait()
            self.proc = None


def tone(freqs, dur=0.12, vol=0.25) -> bytes:
    t = np.linspace(0, dur, int(22050 * dur), endpoint=False)
    sig = np.concatenate([np.sin(2 * math.pi * f * t) * np.hanning(len(t)) for f in freqs])
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(22050)
        w.writeframes((sig * vol * 32767).astype(np.int16).tobytes())
    return buf.getvalue()


CHIME_ON = tone([660, 990])
CHIME_ERR = tone([300, 200], dur=0.2)


# ---------- recording ----------
def record_command(mic: Mic, vad: VAD) -> np.ndarray | None:
    """Record until the speaker stops talking. Uses Silero VAD, so room noise level doesn't matter."""
    vad.reset_states()
    frames, started, silent, waited = [], False, 0.0, 0.0
    while True:
        x = mic.read()
        frames.append(x)
        speech = vad.predict(x, frame_size=640) >= SPEECH_THRESHOLD
        if speech:
            started, silent = True, 0.0
        elif started:
            silent += STEP
            if silent >= END_SILENCE_S:
                break
        else:
            waited += STEP
            if waited >= WAIT_FOR_SPEECH_S:
                return None
        if len(frames) * STEP >= MAX_COMMAND_S:
            break
    return np.concatenate(frames)


def to_wav(pcm: np.ndarray) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(RATE)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


# ---------- main loop ----------
def main():
    oww = Model(wakeword_models=["hey_jarvis"], inference_framework="onnx")
    vad = VAD()
    mic, player = Mic(), Player()
    session = requests.Session()
    session.headers["X-Jarvis-Token"] = TOKEN
    current = {"id": None}  # request currently allowed to speak

    try:
        h = session.get(f"{URL}/health", timeout=5).json()
        print("Mac health:", h, flush=True)
    except Exception as e:
        print("WARNING: Mac not reachable yet:", e, flush=True)

    def cancel_remote(rid: str):
        try:
            session.post(f"{URL}/cancel", json={"request_id": rid}, timeout=3)
        except Exception:
            pass

    def handle(pcm: np.ndarray, rid: str):
        set_state("thinking")
        try:
            r = session.post(f"{URL}/voice", data=to_wav(pcm), timeout=90,
                             headers={"Content-Type": "audio/wav", "X-Request-Id": rid})
            r.raise_for_status()
            out = r.json()
        except Exception as e:
            print("Request failed:", e, flush=True)
            if current["id"] == rid:
                player.play(CHIME_ERR)
                set_state("error", detail=str(e))
            return
        if current["id"] != rid or out.get("cancelled"):
            return
        if not out.get("audio"):
            set_state("idle")
            return
        set_state("speaking", transcript=out["transcript"], reply=out["reply"])
        player.play(base64.b64decode(out["audio"]), wait=True)
        if current["id"] == rid:
            current["id"] = None
            set_state("idle")

    listening = {"now": False}

    def reminder_loop():
        """Every 5 s ask the Mac for due reminders/timers or a queued morning briefing,
        and speak them when JARVIS is free."""
        while True:
            time.sleep(5)
            try:
                due = session.get(f"{URL}/reminders/due", timeout=30).json()
            except Exception:
                continue
            if not due.get("audio"):
                continue
            while listening["now"] or current["id"] is not None or player.playing():
                time.sleep(0.5)
            set_state("speaking", transcript=due.get("label", "Reminder"), reply=due["text"])
            player.play(CHIME_ON, wait=True)
            player.play(base64.b64decode(due["audio"]), wait=True)
            if current["id"] is None and not listening["now"]:
                set_state("idle")

    threading.Thread(target=reminder_loop, daemon=True).start()

    set_state("idle")
    print("Listening for 'Hey JARVIS'...", flush=True)
    TRIGGER_FILE.unlink(missing_ok=True)
    while True:
        x = mic.read()
        tapped = TRIGGER_FILE.exists()
        if tapped:
            TRIGGER_FILE.unlink(missing_ok=True)
        elif oww.predict(x)["hey_jarvis"] < WAKE_THRESHOLD:
            continue

        # Cancel anything in progress (here and on the Mac)
        old = current["id"]
        busy = old is not None or player.playing()
        current["id"] = None
        player.stop()
        if old:
            threading.Thread(target=cancel_remote, args=(old,), daemon=True).start()
        if tapped and busy:  # tapping the bloom while JARVIS is busy just stops it
            set_state("idle")
            continue
        oww.reset()
        player.play(CHIME_ON)
        time.sleep(0.3)   # let the chime finish so it isn't recorded as speech
        mic.flush()
        set_state("listening")
        listening["now"] = True
        pcm = record_command(mic, vad)
        listening["now"] = False
        oww.reset()
        mic.flush()
        if pcm is None:
            set_state("idle")
            continue
        rid = uuid.uuid4().hex[:12]
        current["id"] = rid
        threading.Thread(target=handle, args=(pcm, rid), daemon=True).start()


if __name__ == "__main__":
    main()
