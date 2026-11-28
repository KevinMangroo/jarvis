"""Outside data for JARVIS: Google Calendar + Gmail (several accounts), Outlook, weather, NWS alerts, reminders.

Every function returns plain data and never raises for "not set up" or "offline":
callers get {"ok": False, "error": ...} instead, so JARVIS can say what's wrong.
"""
import json
import os
import threading
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

import seen

BASE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("JARVIS_DATA", BASE / "data"))
DATA.mkdir(parents=True, exist_ok=True)
CREDS_FILE = DATA / "credentials.json"
REMINDERS_FILE = DATA / "reminders.json"

TZ = ZoneInfo(os.environ.get("JARVIS_TZ", "America/New_York"))
LAT = float(os.environ.get("JARVIS_LAT", "40.676"))
LON = float(os.environ.get("JARVIS_LON", "-73.776"))

# Read-only Gmail; full Calendar so JARVIS can add events when asked.
SCOPES = ["https://www.googleapis.com/auth/gmail.readonly",
          "https://www.googleapis.com/auth/calendar"]


def now() -> datetime:
    return datetime.now(TZ)


# ---------- small TTL cache ----------
_cache: dict = {}
_cache_lock = threading.Lock()


def cached(key: str, ttl: float, fn):
    with _cache_lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
    value = fn()
    if value.get("ok"):
        with _cache_lock:
            _cache[key] = (time.time(), value)
    return value


def clear_cache():
    with _cache_lock:
        _cache.clear()


# ---------- accounts ----------
# Google: one token file per account in data/google_tokens/<label>.json (label = what you named it
# when signing in, e.g. "personal", "school"). One Google Cloud project covers every account.
# Outlook (personal Microsoft account): Microsoft Graph via MSAL, token cache in data/ms_token.json.
GOOGLE_DIR = DATA / "google_tokens"
LEGACY_TOKEN = DATA / "google_token.json"
MS_CLIENT_FILE = DATA / "ms_client_id.txt"
MS_CACHE_FILE = DATA / "ms_token.json"
MS_SCOPES = ["Mail.Read", "Calendars.ReadWrite"]
MS_AUTHORITY = "https://login.microsoftonline.com/consumers"
GRAPH = "https://graph.microsoft.com/v1.0"
DEFAULT_CALENDAR = os.environ.get("JARVIS_DEFAULT_CALENDAR", "")
OUTLOOK_GROUP = os.environ.get("JARVIS_OUTLOOK_GROUP", "personal")  # Outlook counts as this account group  # account label new events go to

_google_lock = threading.Lock()
_ms_lock = threading.Lock()


def google_accounts() -> list[str]:
    labels = sorted(p.stem for p in GOOGLE_DIR.glob("*.json")) if GOOGLE_DIR.exists() else []
    if LEGACY_TOKEN.exists() and "main" not in labels:
        labels.append("main")
    return labels


def _google_token_path(label: str) -> Path:
    return LEGACY_TOKEN if label == "main" and LEGACY_TOKEN.exists() else GOOGLE_DIR / f"{label}.json"


def google_service(name: str, version: str, account: str):
    """API client for one Google account, refreshing its token as needed. None if signed out."""
    path = _google_token_path(account)
    if not path.exists():
        return None
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    with _google_lock:
        try:
            creds = Credentials.from_authorized_user_file(str(path), SCOPES)
            if not creds.valid:
                if creds.expired and creds.refresh_token:
                    creds.refresh(Request())      # raises once Google has expired the sign-in (7 days in Testing)
                    path.write_text(creds.to_json())
                else:
                    return None
        except Exception as e:
            # Unreadable token or refused refresh: treat as signed out so callers say so plainly
            print(f"[google:{account}] sign-in unusable: {e}", flush=True)
            return None
        # The API description ships inside the library, so building a client is cheap and offline
        return build(name, version, credentials=creds, cache_discovery=False)


def ms_app():
    if not MS_CLIENT_FILE.exists():
        return None, None
    import msal
    cache = msal.SerializableTokenCache()
    if MS_CACHE_FILE.exists():
        cache.deserialize(MS_CACHE_FILE.read_text())
    app = msal.PublicClientApplication(MS_CLIENT_FILE.read_text().strip(), authority=MS_AUTHORITY,
                                       token_cache=cache)
    return app, cache


