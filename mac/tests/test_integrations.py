"""Integration logic with Google, weather and time faked."""
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_server import srv, TOKEN  # noqa: F401,E402  (reuse the server fixture)


class Exec:
    def __init__(self, v): self.v = v
    def execute(self): return self.v


class FakeCalendar:
    def __init__(self, items): self.items, self.inserted = items, []
    def events(self): return self
    def list(self, **k): return Exec({"items": self.items})
    def insert(self, calendarId, body): self.inserted.append(body); return Exec({})


class FakeBatch:
    def __init__(self): self.items = []
    def add(self, req, callback): self.items.append((req, callback))
    def execute(self):
        for i, (req, cb) in enumerate(self.items):
            cb(str(i), req.execute(), None)


class FakeGmail:
    def __init__(self): self.queries = []
    def users(self): return self
    def messages(self): return self
    def new_batch_http_request(self): return FakeBatch()
    def list(self, **k):
        self.queries.append(k["q"])
        return Exec({"messages": [{"id": "a"}], "resultSizeEstimate": 3})
    def get(self, **k):
        return Exec({"snippet": "Lunch tomorrow?", "labelIds": ["UNREAD", "INBOX"],
                     "internalDate": "1794693600000",   # Nov 14 2026, 5:00 PM New York (22:00 UTC)
                     "payload": {"headers": [
                         {"name": "From", "value": '"Sam Lee" <sam@example.com>'}, {"name": "Subject", "value": "Lunch"}]}})


@pytest.fixture()
def ix(srv, monkeypatch):
    server, client = srv
    import integrations
    integrations.clear_cache()
    fixed = datetime(2026, 11, 14, 18, 0, tzinfo=integrations.TZ)   # Saturday 6:00 PM
    monkeypatch.setattr(integrations, "now", lambda: fixed)
    return integrations, server, client


def test_resolve_time(ix):
    m, _, _ = ix
    assert m.resolve_time(in_minutes=20).strftime("%H:%M") == "18:20"
    assert m.resolve_time(at="19:30").day == 14                      # later today
    assert m.resolve_time(at="07:00").day == 15                      # already passed -> tomorrow
    assert m.resolve_time(at="09:00", day="tomorrow").day == 15
    assert m.resolve_time(at="09:00", day="monday").strftime("%A %d") == "Monday 16"
    assert m.resolve_time(at="17:00", day="saturday").day == 21      # today's 5 PM passed -> next week
    with pytest.raises(ValueError):
        m.resolve_time()


def test_reminders_add_due_cancel(ix, monkeypatch):
    m, _, _ = ix
    r = m.add_reminder("take out the trash", m.resolve_time(in_minutes=5))
    assert r["when"] == "6:05 PM today"
    m.add_reminder("call mom", m.resolve_time(at="09:00", day="tomorrow"))
    assert m.pop_due() == []
    later = m.now() + timedelta(minutes=10)
    monkeypatch.setattr(m, "now", lambda: later)
    due = m.pop_due()
    assert [d["text"] for d in due] == ["take out the trash"]
    assert m.pop_due() == []                                         # removed once spoken
    assert m.cancel_reminder("MOM") == 1 and m.list_reminders() == []


def test_not_signed_in_is_graceful(ix):
    m, server, _ = ix
    assert m.calendar_events()["ok"] is False
    assert "connected" in json.loads(server.tool_get_emails())["error"]


def test_calendar_and_tomorrow_filter(ix, monkeypatch):
    m, server, _ = ix
    monkeypatch.setattr(m, "google_accounts", lambda: ["personal"])
    cal = FakeCalendar([
        {"summary": "Dentist", "start": {"dateTime": "2026-11-14T19:30:00-05:00"}},
        {"summary": "Gym", "start": {"dateTime": "2026-11-15T14:00:00Z"}},
        {"summary": "Holiday", "start": {"date": "2026-11-15"}},
        {"summary": "Gone", "status": "cancelled", "start": {"dateTime": "2026-11-15T10:00:00-05:00"}}])
    monkeypatch.setattr(m, "google_service", lambda *a: cal)
    ev = m.calendar_events()["events"]
    assert [(e["title"], e["time"]) for e in ev] == [("Dentist", "7:30 PM"), ("Holiday", "All day"), ("Gym", "9:00 AM")]
    tom = json.loads(server.tool_get_calendar("tomorrow"))["events"]
    assert [e["title"] for e in tom] == ["Holiday", "Gym"]


