"""Morning briefing trigger (iPhone alarm Shortcut), announcements, phone notifications, Google sign-in expiry."""
import json
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_server import srv, TOKEN  # noqa: F401,E402


@pytest.fixture()
def b(srv, monkeypatch):
    server, client = srv
    import integrations as ix
    ix.clear_cache()
    state = {"now": datetime(2026, 11, 16, 7, 5, tzinfo=ix.TZ)}       # Monday 7:05 AM
    monkeypatch.setattr(ix, "now", lambda: state["now"])
    monkeypatch.setattr(ix, "weather", lambda: {"ok": True, "now": {"temp": 41}})
    monkeypatch.setattr(ix, "weather_alerts", lambda: {"ok": True, "alerts": []})
    server.announcements.clear()
    return server, client, ix, state


def run_sync(monkeypatch, server):
    """Run the background briefing inline so tests are deterministic."""
    class T:
        def __init__(self, target, daemon=True): self.target = target
        def start(self): self.target()
    monkeypatch.setattr(server.threading, "Thread", T)


def test_alarm_trigger_queues_briefing_once(b, monkeypatch):
    server, client, ix, state = b
    run_sync(monkeypatch, server)
    monkeypatch.setattr(server, "ask_llm", lambda text, rid=None: "Good morning Kevin. 41 degrees and clear.")
    r = client.post("/briefing/trigger", params={"source": "alarm"})
    assert r.json() == {"ok": True, "started": True}
    due = client.get("/reminders/due").json()
    assert due["label"] == "Good morning" and due["text"].startswith("Good morning Kevin") and due["audio"]
    assert client.get("/reminders/due").json() == {"items": []}
    # second alarm the same morning: ignored
    assert client.post("/briefing/trigger").json()["reason"] == "already briefed today"
    # manual trigger still works
    assert client.post("/briefing/trigger", params={"source": "manual"}).json()["started"] is True


def test_alarm_outside_morning_ignored(b):
    server, client, ix, state = b
    state["now"] = datetime(2026, 11, 16, 15, 0, tzinfo=ix.TZ)
    assert client.post("/briefing/trigger").json() == {"ok": True, "started": False, "reason": "outside morning hours"}


def test_trigger_needs_token_and_home_network(b, monkeypatch):
    server, client, ix, state = b
    assert client.post("/briefing/trigger", headers={"X-Jarvis-Token": "x" * 32}).status_code == 401
    # pretend the request came from the internet
    from starlette.requests import Request
    monkeypatch.setattr(Request, "client", property(lambda self: type("C", (), {"host": "8.8.8.8"})()))
    assert client.post("/briefing/trigger").status_code == 403


def test_phone_notifications_push_tool_remove(b):
    server, client, ix, state = b
    now = time.time()
    client.post("/notifications/push", json={"id": 7, "app": "Snapchat", "title": "Emily", "body": "sent you a Snap", "ts": now})
    client.post("/notifications/push", json={"id": 8, "app": "Instagram", "title": "sam", "body": "liked your post", "ts": now})
    client.post("/notifications/push", json={"id": 7, "app": "Snapchat", "title": "Emily", "body": "sent you 2 Snaps", "ts": now})
    snaps = json.loads(server.tool_get_notifications(app="snap"))
    assert snaps["count"] == 1 and snaps["notifications"][0]["text"] == "sent you 2 Snaps"
    client.post("/notifications/remove", json={"ids": [8]})
    assert json.loads(server.tool_get_notifications())["count"] == 1
    p = server.briefing_payload()
    assert p["phone_notifications"]["count"] == 1 and p["phone_notifications"]["latest"][0]["app"] == "Snapchat"


def test_google_signin_expiry_warnings(b):
    server, client, ix, state = b
    ix.GOOGLE_DIR.mkdir(parents=True, exist_ok=True)
    (ix.GOOGLE_DIR / "personal.json").write_text("{}")
    (ix.GOOGLE_DIR / "work.json").write_text("{}")
    signed = state["now"] - timedelta(days=6, hours=10)            # expires in 14 hours
    (ix.GOOGLE_DIR / "personal.issued").write_text(str(signed.timestamp()))
    (ix.GOOGLE_DIR / "work.issued").write_text(str((state["now"] - timedelta(days=1)).timestamp()))
    w = ix.signin_warnings()
    assert w == ["Google personal signs out 9:05 PM today. Re-run google_auth.py personal on the Mac."]
    state["now"] += timedelta(days=1)
    assert ix.signin_warnings()[0] == "Google personal is signed out. Run google_auth.py personal on the Mac."
    d = client.get("/dashboard").json()
    assert d["warnings"][0].startswith("Google personal is signed out") and d["phone"] == {"count": 0, "by_app": {}}
    assert ix.briefing_data()["signin_warnings"] == d["warnings"]


def test_voice_good_morning_counts_as_briefed(b):
    server, client, ix, state = b
    assert not server.briefed_today()
    server.tool_daily_briefing()
    assert server.briefed_today()