def ms_token() -> str | None:
    """Access token for the Outlook account, refreshed silently. None if not signed in."""
    with _ms_lock:
        app, cache = ms_app()
        if app is None:
            return None
        accounts = app.get_accounts()
        if not accounts:
            return None
        result = app.acquire_token_silent(MS_SCOPES, account=accounts[0])
        if cache.has_state_changed:
            MS_CACHE_FILE.write_text(cache.serialize())
            MS_CACHE_FILE.chmod(0o600)
        return (result or {}).get("access_token")


def graph_get(path: str, params: dict | None = None, token: str | None = None, prefer: str = "") -> dict:
    pref = f'outlook.timezone="{TZ}"' + (f", {prefer}" if prefer else "")
    r = httpx.get(GRAPH + path, params=params, timeout=10,
                  headers={"Authorization": f"Bearer {token}", "Prefer": pref})
    r.raise_for_status()
    return r.json()


def connected_accounts() -> list[str]:
    out = [f"google:{a}" for a in google_accounts()]
    if MS_CACHE_FILE.exists():
        out.append("outlook")
    return out


NOT_SIGNED_IN = {"ok": False, "error": "No calendar or email accounts are connected yet. "
                                       "Run google_auth.py or outlook_auth.py on the Mac."}


def _merge(results: list[tuple[str, dict]], key: str) -> dict:
    """Combine per-account results. ok if at least one account worked; failures listed."""
    if not results:
        return NOT_SIGNED_IN
    good = [(a, r) for a, r in results if r.get("ok")]
    errors = [f"{a}: {r.get('error')}" for a, r in results if not r.get("ok")]
    if not good:
        return {"ok": False, "error": "; ".join(errors)}
    out = {"ok": True, key: [x for _, r in good for x in r[key]]}
    if errors:
        out["errors"] = errors
    return out


# ---------- Google sign-in expiry ----------
GOOGLE_TOKEN_DAYS = 7      # Google expires refresh tokens of apps in "Testing" mode after 7 days


def _issued_at(label: str) -> float | None:
    """When this account last signed in: the .issued file google_auth.py writes, else the token
    file's creation time (refreshes rewrite the file in place, which keeps its birth time on macOS)."""
    marker = GOOGLE_DIR / f"{label}.issued"
    try:
        return float(marker.read_text().strip())
    except (OSError, ValueError):
        pass
    path = _google_token_path(label)
    try:
        st = path.stat()
        return getattr(st, "st_birthtime", None) or st.st_mtime
    except OSError:
        return None


def google_signin_status() -> list[dict]:
    out = []
    for label in google_accounts():
        issued = _issued_at(label)
        if issued is None:
            continue
        expires = datetime.fromtimestamp(issued, TZ) + timedelta(days=GOOGLE_TOKEN_DAYS)
        hours = (expires - now()).total_seconds() / 3600
        out.append({"account": f"google:{label}", "label": label, "expires": expires.isoformat(),
                    "hours_left": round(hours, 1)})
    return out


def signin_warnings(within_hours: float = 36) -> list[str]:
    """Plain-language warnings for accounts that are about to sign out or already have."""
    msgs = []
    for s in google_signin_status():
        if s["hours_left"] <= 0:
            msgs.append(f"Google {s['label']} is signed out. Run google_auth.py {s['label']} on the Mac.")
        elif s["hours_left"] <= within_hours:
            when = datetime.fromisoformat(s["expires"])
            msgs.append(f"Google {s['label']} signs out {spoken_when(when)}. Re-run google_auth.py {s['label']} on the Mac.")
    return msgs


# ---------- calendar ----------
def day_name(dt: datetime) -> str:
    """'today', 'tomorrow', or 'Wednesday, November 18'. Computed here so the AI never guesses weekdays."""
    d = (dt.date() - now().date()).days
    return "today" if d == 0 else "tomorrow" if d == 1 else dt.strftime("%A, %B %-d")