def test_add_event(ix, monkeypatch):
    m, server, _ = ix
    monkeypatch.setattr(m, "google_accounts", lambda: ["personal"])
    cal = FakeCalendar([])
    monkeypatch.setattr(m, "google_service", lambda *a: cal)
    out = json.loads(server.tool_add_event("Haircut", "15:00", "tomorrow", 30))
    assert out["ok"] and out["when"] == "3:00 PM tomorrow" and out["account"] == "google:personal"
    body = cal.inserted[0]
    assert body["summary"] == "Haircut" and body["start"]["dateTime"].startswith("2026-11-15T15:00")
    assert body["end"]["dateTime"].startswith("2026-11-15T15:30")


def test_gmail(ix, monkeypatch):
    m, _, _ = ix
    monkeypatch.setattr(m, "google_accounts", lambda: ["personal"])
    monkeypatch.setattr(m, "google_service", lambda *a: FakeGmail())
    mail = m.unread_emails()
    assert mail["count"] == 3
    assert mail["messages"][0] == {"id": "a", "from": "Sam Lee", "subject": "Lunch", "received": "5:00 PM today", "unread": True,
                                   "snippet": "Lunch tomorrow?", "account": "google:personal"}


def test_tool_schemas_optional_params(ix):
    _, server, _ = ix
    s = {t["function"]["name"]: t["function"]["parameters"] for t in server.tool_schemas()}
    assert s["set_reminder"]["required"] == ["text"]
    assert "optional" not in json.dumps(s)
    assert s["add_calendar_event"]["required"] == ["title", "at"]


def test_timer_and_reminder_tools(ix):
    m, server, _ = ix
    assert json.loads(server.tool_set_timer("10"))["text"] == "10 minute timer"
    assert json.loads(server.tool_set_reminder("stretch", at="18:45"))["when"] == "6:45 PM today"
    assert "Need" in server.tool_set_reminder("stretch")
    assert len(json.loads(server.tool_list_reminders())) == 2


def test_due_endpoint_speaks(ix, monkeypatch):
    m, server, client = ix
    m.add_reminder("5 minute timer", m.now() - timedelta(seconds=1), kind="timer")
    m.add_reminder("feed the cat", m.now() - timedelta(seconds=1))
    r = client.get("/reminders/due").json()
    assert r["text"] == "Your 5 minute timer is done. Reminder: feed the cat."
    assert r["audio"]
    assert client.get("/reminders/due").json() == {"items": []}


def test_dashboard_endpoint(ix, monkeypatch):
    m, _, client = ix
    monkeypatch.setattr(m, "weather_alerts", lambda: {"ok": True, "alerts": []})
    m.add_reminder("water plants", m.resolve_time(at="20:00"))
    d = client.get("/dashboard").json()
    assert d["calendar"]["ok"] is False and d["reminders"][0]["when"] == "8:00 PM today"
    assert client.get("/dashboard", headers={"X-Jarvis-Token": "nope" * 8}).status_code == 401


def test_two_google_plus_outlook_merged(ix, monkeypatch):
    m, _, _ = ix
    monkeypatch.setattr(m, "google_accounts", lambda: ["personal", "school"])
    cals = {"personal": FakeCalendar([{"summary": "Gym", "start": {"dateTime": "2026-11-15T09:00:00-05:00"}}]),
            "school": FakeCalendar([{"summary": "Lecture", "start": {"dateTime": "2026-11-14T19:00:00-05:00"}}])}
    monkeypatch.setattr(m, "google_service", lambda name, ver, acct: cals[acct] if name == "calendar" else FakeGmail())
    m.MS_CACHE_FILE.write_text("{}")
    monkeypatch.setattr(m, "ms_token", lambda: "tok")

    def graph(path, params=None, token=None):
        assert token == "tok"
        if "calendarView" in path:
            return {"value": [{"subject": "Dinner", "start": {"dateTime": "2026-11-14T20:30:00.0000000"}, "isAllDay": False},
                              {"subject": "Dropped", "isCancelled": True, "start": {"dateTime": "2026-11-14T21:00:00.0000000"}}]}
        assert params["$filter"].startswith("receivedDateTime ge ")   # Graph orderby rule
        return {"value": [{"from": {"emailAddress": {"name": "Prof Kim"}}, "subject": "Grades", "bodyPreview": "Posted",
                           "receivedDateTime": "2026-11-14T20:00:00Z", "isRead": False}]}
    monkeypatch.setattr(m, "graph_get", graph)

    ev = m.calendar_events()
    assert [(e["title"], e["account"]) for e in ev["events"]] == [
        ("Lecture", "google:school"), ("Dinner", "outlook"), ("Gym", "google:personal")]   # sorted by time
    mail = m.unread_emails()
    assert mail["count"] == 3 + 3 + 1
    assert mail["by_account"] == {"google:personal": 3, "google:school": 3, "outlook": 1}
    assert mail["messages"][-1]["from"] == "Prof Kim"


