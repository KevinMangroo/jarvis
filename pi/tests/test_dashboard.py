"""Dashboard server tests: runs the real HTTP server on a free port with temp files."""
import json
import socket
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest


@pytest.fixture()
def dash(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_STATE_FILE", str(tmp_path / "state.json"))
    monkeypatch.setenv("JARVIS_TRIGGER_FILE", str(tmp_path / "wake"))
    monkeypatch.setenv("JARVIS_PREFS_FILE", str(tmp_path / "prefs.json"))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dashboard"))
    sys.modules.pop("server", None)
    import server
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]
    srv = server.ThreadingHTTPServer(("127.0.0.1", port), server.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    def call(path, body=None):
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}",
                                     data=None if body is None else json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=5) as r:
            ctype = r.headers.get("Content-Type", "")
            data = r.read()
            return json.loads(data) if "json" in ctype else data.decode()
    yield server, call, tmp_path
    srv.shutdown()
    sys.path.pop(0)


def test_serves_page(dash):
    _, call, _ = dash
    assert "JARVIS" in call("/")


def test_state_offline_then_live(dash):
    _, call, tmp = dash
    assert call("/api/state") == {"state": "offline"}
    (tmp / "state.json").write_text(json.dumps({"state": "listening", "ts": 1}))
    assert call("/api/state")["state"] == "listening"


def test_prefs_defaults_validation_and_persistence(dash):
    _, call, tmp = dash
    assert call("/api/prefs")["mode"] == "auto"
    p = call("/api/prefs", {"mode": "night", "brightness": 5, "night_brightness": 500})
    assert p == {"mode": "night", "brightness": 20, "night_brightness": 100, "mail_images": True}
    assert call("/api/prefs", {"mode": "disco"})["mode"] == "night"   # invalid ignored
    assert json.loads((tmp / "prefs.json").read_text())["mode"] == "night"


def test_wake_writes_trigger(dash):
    _, call, tmp = dash
    assert call("/api/wake", {}) == {"ok": True}
    assert (tmp / "wake").exists()


def test_system_shape(dash):
    _, call, _ = dash
    s = call("/api/system")
    assert set(s) >= {"cpu", "mem", "temp", "mic", "speaker"}
    assert "ok" in s["mic"] and "ok" in s["speaker"]


def test_version_changes_when_files_change(dash):
    server, call, _ = dash
    v1 = call("/api/version")["version"]
    f = server.STATIC / "app.js"
    import os, time
    os.utime(f, (time.time() + 5, time.time() + 5))
    assert call("/api/version")["version"] > v1


def test_today_proxies_to_mac_with_token(dash, monkeypatch):
    server, call, tmp = dash
    import http.server
    seen = {}

    class Mac(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen["token"] = self.headers.get("X-Jarvis-Token")
            body = json.dumps({"calendar": {"ok": True, "events": []}}).encode()
            self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    mac = http.server.HTTPServer(("127.0.0.1", 0), Mac)
    threading.Thread(target=mac.serve_forever, daemon=True).start()
    env = tmp / ".env"
    env.write_text(f"# comment\nJARVIS_URL=http://127.0.0.1:{mac.server_port}\nJARVIS_TOKEN=secret123\n")
    monkeypatch.setattr(server, "ENV_FILE", env)
    server._today_cache.update(t=0, data=None)
    assert call("/api/today") == {"calendar": {"ok": True, "events": []}}
    assert seen["token"] == "secret123"
    mac.shutdown()


def test_today_mac_down(dash, monkeypatch):
    server, call, tmp = dash
    env = tmp / ".env"
    env.write_text("JARVIS_URL=http://127.0.0.1:9\nJARVIS_TOKEN=x\n")
    monkeypatch.setattr(server, "ENV_FILE", env)
    server._today_cache.update(t=0, data=None)
    assert "unreachable" in call("/api/today")["error"]


def test_mail_proxy_passes_params_and_token(dash, monkeypatch):
    server, call, tmp = dash
    import http.server
    seen = []

    class Mac(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.path, self.headers.get("X-Jarvis-Token")))
            body = json.dumps({"ok": True, "messages": []}).encode()
            self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    mac = http.server.HTTPServer(("127.0.0.1", 0), Mac)
    threading.Thread(target=mac.serve_forever, daemon=True).start()
    env = tmp / ".env"
    env.write_text(f"JARVIS_URL=http://127.0.0.1:{mac.server_port}\nJARVIS_TOKEN=tok9\n")
    monkeypatch.setattr(server, "ENV_FILE", env)
    assert call("/api/mail?account=google%3Awork&limit=5")["ok"] is True
    call("/api/mail/message?account=outlook&id=AAMk%2Bx%3D")
    call("/api/accounts")
    call("/api/messages/conversations")
    call("/api/messages/thread?id=12")
    assert seen[0] == ("/mail?account=google%3Awork&limit=5", "tok9")
    assert seen[1][0] == "/mail/message?account=outlook&id=AAMk%2Bx%3D"
    assert seen[2][0] == "/accounts"
    assert seen[3][0] == "/messages/conversations?limit=30"
    assert seen[4][0] == "/messages/thread?id=12&limit=60"
    mac.shutdown()


def test_mail_images_pref(dash):
    _, call, _ = dash
    assert call("/api/prefs")["mail_images"] is True
    assert call("/api/prefs", {"mail_images": False})["mail_images"] is False
    assert call("/api/prefs", {"mail_images": "yes"})["mail_images"] is False   # non-bool ignored