def _fmt_event(e: dict, account: str) -> dict:
    start = e.get("start", {})
    all_day = "date" in start and "dateTime" not in start
    if all_day:
        dt = datetime.fromisoformat(start["date"]).replace(tzinfo=TZ)
    else:
        dt = datetime.fromisoformat(start["dateTime"].replace("Z", "+00:00")).astimezone(TZ)
    return {"title": e.get("summary", "(no title)"), "start": dt.isoformat(), "day": day_name(dt),
            "all_day": all_day, "time": "All day" if all_day else dt.strftime("%-I:%M %p"),
            "location": e.get("location", ""), "account": account}


def _fmt_outlook_event(e: dict) -> dict:
    s = e["start"]["dateTime"][:19]  # local time thanks to the Prefer header
    dt = datetime.fromisoformat(s).replace(tzinfo=TZ)
    all_day = e.get("isAllDay", False)
    return {"title": e.get("subject") or "(no title)", "start": dt.isoformat(), "day": day_name(dt), "all_day": all_day,
            "time": "All day" if all_day else dt.strftime("%-I:%M %p"),
            "location": (e.get("location") or {}).get("displayName", ""), "account": "outlook"}


def _window(days: int) -> tuple[datetime, datetime]:
    start = now()
    return start, (start + timedelta(days=days)).replace(hour=0, minute=0, second=0, microsecond=0)


def _google_events(account: str, days: int) -> dict:
    svc = google_service("calendar", "v3", account)
    if svc is None:
        return {"ok": False, "error": "signed out, run google_auth.py again"}
    start, end = _window(days)
    try:
        items = svc.events().list(calendarId="primary", timeMin=start.isoformat(), timeMax=end.isoformat(),
                                  singleEvents=True, orderBy="startTime", maxResults=25).execute().get("items", [])
    except Exception as e:
        return {"ok": False, "error": f"Calendar error: {e}"}
    return {"ok": True, "events": [_fmt_event(e, f"google:{account}") for e in items if e.get("status") != "cancelled"]}


def _outlook_events(days: int) -> dict:
    token = ms_token()
    if token is None:
        return {"ok": False, "error": "signed out, run outlook_auth.py again"}
    start, end = _window(days)
    try:
        items = graph_get("/me/calendarView", {
            "startDateTime": start.isoformat(), "endDateTime": end.isoformat(), "$top": "25",
            "$orderby": "start/dateTime", "$select": "subject,start,isAllDay,isCancelled,location"},
            token).get("value", [])
    except Exception as e:
        return {"ok": False, "error": f"Outlook calendar error: {e}"}
    return {"ok": True, "events": [_fmt_outlook_event(e) for e in items if not e.get("isCancelled")]}


def calendar_events(days: int = 2) -> dict:
    """Upcoming events from all connected accounts, now through the end of `days` days (1 = today)."""
    def fetch():
        results = [(f"google:{a}", _google_events(a, days)) for a in google_accounts()]
        if MS_CACHE_FILE.exists():
            results.append(("outlook", _outlook_events(days)))
        out = _merge(results, "events")
        if out.get("ok"):
            out["events"].sort(key=lambda e: e["start"])
        return out
    return cached(f"cal{days}", 120, fetch)


def add_calendar_event(title: str, start: datetime, minutes: int = 60) -> dict:
    """Adds to the default account: JARVIS_DEFAULT_CALENDAR, else the first Google account, else Outlook."""
    accounts = google_accounts()
    target = DEFAULT_CALENDAR or (f"google:{accounts[0]}" if accounts else "outlook")
    end = start + timedelta(minutes=minutes)
    try:
        if target == "outlook":
            token = ms_token()
            if token is None:
                return NOT_SIGNED_IN
            r = httpx.post(GRAPH + "/me/events", timeout=10, headers={"Authorization": f"Bearer {token}"}, json={
                "subject": title,
                "start": {"dateTime": start.strftime("%Y-%m-%dT%H:%M:%S"), "timeZone": "Eastern Standard Time"},
                "end": {"dateTime": end.strftime("%Y-%m-%dT%H:%M:%S"), "timeZone": "Eastern Standard Time"}})
            r.raise_for_status()
        else:
            svc = google_service("calendar", "v3", target.split(":", 1)[-1])
            if svc is None:
                return NOT_SIGNED_IN
            svc.events().insert(calendarId="primary", body={
                "summary": title,
                "start": {"dateTime": start.isoformat(), "timeZone": str(TZ)},
                "end": {"dateTime": end.isoformat(), "timeZone": str(TZ)}}).execute()
    except Exception as e:
        return {"ok": False, "error": f"Calendar error: {e}"}
    clear_cache()
    return {"ok": True, "account": target}