def test_one_account_failing_keeps_the_rest(ix, monkeypatch):
    m, _, _ = ix
    monkeypatch.setattr(m, "google_accounts", lambda: ["personal", "school"])
    monkeypatch.setattr(m, "google_service", lambda name, ver, acct: FakeCalendar([]) if acct == "personal" else None)
    ev = m.calendar_events()
    assert ev["ok"] is True and ev["events"] == []
    assert ev["errors"] == ["google:school: signed out, run google_auth.py again"]


def test_add_event_to_outlook_when_default(ix, monkeypatch):
    m, _, _ = ix
    monkeypatch.setattr(m, "DEFAULT_CALENDAR", "outlook")
    monkeypatch.setattr(m, "ms_token", lambda: "tok")
    sent = {}

    class R:
        def raise_for_status(self): pass
    monkeypatch.setattr(m.httpx, "post", lambda url, **k: sent.update(url=url, **k) or R())
    out = m.add_calendar_event("Haircut", m.resolve_time(at="15:00", day="tomorrow"), 30)
    assert out == {"ok": True, "account": "outlook"}
    assert sent["json"]["start"]["dateTime"] == "2026-11-15T15:00:00" and sent["json"]["end"]["dateTime"] == "2026-11-15T15:30:00"


def test_legacy_single_token_still_works(ix):
    m, _, _ = ix
    m.LEGACY_TOKEN.write_text("{}")
    assert m.google_accounts() == ["main"]


def test_recent_emails_by_account_and_sender(ix, monkeypatch):
    m, server, _ = ix
    monkeypatch.setattr(m, "google_accounts", lambda: ["personal", "work"])
    gm = {"personal": FakeGmail(), "work": FakeGmail()}
    monkeypatch.setattr(m, "google_service", lambda name, ver, acct: gm[acct])
    out = json.loads(server.tool_get_recent_emails(account="work", sender="Sam", limit=2))
    assert out["ok"] and [x["account"] for x in out["messages"]] == ["google:work"]
    assert gm["work"].queries == ["in:inbox from:(Sam)"] and gm["personal"].queries == []
    allm = m.recent_emails()
    assert {x["account"] for x in allm["messages"]} == {"google:personal", "google:work"}
    bad = m.recent_emails(account="school")
    assert bad["ok"] is False and "google:personal" in bad["error"]


def test_outlook_sender_search_avoids_orderby(ix, monkeypatch):
    m, _, _ = ix
    m.MS_CACHE_FILE.write_text("{}")
    monkeypatch.setattr(m, "google_accounts", lambda: [])
    monkeypatch.setattr(m, "ms_token", lambda: "tok")
    seen = {}
    monkeypatch.setattr(m, "graph_get", lambda path, params=None, token=None: seen.update(params) or {"value": []})
    assert m.recent_emails(account="outlook", sender="Kim")["ok"]
    assert seen["$search"] == '"from:Kim"' and "$orderby" not in seen


def test_prompt_lists_accounts(ix, monkeypatch):
    m, server, _ = ix
    monkeypatch.setattr(m, "google_accounts", lambda: ["personal", "work"])
    assert "google:personal, google:work" in server.system_prompt()


def test_events_carry_correct_weekday(ix, monkeypatch):
    m, server, _ = ix
    monkeypatch.setattr(m, "google_accounts", lambda: ["work"])
    cal = FakeCalendar([{"summary": "Design review", "start": {"dateTime": "2026-11-18T10:30:00-05:00"}},
                        {"summary": "Tonight", "start": {"dateTime": "2026-11-14T20:00:00-05:00"}}])
    monkeypatch.setattr(m, "google_service", lambda *a: cal)
    ev = json.loads(server.tool_get_calendar("month"))["events"]
    assert [e["day"] for e in ev] == ["today", "Wednesday, November 18"]


def _b64(s):
    import base64
    return base64.urlsafe_b64encode(s.encode()).decode().rstrip("=")