def test_video_stream_forwards_range(dash, monkeypatch):
    server, call, tmp = dash
    import http.server
    data = bytes(range(256)) * 8
    seen = {}

    class Mac(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen["path"], seen["range"], seen["token"] = self.path, self.headers.get("Range"), self.headers.get("X-Jarvis-Token")
            a, b = (int(x) for x in self.headers["Range"].split("=")[1].split("-"))
            chunk = data[a:b + 1]
            self.send_response(206)
            self.send_header("Content-Type", "video/mp4"); self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Range", f"bytes {a}-{b}/{len(data)}"); self.send_header("Content-Length", str(len(chunk)))
            self.end_headers(); self.wfile.write(chunk)

        def log_message(self, *a):
            pass
    mac = http.server.HTTPServer(("127.0.0.1", 0), Mac)
    threading.Thread(target=mac.serve_forever, daemon=True).start()
    env = tmp / ".env"
    env.write_text(f"JARVIS_URL=http://127.0.0.1:{mac.server_port}\nJARVIS_TOKEN=tok7\n")
    monkeypatch.setattr(server, "ENV_FILE", env)
    import inspect
    url = inspect.getclosurevars(call).nonlocals["port"]
    req = urllib.request.Request(f"http://127.0.0.1:{url}/api/messages/video?id=42", headers={"Range": "bytes=10-19"})
    with urllib.request.urlopen(req, timeout=5) as r:
        assert r.status == 206 and r.read() == data[10:20]
        assert r.headers["Content-Range"] == "bytes 10-19/2048" and r.headers["Content-Type"] == "video/mp4"
    assert seen == {"path": "/messages/video?id=42", "range": "bytes=10-19", "token": "tok7"}
    bad = urllib.request.Request(f"http://127.0.0.1:{url}/api/messages/video?id=../x")
    try:
        urllib.request.urlopen(bad, timeout=5); assert False
    except urllib.error.HTTPError as e:
        assert e.code == 400
    mac.shutdown()


def test_notifications_api_and_clear(dash, monkeypatch):
    server, call, tmp = dash
    posted = []
    monkeypatch.setattr(server, "mac_post", lambda path, body, timeout=10: posted.append((path, body)) or {"ok": True})
    phone = []
    monkeypatch.setattr(server.LISTENER, "clear_on_phone", lambda n: phone.append(n["id"]) or True)
    server.NOTES.clear()
    server.NOTES.on_new = None
    server.NOTES.add(json.dumps({"app_name": "Snapchat", "id": 5001, "title": "‎Emily", "body": "sent a Snap", "device_handle": "/d"}))
    server.NOTES.add(json.dumps({"app_name": "Instagram", "id": 5002, "title": "sam", "body": "liked your post", "device_handle": "/d"}))
    r = call("/api/notifications")
    assert [n["app"] for n in r["items"]] == ["Instagram", "Snapchat"] and r["items"][1]["title"] == "Emily"
    assert call("/api/notifications/clear", {"id": 5001}) == {"ok": True, "cleared": 1}
    assert phone == [5001] and posted == [("/notifications/remove", {"ids": [5001]})]
    assert call("/api/notifications/clear", {"all": True})["cleared"] == 1 and call("/api/notifications")["items"] == []


def test_notifications_viewed_clear_leaves_phone_alone(dash, monkeypatch):
    server, call, tmp = dash
    monkeypatch.setattr(server, "mac_post", lambda path, body, timeout=10: {"ok": True})
    phone = []
    monkeypatch.setattr(server.LISTENER, "clear_on_phone", lambda n: phone.append(n["id"]) or True)
    server.NOTES.clear(); server.NOTES.on_new = None
    for i in (7001, 7002, 7003):
        server.NOTES.add(json.dumps({"app_name": "Snapchat", "id": i, "title": "x", "body": "y", "device_handle": "/d"}))
    assert call("/api/notifications/clear", {"ids": [7001, 7002], "phone": False})["cleared"] == 2
    assert phone == [] and [n["id"] for n in call("/api/notifications")["items"]] == [7003]


def test_media_commands_queue_for_page(dash, monkeypatch):
    server, call, tmp = dash
    cmds = [{"type": "youtube", "id": "x1", "title": "t"}]
    monkeypatch.setattr(server, "mac_get", lambda path, params=None, timeout=20: {"ok": True, "command": cmds.pop(0) if cmds else None})
    monkeypatch.setattr(server.time, "sleep", lambda s: None if cmds else (_ for _ in ()).throw(StopIteration))
    try:
        server.media_loop()
    except StopIteration:
        pass
    assert call("/api/media/next")["command"]["id"] == "x1" and call("/api/media/next")["command"] is None


def test_pi_link_parses_iw(dash, monkeypatch):
    server, call, tmp = dash
    iw = ("Connected to aa:bb:cc:dd:ee:ff (on wlan0)\n\tSSID: MySpectrumWiFi\n\tfreq: 5180.0\n"
          "\trx bitrate: 390.0 MBit/s\n\tsignal: -61 dBm\n\ttx bitrate: 433.3 MBit/s\n")

    class R:
        def __init__(self, out): self.stdout = out
    monkeypatch.setattr(server.subprocess, "run", lambda cmd, **k: R(iw if cmd[0] == "iw" else ""))
    link = server.pi_link()
    assert link == {"connected": True, "kind": "wifi", "ssid": "MySpectrumWiFi", "signal": -61, "quality": "good",
                    "band": "5 GHz", "rate": "433.3", "rx_rate": "390.0"}