# ---------- email ----------
def _when(dt: datetime) -> str:
    return dt.strftime("%-I:%M %p today") if dt.date() == now().date() else dt.strftime("%A %b %-d, %-I:%M %p")


def _gmail_query(account: str, q: str, limit: int) -> dict:
    """Messages matching a Gmail search, newest first. Details fetched in one batched request."""
    svc = google_service("gmail", "v1", account)
    if svc is None:
        return {"ok": False, "error": "signed out, run google_auth.py again"}
    try:
        res = svc.users().messages().list(userId="me", q=q, maxResults=limit).execute()
        ids = [m["id"] for m in res.get("messages", [])]
        got: dict = {}
        if ids:
            batch = svc.new_batch_http_request()
            for mid in ids:
                batch.add(svc.users().messages().get(userId="me", id=mid, format="metadata",
                                                     metadataHeaders=["From", "Subject"]),
                          callback=lambda rid, resp, err, mid=mid: got.__setitem__(mid, resp) if resp else None)
            batch.execute()
        out = []
        for mid in ids:
            msg = got.get(mid)
            if not msg:
                continue
            h = {x["name"]: x["value"] for x in msg.get("payload", {}).get("headers", [])}
            sender = h.get("From", "")
            dt = datetime.fromtimestamp(int(msg.get("internalDate", "0")) / 1000, TZ)
            out.append({"id": mid, "from": sender.split("<")[0].strip().strip('"') or sender,
                        "subject": h.get("Subject", "(no subject)"), "received": _when(dt),
                        "unread": "UNREAD" in msg.get("labelIds", []),
                        "snippet": msg.get("snippet", "")[:160], "account": f"google:{account}"})
    except Exception as e:
        return {"ok": False, "error": f"Gmail error: {e}"}
    return {"ok": True, "count": res.get("resultSizeEstimate", len(out)), "messages": out}


def _outlook_query(limit: int, unread_days: int | None = None, sender: str = "") -> dict:
    token = ms_token()
    if token is None:
        return {"ok": False, "error": "signed out, run outlook_auth.py again"}
    params = {"$top": str(limit), "$select": "id,from,subject,bodyPreview,receivedDateTime,isRead"}
    if sender:
        params["$search"] = f'"from:{sender}"'          # $search can't be combined with $orderby
    elif unread_days is not None:
        since = (now() - timedelta(days=unread_days)).astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M:%SZ")
        # Graph requires $orderby properties to appear first in $filter
        params.update({"$filter": f"receivedDateTime ge {since} and isRead eq false",
                       "$orderby": "receivedDateTime desc", "$top": "25"})
    else:
        params["$orderby"] = "receivedDateTime desc"
    try:
        items = graph_get("/me/mailFolders/inbox/messages", params, token).get("value", [])
    except Exception as e:
        return {"ok": False, "error": f"Outlook mail error: {e}"}
    msgs = []
    for m in items:
        dt = datetime.fromisoformat(m["receivedDateTime"].replace("Z", "+00:00")).astimezone(TZ) \
            if m.get("receivedDateTime") else now()
        msgs.append({"id": m.get("id", ""), "from": ((m.get("from") or {}).get("emailAddress") or {}).get("name", ""),
                     "subject": m.get("subject") or "(no subject)", "received": _when(dt),
                     "unread": not m.get("isRead", True),
                     "snippet": (m.get("bodyPreview") or "")[:160], "account": "outlook"})
    return {"ok": True, "count": len(msgs), "messages": msgs[:limit]}


def _all_accounts(google_fn, outlook_fn, only: str = "all") -> list[tuple[str, dict]]:
    """Run one lookup per connected account in parallel. `only` limits to one account label."""
    jobs = {f"google:{a}": (lambda a=a: google_fn(a)) for a in google_accounts()}
    if MS_CACHE_FILE.exists():
        jobs["outlook"] = outlook_fn
    if only and only != "all":
        # "personal" also covers Outlook, matching the Personal page (Gmail + Outlook sub-tabs)
        jobs = {k: v for k, v in jobs.items()
                if k == only or k.split(":")[-1] == only or (k == "outlook" and only == OUTLOOK_GROUP)}
    if not jobs:
        return []
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        futures = {k: pool.submit(fn) for k, fn in jobs.items()}
        return [(k, f.result()) for k, f in futures.items()]