def test_gmail_body_prefers_plain_and_falls_back_to_html(ix):
    m, _, _ = ix
    nested = {"mimeType": "multipart/mixed", "parts": [
        {"mimeType": "multipart/alternative", "parts": [
            {"mimeType": "text/plain", "body": {"data": _b64("Hi Kevin,\r\nSee you Wednesday.")}},
            {"mimeType": "text/html", "body": {"data": _b64("<p>Hi <b>Kevin</b></p>")}}]},
        {"mimeType": "text/plain", "filename": "notes.txt", "body": {"data": _b64("ATTACHMENT")}}]}
    assert m._gmail_body(nested) == "Hi Kevin,\r\nSee you Wednesday."
    html_only = {"mimeType": "text/html", "body": {"data": _b64(
        "<html><head><style>p{}</style></head><body><p>Line one</p><p>Tom &amp; Jerry<br>end</p>"
        "<script>alert(1)</script></body></html>")}}
    assert m._tidy(m._gmail_body(html_only)) == "Line one\nTom & Jerry\nend"


def test_read_message_validates_and_reads(ix, monkeypatch):
    m, server, client = ix
    assert m.read_message("work", "../../etc")["error"] == "bad message id"
    monkeypatch.setattr(m, "google_accounts", lambda: ["work"])
    assert "No account" in m.read_message("school", "abc123def")["error"]

    class G(FakeGmail):
        def get(self, **k):
            assert k["format"] == "full"
            return Exec({"internalDate": "1794693600000", "payload": {
                "mimeType": "text/plain", "body": {"data": _b64("Agenda attached.")},
                "headers": [{"name": "From", "value": "Thomas Reed <thomas@example.com>"},
                            {"name": "Subject", "value": "Wednesday"}]}})
    monkeypatch.setattr(m, "google_service", lambda *a: G())
    r = client.get("/mail/message", params={"account": "google:work", "id": "abc123def"}).json()
    assert r == {"ok": True, "subject": "Wednesday", "from": "Thomas Reed", "from_address": "thomas@example.com",
                 "received": "5:00 PM today", "body": "Agenda attached.", "html": None, "photos": []}


def test_outlook_html_with_inline_and_attached_photos(ix, monkeypatch):
    m, _, _ = ix
    monkeypatch.setattr(m, "ms_token", lambda: "tok")
    paths = []

    def graph(path, params=None, token=None, prefer=""):
        paths.append(path)
        if path.endswith("/attachments"):
            return {"value": [
                {"contentType": "image/png", "contentId": "logo1", "isInline": True, "size": 10, "contentBytes": "UE5H"},
                {"contentType": "image/jpeg", "name": "beach.jpg", "isInline": False, "size": 20, "contentBytes": "SlBH"},
                {"contentType": "application/pdf", "name": "doc.pdf", "size": 30, "contentBytes": "UERG"},
                {"contentType": "image/jpeg", "name": "huge.jpg", "size": 50 * 1024 * 1024, "contentBytes": "x"}]}
        return {"subject": "Hi", "from": {"emailAddress": {"name": "Ann", "address": "ann@x.com"}},
                "receivedDateTime": "2026-11-14T22:00:00Z", "hasAttachments": True,
                "body": {"contentType": "html", "content": '<p onclick="x()">Hello</p><img src="cid:logo1"><script>bad()</script>'}}
    monkeypatch.setattr(m, "graph_get", graph)
    r = m.read_message("outlook", "AAMkAG-123=")
    assert paths == ["/me/messages/AAMkAG-123=", "/me/messages/AAMkAG-123=/attachments"]
    assert 'src="data:image/png;base64,UE5H"' in r["html"]
    assert "script" not in r["html"] and "onclick" not in r["html"]
    assert r["photos"] == [{"name": "beach.jpg", "src": "data:image/jpeg;base64,SlBH"}]
    assert r["body"] == "Hello"


