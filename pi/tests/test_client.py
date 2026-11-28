"""Pi client tests with the mic, aplay and speech detector faked.
Run:  cd pi && .venv/bin/pip install pytest && .venv/bin/python -m pytest -q
Real hardware is checked by test_audio.sh, not here.
"""
import os
import stat
import sys
import tempfile
import time
import types
from pathlib import Path

import numpy as np
import pytest


@pytest.fixture()
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_URL", "http://10.0.0.2:8765")
    monkeypatch.setenv("JARVIS_TOKEN", "t" * 32)
    monkeypatch.setenv("JARVIS_STATE_FILE", str(tmp_path / "state.json"))
    sd = types.ModuleType("sounddevice")
    sd.devices = [{"name": "HDMI", "max_input_channels": 0, "default_samplerate": 48000},
                  {"name": "Built-in", "max_input_channels": 2, "default_samplerate": 44100}]
    sd.query_devices = lambda *a, **k: sd.devices
    monkeypatch.setitem(sys.modules, "sounddevice", sd)
    # Fake aplay: swallows stdin slowly, like real playback
    bindir = tmp_path / "bin"; bindir.mkdir()
    fake = bindir / "aplay"
    fake.write_text("#!/bin/sh\nwhile read -r _; do sleep 0.05; done\nsleep 0.3\n")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    sys.modules.pop("client", None)
    import client as c
    yield c
    sys.path.pop(0)


def test_missing_mic_fails_loudly(client, monkeypatch):
    monkeypatch.setattr(client, "MIC", "USB")
    with pytest.raises(SystemExit) as e:
        client.find_mic()
    assert "Built-in" in str(e.value)   # lists what IS available


def test_finds_named_mic(client, monkeypatch):
    monkeypatch.setattr(client, "MIC", "built")
    assert client.find_mic() == (1, 44100)


def test_playback_leaves_no_files_and_stops(client):
    before = set(os.listdir(tempfile.gettempdir()))
    p = client.Player()
    p.play(client.tone([440], dur=2.0) + b"\n" * 200)
    time.sleep(0.2)
    assert p.playing()
    p.stop()
    assert not p.playing()
    assert set(os.listdir(tempfile.gettempdir())) - before == set()


class FakeMic:
    def __init__(self, pattern):   # pattern: list of bools, speech or not, per 80 ms chunk
        self.pattern = list(pattern)

    def read(self):
        speech = self.pattern.pop(0) if self.pattern else False
        return np.full(1280, 1000 if speech else 0, np.int16)


class FakeVAD:
    def reset_states(self):
        pass

    def predict(self, x, frame_size=640):
        return 0.9 if x[0] else 0.05


def test_records_until_silence(client):
    pcm = client.record_command(FakeMic([False] * 5 + [True] * 20 + [False] * 30), FakeVAD())
    n = len(pcm) // 1280
    # 5 lead-in + 20 speech + ~0.9 s of silence (12 chunks)
    assert 36 <= n <= 38


def test_no_speech_gives_up(client):
    assert client.record_command(FakeMic([False] * 100), FakeVAD()) is None


def test_long_speech_is_capped(client):
    pcm = client.record_command(FakeMic([True] * 500), FakeVAD())
    assert len(pcm) / 16000 <= client.MAX_COMMAND_S + 0.1