def unread_emails(limit: int = 5) -> dict:
    """Unread mail from the last 3 days across all accounts (Gmail: Primary tab only)."""
    def fetch():
        results = _all_accounts(lambda a: _gmail_query(a, "is:unread category:primary newer_than:3d", limit),
                                lambda: _outlook_query(limit, unread_days=3))
        out = _merge(results, "messages")
        if out.get("ok"):
            out["count"] = sum(r.get("count", 0) for _, r in results if r.get("ok"))
            out["by_account"] = {a: r.get("count", 0) for a, r in results if r.get("ok")}
        return out
    res = cached("mail", 120, fetch)
    if not res.get("ok"):
        return res
    done = seen.mail_seen()
    keep = [m for m in res["messages"] if seen.mail_key(m.get("account", ""), m.get("id", "")) not in done]
    dropped = {}
    for m in res["messages"]:
        if m not in keep:
            dropped[m.get("account", "")] = dropped.get(m.get("account", ""), 0) + 1
    by = {a: max(0, n - dropped.get(a, 0)) for a, n in res.get("by_account", {}).items()}
    return {**res, "messages": keep, "count": sum(by.values()), "by_account": by}


def recent_emails(account: str = "all", sender: str = "", limit: int = 3) -> dict:
    """Most recent inbox mail, read or unread, optionally for one account and/or one sender."""
    acct = (account or "all").strip().lower()
    q = "in:inbox" + (f" from:({sender})" if sender else "")
    results = _all_accounts(lambda a: _gmail_query(a, q, limit),
                            lambda: _outlook_query(limit, sender=sender), only=acct)
    if not results:
        return {"ok": False, "error": f"No connected account called '{account}'. "
                                      f"Connected: {', '.join(connected_accounts()) or 'none'}"}
    return _merge(results, "messages")


# ---------- full message (dashboard reader) ----------
import base64 as _b64
import html as _html
import re as _re

_ID_OK = _re.compile(r"^[A-Za-z0-9_\-=]{6,400}$")


def _html_to_text(h: str) -> str:
    h = _re.sub(r"(?is)<(script|style|head)[^>]*>.*?</\1>", "", h)
    h = _re.sub(r"(?i)<br\s*/?>|</(p|div|tr|li|h[1-6])>", "\n", h)
    h = _re.sub(r"<[^>]+>", "", h)
    return _html.unescape(h)


def _tidy(t: str, limit: int = 20000) -> str:
    t = t.replace("\r\n", "\n").replace("\xa0", " ")
    t = _re.sub(r"[ \t]+\n", "\n", t)
    t = _re.sub(r"\n{3,}", "\n\n", t).strip()
    return t[:limit] + ("\n\n[message shortened]" if len(t) > limit else "")


def _gmail_body(payload: dict) -> str:
    """Prefer text/plain anywhere in the MIME tree; fall back to HTML converted to text."""
    plain, html_part = [], []

    def walk(p):
        mime, data = p.get("mimeType", ""), (p.get("body") or {}).get("data")
        if data and not (p.get("filename") or ""):
            txt = _b64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")
            (plain if mime == "text/plain" else html_part if mime == "text/html" else []).append(txt)
        for c in p.get("parts", []) or []:
            walk(c)
    walk(payload)
    return "\n".join(plain) if plain else _html_to_text("\n".join(html_part))


MAX_IMAGE_BYTES = 4 * 1024 * 1024      # per photo
MAX_TOTAL_IMAGE_BYTES = 12 * 1024 * 1024


def _clean_html(h: str) -> str:
    """Drop things that have no business in a mail view. The dashboard also renders inside a
    sandboxed frame with scripts disabled, so this is a second layer, not the only one."""
    h = _re.sub(r"(?is)<script\b.*?</script>", "", h)
    h = _re.sub(r"(?is)<(iframe|object|embed|form)\b[^>]*>.*?</\1\s*>", "", h)
    h = _re.sub(r"(?is)</?(iframe|object|embed|form|input|button|textarea|select)\b[^>]*>", "", h)
    h = _re.sub(r"(?is)<meta[^>]+http-equiv[^>]*>", "", h)
    h = _re.sub(r"(?is)<base\b[^>]*>", "", h)
    h = _re.sub(r"(?i)\son\w+\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)", "", h)
    return h