def test_gmail_html_cid_and_attachment_fetch(ix, monkeypatch):
    m, _, _ = ix
    monkeypatch.setattr(m, "google_accounts", lambda: ["personal"])
    fetched = []

    class G(FakeGmail):
        def attachments(self): return self
        def get(self, **k):
            if "messageId" in k:          # attachments().get
                fetched.append(k["id"])
                return Exec({"data": _b64("JPEGBYTES")})
            return Exec({"internalDate": "1794693600000", "payload": {
                "mimeType": "multipart/mixed", "headers": [{"name": "From", "value": "Mom <mom@x.com>"},
                                                          {"name": "Subject", "value": "Pics"}],
                "parts": [
                    {"mimeType": "multipart/related", "parts": [
                        {"mimeType": "text/html", "body": {"data": _b64('<div>Look!<img src="cid:ii_abc@mail"></div>')}},
                        {"mimeType": "image/png", "headers": [{"name": "Content-ID", "value": "<ii_abc@mail>"}],
                         "body": {"data": _b64("PNGBYTES"), "size": 8}}]},
                    {"mimeType": "image/jpeg", "filename": "dog.jpg",
                     "headers": [{"name": "Content-Disposition", "value": "attachment"}],
                     "body": {"attachmentId": "att1", "size": 9}}]}})
    monkeypatch.setattr(m, "google_service", lambda *a: G())
    r = m.read_message("personal", "abc123def")
    assert fetched == ["att1"]
    assert "cid:" not in r["html"] and "data:image/png;base64," in r["html"]
    assert [p["name"] for p in r["photos"]] == ["dog.jpg"]
    assert r["photos"][0]["src"].startswith("data:image/jpeg;base64,")
    assert r["body"] == "Look!"


def test_clean_html_strips_active_content(ix):
    m, _, _ = ix
    dirty = ('<base href="http://evil"><meta http-equiv="refresh" content="0;url=http://evil">'
             '<iframe src="http://evil"></iframe><form action="x"><input></form>'
             '<a href="https://ok.com" onmouseover=\'steal()\'>link</a><SCRIPT>x</SCRIPT>')
    clean = m._clean_html(dirty)
    for bad in ("base", "refresh", "iframe", "<form", "onmouseover", "SCRIPT"):
        assert bad not in clean
    assert '<a href="https://ok.com">link</a>' in clean


def test_mail_list_endpoint_and_ai_tools_hide_ids(ix, monkeypatch):
    m, server, client = ix
    monkeypatch.setattr(m, "google_accounts", lambda: ["work"])
    monkeypatch.setattr(m, "google_service", lambda *a: FakeGmail())
    lst = client.get("/mail", params={"account": "work"}).json()
    assert lst["ok"] and lst["messages"][0]["id"] == "a"
    assert '"id"' not in server.tool_get_recent_emails("work")
    assert client.get("/accounts").json() == {"accounts": ["google:work"]}


def test_personal_includes_outlook(ix, monkeypatch):
    m, _, _ = ix
    monkeypatch.setattr(m, "google_accounts", lambda: ["personal", "work"])
    m.MS_CACHE_FILE.write_text("{}")
    picked = [k for k, _ in m._all_accounts(lambda a: {"ok": True}, lambda: {"ok": True}, only="personal")]
    assert picked == ["google:personal", "outlook"]
    picked = [k for k, _ in m._all_accounts(lambda a: {"ok": True}, lambda: {"ok": True}, only="work")]
    assert picked == ["google:work"]


def test_mail_seen_on_pi(ix, monkeypatch):
    m, server, client = ix
    monkeypatch.setattr(m, "google_accounts", lambda: ["work"])
    monkeypatch.setattr(m, "google_service", lambda *a: FakeGmail())
    assert client.get("/mail", params={"account": "work"}).json()["messages"][0]["unread"] is True
    assert m.unread_emails()["count"] == 3
    assert client.post("/mail/seen", json={"account": "google:work", "id": "a"}).json() == {"ok": True}
    assert client.get("/mail", params={"account": "work"}).json()["messages"][0]["unread"] is False   # instant despite cache
    u = m.unread_emails()
    assert u["messages"] == [] and u["count"] == 2 and u["by_account"] == {"google:work": 2}


def test_expired_or_broken_google_signin_is_reported_not_crashing(ix, monkeypatch):
    m, server, client = ix
    m.GOOGLE_DIR.mkdir(parents=True, exist_ok=True)
    (m.GOOGLE_DIR / "personal.json").write_text("{}")          # unreadable token
    ev = m.calendar_events()
    assert ev["ok"] is False and "signed out" in ev["error"]
    from google.oauth2.credentials import Credentials
    from google.auth.exceptions import RefreshError

    class Expired:
        valid, expired, refresh_token = False, True, "r"
        def refresh(self, req): raise RefreshError("invalid_grant: Token has been expired or revoked.")
    monkeypatch.setattr(Credentials, "from_authorized_user_file", classmethod(lambda cls, *a, **k: Expired()))
    m.clear_cache()
    assert m.google_service("gmail", "v1", "personal") is None
    assert client.get("/dashboard").status_code == 200
