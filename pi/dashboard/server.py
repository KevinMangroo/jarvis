"""JARVIS dashboard backend. Runs on the Pi, serves the touchscreen page on localhost only.

Endpoints:
  GET  /api/state    voice client state (idle, listening, thinking, speaking, error) + last exchange
  GET  /api/system   mic, speaker, Pi CPU/RAM/temperature
  GET  /api/prefs    saved display prefs (theme mode, brightness)
  POST /api/prefs    update prefs
  POST /api/wake     tap-to-talk: tells the voice client to start listening (or cancel)
Standard library only.
"""
import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATIC = HERE / "static"
RUN_DIR = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"))
STATE_FILE = Path(os.environ.get("JARVIS_STATE_FILE", RUN_DIR / "jarvis_state.json"))
TRIGGER_FILE = Path(os.environ.get("JARVIS_TRIGGER_FILE", RUN_DIR / "jarvis_wake"))
PREFS_FILE = Path(os.environ.get("JARVIS_PREFS_FILE", HERE / "prefs.json"))
PORT = int(os.environ.get("JARVIS_DASHBOARD_PORT", "8080"))

ENV_FILE = Path(os.environ.get("JARVIS_ENV_FILE", HERE.parent / ".env"))


def mac_config() -> tuple[str, str]:
    """Mac address and token, read from the voice client's .env so they live in one place."""
    env = {}
    try:
        for line in ENV_FILE.read_text().splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    except OSError:
        pass
    return env.get("JARVIS_URL", "").rstrip("/"), env.get("JARVIS_TOKEN", "")


_today_cache = {"t": 0.0, "data": None}


def today_data() -> dict:
    """Calendar, email, alerts and reminders from the Mac. Cached 60 s."""
    if _today_cache["data"] and time.time() - _today_cache["t"] < 60:
        return _today_cache["data"]
    url, token = mac_config()
    if not url:
        return {"error": "Mac not configured"}
    try:
        req = urllib.request.Request(f"{url}/dashboard", headers={"X-Jarvis-Token": token})
        with urllib.request.urlopen(req, timeout=20) as r:
            data = json.loads(r.read())
    except Exception as e:
        return _today_cache["data"] or {"error": f"Mac unreachable: {e}"}
    _today_cache.update(t=time.time(), data=data)
    return data


def mac_get(path: str, params: dict | None = None, timeout: float = 20) -> dict:
    """GET from the Mac with the token added here, so the page itself never holds it."""
    url, token = mac_config()
    if not url:
        return {"ok": False, "error": "Mac not configured"}
    q = ("?" + urllib.parse.urlencode(params)) if params else ""
    try:
        req = urllib.request.Request(f"{url}{path}{q}", headers={"X-Jarvis-Token": token})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except Exception as e:
        return {"ok": False, "error": f"Mac unreachable: {e}"}


def mac_post(path: str, body: dict, timeout: float = 10) -> dict:
    url, token = mac_config()
    if not url:
        return {"ok": False, "error": "Mac not configured"}
    try:
        req = urllib.request.Request(f"{url}{path}", data=json.dumps(body).encode(), method="POST",
                                     headers={"X-Jarvis-Token": token, "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except Exception as e:
        return {"ok": False, "error": f"Mac unreachable: {e}"}


DEFAULT_PREFS = {"mode": "auto", "brightness": 100, "night_brightness": 60, "mail_images": True}
VALID_MODES = {"auto", "day", "night"}
prefs_lock = threading.Lock()


# ---------- prefs ----------
def load_prefs() -> dict:
    try:
        return {**DEFAULT_PREFS, **json.loads(PREFS_FILE.read_text())}
    except (OSError, ValueError):
        return dict(DEFAULT_PREFS)


def save_prefs(update: dict) -> dict:
    with prefs_lock:
        p = load_prefs()
        if update.get("mode") in VALID_MODES:
            p["mode"] = update["mode"]
        if isinstance(update.get("mail_images"), bool):
            p["mail_images"] = update["mail_images"]
        for key in ("brightness", "night_brightness"):
            if key in update:
                p[key] = max(20, min(100, int(update[key])))
        tmp = PREFS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(p))
        tmp.replace(PREFS_FILE)
        return p


# ---------- voice state ----------
def read_state() -> dict:
    try:
        s = json.loads(STATE_FILE.read_text())
    except (OSError, ValueError):
        return {"state": "offline"}
    return s


# ---------- system ----------
_cpu_prev = None


def cpu_percent() -> float | None:
    global _cpu_prev
    try:
        fields = [int(x) for x in Path("/proc/stat").read_text().split("\n")[0].split()[1:]]
    except OSError:
        return None
    idle, total = fields[3] + fields[4], sum(fields)
    prev, _cpu_prev = _cpu_prev, (idle, total)
    if not prev or total == prev[1]:
        return None
    return round(100 * (1 - (idle - prev[0]) / (total - prev[1])), 1)


def mem_percent() -> float | None:
    try:
        info = dict(re.findall(r"(\w+):\s+(\d+)", Path("/proc/meminfo").read_text()))
        return round(100 * (1 - int(info["MemAvailable"]) / int(info["MemTotal"])), 1)
    except (OSError, KeyError):
        return None


def cpu_temp() -> float | None:
    try:
        return round(int(Path("/sys/class/thermal/thermal_zone0/temp").read_text()) / 1000, 1)
    except (OSError, ValueError):
        return None


def run(cmd: list[str]) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=2).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def speaker_status() -> dict:
    out = run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"])  # "Volume: 0.85 [MUTED]"
    m = re.search(r"Volume:\s*([\d.]+)", out)
    if not m:
        return {"ok": False}
    return {"ok": True, "volume": round(float(m.group(1)) * 100), "muted": "MUTED" in out}