def _inline_cids(h: str, cids: dict) -> str:
    """Replace cid: references (photos embedded in the email) with data: URIs."""
    def sub(m):
        key = m.group(2).strip("<>")
        return m.group(1) + cids.get(key, cids.get(key.split("@")[0], m.group(0)[len(m.group(1)):]))
    return _re.sub(r"(?i)(src\s*=\s*[\"']?)cid:([^\"'\s>]+)", sub, h)


def _data_uri(mime: str, raw: bytes) -> str:
    return f"data:{mime};base64,{_b64.b64encode(raw).decode()}"


def _gmail_parts(svc, msg_id: str, payload: dict) -> tuple[str, str, dict, list]:
    """Walk the MIME tree: (html, plain, {content-id: data-uri}, [image attachments])."""
    html_parts, plain_parts, cids, photos = [], [], {}, []
    budget = [MAX_TOTAL_IMAGE_BYTES]

    def fetch(p) -> bytes | None:
        body = p.get("body") or {}
        size = body.get("size", 0)
        if size > MAX_IMAGE_BYTES or size > budget[0]:
            return None
        data = body.get("data")
        if not data and body.get("attachmentId"):
            data = svc.users().messages().attachments().get(
                userId="me", messageId=msg_id, id=body["attachmentId"]).execute().get("data")
        if not data:
            return None
        raw = _b64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
        budget[0] -= len(raw)
        return raw

    def walk(p):
        mime = (p.get("mimeType") or "").lower()
        heads = {x["name"].lower(): x["value"] for x in p.get("headers", []) or []}
        if mime.startswith("image/"):
            raw = fetch(p)
            if raw is not None:
                uri = _data_uri(mime, raw)
                cid = heads.get("content-id", "").strip("<> ")
                if cid:
                    cids[cid] = uri
                    cids.setdefault(cid.split("@")[0], uri)
                if not cid or "attachment" in heads.get("content-disposition", "").lower():
                    photos.append({"name": p.get("filename") or "photo", "src": uri})
        elif mime in ("text/plain", "text/html") and not p.get("filename"):
            data = (p.get("body") or {}).get("data")
            if data:
                txt = _b64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")
                (html_parts if mime == "text/html" else plain_parts).append(txt)
        for c in p.get("parts", []) or []:
            walk(c)
    walk(payload)
    return "\n".join(html_parts), "\n".join(plain_parts), cids, photos


def _finish(html_src: str, plain: str, cids: dict, photos: list) -> dict:
    out = {"body": _tidy(plain or _html_to_text(html_src)), "html": None, "photos": []}
    if html_src.strip():
        html_src = _inline_cids(_clean_html(html_src), cids)
        out["html"] = html_src
    used = set(_re.findall(r"data:image/[^\"')\s]+", out["html"] or ""))
    out["photos"] = [ph for ph in photos if ph["src"] not in used]
    return out


def read_message(account: str, msg_id: str) -> dict:
    """One full message for the touchscreen reader: HTML (if any), plain text, and photos as data: URIs."""
    if not _ID_OK.match(msg_id or ""):
        return {"ok": False, "error": "bad message id"}
    acct = (account or "").lower().removeprefix("google:")
    try:
        if acct == "outlook":
            token = ms_token()
            if token is None:
                return {"ok": False, "error": "Outlook signed out"}
            m = graph_get(f"/me/messages/{msg_id}", {"$select": "subject,from,receivedDateTime,body,hasAttachments"}, token)
            dt = datetime.fromisoformat(m["receivedDateTime"].replace("Z", "+00:00")).astimezone(TZ)
            sender = (m.get("from") or {}).get("emailAddress") or {}
            body = m.get("body") or {}
            is_html = (body.get("contentType") or "").lower() == "html"
            cids, photos, budget = {}, [], MAX_TOTAL_IMAGE_BYTES
            if m.get("hasAttachments") or (is_html and "cid:" in (body.get("content") or "")):
                atts = graph_get(f"/me/messages/{msg_id}/attachments", None, token).get("value", [])
                for a in atts:
                    ctype = (a.get("contentType") or "").lower()
                    size = a.get("size", 0)
                    if not ctype.startswith("image/") or not a.get("contentBytes") or size > MAX_IMAGE_BYTES or size > budget:
                        continue
                    budget -= size
                    uri = f"data:{ctype};base64,{a['contentBytes']}"
                    if a.get("contentId"):
                        cids[a["contentId"].strip("<> ")] = uri
                    if not a.get("isInline"):
                        photos.append({"name": a.get("name") or "photo", "src": uri})
            content = body.get("content", "")
            fin = _finish(content if is_html else "", "" if is_html else content, cids, photos)
            return {"ok": True, "subject": m.get("subject") or "(no subject)", "from": sender.get("name", ""),
                    "from_address": sender.get("address", ""), "received": _when(dt), **fin}
        if acct not in google_accounts():
            return {"ok": False, "error": f"No account '{account}'"}
        svc = google_service("gmail", "v1", acct)
        if svc is None:
            return {"ok": False, "error": "signed out, run google_auth.py again"}
        m = svc.users().messages().get(userId="me", id=msg_id, format="full").execute()
        h = {x["name"]: x["value"] for x in m.get("payload", {}).get("headers", [])}
        sender = h.get("From", "")
        addr = _re.search(r"<([^>]+)>", sender)
        dt = datetime.fromtimestamp(int(m.get("internalDate", "0")) / 1000, TZ)
        html_src, plain, cids, photos = _gmail_parts(svc, msg_id, m.get("payload", {}))
        fin = _finish(html_src, plain or ("" if html_src else m.get("snippet", "")), cids, photos)
        return {"ok": True, "subject": h.get("Subject", "(no subject)"),
                "from": sender.split("<")[0].strip().strip('"') or sender,
                "from_address": addr.group(1) if addr else sender, "received": _when(dt), **fin}
    except Exception as e:
        return {"ok": False, "error": f"Couldn't open message: {e}"}


def _apply_seen(res: dict) -> dict:
    """Mail opened on the Pi counts as read in JARVIS (applied after caching, so it's instant)."""
    if not res.get("ok") or not res.get("messages"):
        return res
    done = seen.mail_seen()
    msgs = [{**m, "unread": m.get("unread", True) and seen.mail_key(m.get("account", ""), m.get("id", "")) not in done}
            for m in res["messages"]]
    return {**res, "messages": msgs}


def mail_list(account: str, limit: int = 20) -> dict:
    """Inbox list for one account's dashboard page, read and unread."""
    return _apply_seen(cached(f"list:{account}:{limit}", 60, lambda: recent_emails(account, "", limit)))


# ---------- weather ----------
WMO = {0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "overcast", 45: "foggy", 48: "foggy",
       51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 61: "light rain", 63: "rain", 65: "heavy rain",
       66: "freezing rain", 67: "freezing rain", 71: "light snow", 73: "snow", 75: "heavy snow", 77: "snow grains",
       80: "rain showers", 81: "rain showers", 82: "heavy showers", 85: "snow showers", 86: "heavy snow showers",
       95: "thunderstorms", 96: "thunderstorms with hail", 99: "thunderstorms with hail"}


def weather() -> dict:
    def fetch():
        try:
            r = httpx.get("https://api.open-meteo.com/v1/forecast", timeout=8, params={
                "latitude": LAT, "longitude": LON, "timezone": str(TZ), "forecast_days": 3,
                "temperature_unit": "fahrenheit", "wind_speed_unit": "mph",
                "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m",
                "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"})
            r.raise_for_status()
            j = r.json()
        except Exception as e:
            return {"ok": False, "error": f"Weather unavailable: {e}"}
        c, d = j["current"], j["daily"]
        days = [{"day": ["today", "tomorrow", "day after tomorrow"][i],
                 "conditions": WMO.get(d["weather_code"][i], "mixed"),
                 "high": round(d["temperature_2m_max"][i]), "low": round(d["temperature_2m_min"][i]),
                 "rain_chance": d["precipitation_probability_max"][i]} for i in range(3)]
        return {"ok": True, "now": {"temp": round(c["temperature_2m"]), "feels_like": round(c["apparent_temperature"]),
                                    "conditions": WMO.get(c["weather_code"], "mixed"),
                                    "wind_mph": round(c["wind_speed_10m"])}, "days": days}
    return cached("wx", 600, fetch)