def mic_status() -> dict:
    present = "USB" in run(["arecord", "-l"])
    active = run(["systemctl", "--user", "is-active", "jarvis-voice"]).strip() == "active"
    return {"ok": present and active, "present": present, "listening_service": active}


_sys_cache = {"t": 0.0, "data": None}


def system_status() -> dict:
    now = time.time()
    if _sys_cache["data"] and now - _sys_cache["t"] < 4:
        return _sys_cache["data"]
    data = {"cpu": cpu_percent(), "mem": mem_percent(), "temp": cpu_temp(),
            "mic": mic_status(), "speaker": speaker_status()}
    _sys_cache.update(t=now, data=data)
    return data


# ---------- iPhone notifications (ancs4linux) ----------
import notify  # noqa: E402

# ---------- This Pi's own network link (the Mac measures the rest) ----------
def pi_link() -> dict:
    def run(*cmd):
        try:
            return subprocess.run(cmd, capture_output=True, text=True, timeout=3).stdout
        except Exception:
            return ""
    out = run("iw", "dev", "wlan0", "link")
    if "Connected to" in out:
        def f(rx):
            m = re.search(rx, out)
            return m.group(1) if m else None
        sig = f(r"signal:\s*(-?\d+)")
        freq = f(r"freq:\s*([\d.]+)")
        signal = int(sig) if sig else None
        band = None
        if freq:
            fz = float(freq)
            band = "6 GHz" if fz >= 5925 else "5 GHz" if fz >= 4900 else "2.4 GHz"
        q = ("unknown" if signal is None else "excellent" if signal >= -55 else "good" if signal >= -67
             else "fair" if signal >= -75 else "poor")
        return {"connected": True, "kind": "wifi", "ssid": f(r"SSID:\s*(.+)") or "", "signal": signal, "quality": q,
                "band": band, "rate": f(r"tx bitrate:\s*([\d.]+)"), "rx_rate": f(r"rx bitrate:\s*([\d.]+)")}
    if "state UP" in run("ip", "link", "show", "eth0"):
        return {"connected": True, "kind": "ethernet"}
    return {"connected": False}


# Voice commands for the screen (play/stop video) come from the Mac. The server polls, the page
# reads them locally, so commands aren't lost while the page's timers are throttled.
_media_cmds: list[dict] = []
_media_lock = threading.Lock()


def media_loop():
    while True:
        time.sleep(3)
        r = mac_get("/media/next", timeout=5)
        cmd = r.get("command") if isinstance(r, dict) else None
        if not cmd:
            continue
        with _media_lock:
            _media_cmds.append(cmd)
            del _media_cmds[:-3]


def next_media_cmd() -> dict:
    with _media_lock:
        return {"ok": True, "command": _media_cmds.pop(0) if _media_cmds else None}


def _forward_to_mac(n: dict):
    """The Mac keeps a copy so voice ("did anyone Snap me?") and the briefing can use it."""
    threading.Thread(target=mac_post, args=("/notifications/push", {k: n[k] for k in ("id", "app", "title", "body", "ts")}),
                     daemon=True).start()


def _removed_on_mac(nid: int):
    threading.Thread(target=mac_post, args=("/notifications/remove", {"ids": [nid]}), daemon=True).start()


NOTES = notify.NotificationStore(on_new=_forward_to_mac, on_removed=_removed_on_mac)
LISTENER = notify.Listener(NOTES)