def weather_alerts() -> dict:
    """Active National Weather Service alerts for this location."""
    def fetch():
        try:
            r = httpx.get("https://api.weather.gov/alerts/active", params={"point": f"{LAT},{LON}"}, timeout=8,
                          headers={"User-Agent": "JARVIS home assistant (personal use)", "Accept": "application/geo+json"})
            r.raise_for_status()
            feats = r.json().get("features", [])
        except Exception as e:
            return {"ok": False, "error": f"Alerts unavailable: {e}"}
        alerts = [{"event": f["properties"].get("event", "Alert"),
                   "headline": f["properties"].get("headline", ""),
                   "severity": f["properties"].get("severity", "")} for f in feats]
        return {"ok": True, "alerts": alerts}
    return cached("alerts", 300, fetch)


# ---------- reminders and timers ----------
_rem_lock = threading.Lock()


def _load_reminders() -> list:
    try:
        return json.loads(REMINDERS_FILE.read_text())
    except (OSError, ValueError):
        return []


def _save_reminders(items: list):
    tmp = REMINDERS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, indent=2))
    tmp.replace(REMINDERS_FILE)


def resolve_time(in_minutes: float | None = None, at: str | None = None, day: str | None = None) -> datetime:
    """Turn the AI's simple inputs into a real time.
    in_minutes: relative ("in 20 minutes"). at: "HH:MM" 24-hour. day: "today", "tomorrow" or a weekday name.
    With `at` and no day, picks the next time that clock time comes around."""
    base = now()
    if in_minutes is not None:
        return base + timedelta(minutes=float(in_minutes))
    if not at:
        raise ValueError("Need in_minutes or at")
    hh, mm = (int(x) for x in at.strip().split(":"))
    t = base.replace(hour=hh, minute=mm, second=0, microsecond=0)
    d = (day or "").strip().lower()
    if d == "tomorrow":
        return t + timedelta(days=1)
    names = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
    if d in names:
        ahead = (names.index(d) - base.weekday()) % 7
        t = t + timedelta(days=ahead)
        return t if t > base else t + timedelta(days=7)
    return t if t > base else t + timedelta(days=1)


def spoken_when(t: datetime) -> str:
    base = now()
    if t.date() == base.date():
        day = "today"
    elif t.date() == (base + timedelta(days=1)).date():
        day = "tomorrow"
    else:
        day = t.strftime("%A")
    return f"{t.strftime('%-I:%M %p')} {day}"


def add_reminder(text: str, when: datetime, kind: str = "reminder") -> dict:
    with _rem_lock:
        items = _load_reminders()
        item = {"id": uuid.uuid4().hex[:8], "text": text, "due": when.isoformat(), "kind": kind}
        items.append(item)
        _save_reminders(items)
    return {"ok": True, **item, "when": spoken_when(when)}


def list_reminders() -> list:
    return sorted(_load_reminders(), key=lambda r: r["due"])


def cancel_reminder(keyword: str) -> int:
    with _rem_lock:
        items = _load_reminders()
        keep = [r for r in items if keyword.lower() not in r["text"].lower()]
        _save_reminders(keep)
        return len(items) - len(keep)


def pop_due() -> list:
    """Remove and return reminders whose time has come."""
    with _rem_lock:
        items = _load_reminders()
        t = now()
        due = [r for r in items if datetime.fromisoformat(r["due"]) <= t]
        if due:
            _save_reminders([r for r in items if r not in due])
        return due


# ---------- briefing ----------
def briefing_data() -> dict:
    """Everything for a morning briefing, for the AI to turn into speech."""
    return {"date": now().strftime("%A, %B %-d"), "weather": weather(), "alerts": weather_alerts(),
            "calendar_today": calendar_events(days=1), "email": unread_emails(),
            "reminders_today": [r for r in list_reminders()
                                if datetime.fromisoformat(r["due"]).date() == now().date()],
            "signin_warnings": signin_warnings()}