# ---------- HTTP ----------
class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=str(STATIC), **k)

    def log_message(self, *a):
        pass  # quiet; the page polls every second

    def send_json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        try:
            return json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return {}

    def do_GET(self):
        route = urllib.parse.urlparse(self.path)
        qs = {k: v[0] for k, v in urllib.parse.parse_qs(route.query).items()}
        if route.path == "/api/notifications":
            return self.send_json({"ok": LISTENER.error is None, "error": LISTENER.error, "items": NOTES.list()})
        if route.path == "/api/messages/video":
            return self.stream_video(qs.get("id", ""))
        if route.path == "/api/messages/conversations":
            return self.send_json(mac_get("/messages/conversations", {"limit": qs.get("limit", "30")}))
        if route.path == "/api/messages/thread":
            return self.send_json(mac_get("/messages/thread", {"id": qs.get("id", ""), "limit": qs.get("limit", "60")}, timeout=40))
        if route.path == "/api/youtube/search":
            return self.send_json(mac_get("/youtube/search", {"q": qs.get("q", ""), "limit": qs.get("limit", "12")}))
        if route.path == "/api/media/next":
            return self.send_json(next_media_cmd())
        if route.path == "/api/stocks":
            return self.send_json(mac_get("/stocks", {"symbol": qs.get("symbol", "")}, timeout=30))
        if route.path == "/api/network":
            r = mac_get("/network", {"hours": qs.get("hours", "24")}, timeout=10)
            if isinstance(r, dict):
                r["pi"] = pi_link()
            return self.send_json(r)
        if route.path == "/api/accounts":
            return self.send_json(mac_get("/accounts", timeout=10))
        if route.path == "/api/mail":
            return self.send_json(mac_get("/mail", {"account": qs.get("account", ""), "limit": qs.get("limit", "20")}))
        if route.path == "/api/mail/message":
            return self.send_json(mac_get("/mail/message", {"account": qs.get("account", ""), "id": qs.get("id", "")}))
        if self.path == "/api/state":
            return self.send_json(read_state())
        if self.path == "/api/system":
            return self.send_json(system_status())
        if self.path == "/api/prefs":
            return self.send_json(load_prefs())
        if self.path == "/api/today":
            return self.send_json(today_data())
        if self.path == "/api/version":
            # Changes whenever a page file changes, so the open page reloads itself after a deploy
            return self.send_json({"version": max(f.stat().st_mtime for f in STATIC.rglob("*") if f.is_file())})
        return super().do_GET()

    def stream_video(self, vid: str):
        """Pass a video through from the Mac, forwarding Range so the player can seek."""
        url, token = mac_config()
        if not url or not vid.isdigit():
            return self.send_json({"error": "bad request"}, 400)
        headers = {"X-Jarvis-Token": token}
        if self.headers.get("Range"):
            headers["Range"] = self.headers["Range"]
        req = urllib.request.Request(f"{url}/messages/video?id={vid}", headers=headers)
        try:
            # First play may wait while the Mac converts the video
            resp = urllib.request.urlopen(req, timeout=320)
        except urllib.error.HTTPError as e:
            return self.send_json({"error": e.read().decode(errors="replace")[:300]}, e.code)
        except Exception as e:
            return self.send_json({"error": f"Mac unreachable: {e}"}, 502)
        with resp:
            self.send_response(resp.status)
            for h in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges"):
                if resp.headers.get(h):
                    self.send_header(h, resp.headers[h])
            self.end_headers()
            try:
                shutil.copyfileobj(resp, self.wfile, 256 * 1024)
            except (BrokenPipeError, ConnectionResetError):
                pass   # player seeked or closed; normal

    def do_POST(self):
        if self.path == "/api/prefs":
            return self.send_json(save_prefs(self.read_json()))
        if self.path in ("/api/messages/seen", "/api/mail/seen"):
            _today_cache.update(t=0.0)          # Today panel should reflect it right away
            return self.send_json(mac_post(self.path[4:], self.read_json()))
        if self.path == "/api/notifications/clear":
            body = self.read_json()
            if body.get("all"):
                gone = NOTES.clear()
            else:
                ids = body.get("ids") or [body.get("id", 0)]
                gone = [n for n in (NOTES.remove(int(i)) for i in ids) if n]
            if body.get("phone", True):        # clear on the iPhone too (viewed-and-left clears the Pi only)
                for n in gone:
                    LISTENER.clear_on_phone(n)
            if gone:
                mac_post("/notifications/remove", {"ids": [n["id"] for n in gone]})
            return self.send_json({"ok": True, "cleared": len(gone)})
        if self.path in ("/api/stocks/add", "/api/stocks/remove"):
            return self.send_json(mac_post(self.path[4:], self.read_json(), timeout=20))
        if self.path == "/api/network/devices/ack":
            _today_cache.update(t=0.0)
            return self.send_json(mac_post("/network/devices/ack", {}, timeout=10))
        if self.path == "/api/network/speedtest":
            return self.send_json(mac_post("/network/speedtest", {}, timeout=10))
        if self.path == "/api/wake":
            TRIGGER_FILE.write_text(str(time.time()))
            return self.send_json({"ok": True})
        self.send_json({"error": "not found"}, 404)

    def end_headers(self):
        if not self.path.startswith("/api/"):
            self.send_header("Cache-Control", "no-cache")
        super().end_headers()


def main():
    cpu_percent()  # prime the CPU sampler
    LISTENER.start()
    threading.Thread(target=media_loop, daemon=True).start()
    # Localhost only: nothing else on the network can reach the dashboard API
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"Dashboard on http://127.0.0.1:{PORT}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
