"""Read-only access to iMessage/SMS on this Mac (Messages app database) plus contact names.

Requires Full Disk Access for JARVIS's Python. Never writes to the Messages database.
Message text lives in `text` or, on recent macOS, inside the `attributedBody` blob.
"""
import base64
import glob
import os
import re
import sqlite3
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import seen

HOME = Path(os.environ.get("JARVIS_HOME", Path.home()))
CHAT_DB = Path(os.environ.get("JARVIS_CHAT_DB", HOME / "Library/Messages/chat.db"))
AB_GLOB = os.environ.get("JARVIS_ADDRESSBOOK_GLOB",
                         str(HOME / "Library/Application Support/AddressBook/**/AddressBook-v22.abcddb"))
DATA = Path(os.environ.get("JARVIS_DATA", Path(__file__).resolve().parent / "data"))
THUMBS = DATA / "thumbs"
TZ = ZoneInfo(os.environ.get("JARVIS_TZ", "America/New_York"))
APPLE_EPOCH = datetime(2001, 1, 1, tzinfo=timezone.utc)
UNREAD_WINDOW_DAYS = 14          # old unread junk (spam SMS) doesn't count
MAX_THUMBS_PER_THREAD = 12
THUMB_PX = 700


def now() -> datetime:
    return datetime.now(TZ)


# ---------- low level ----------
def connect() -> sqlite3.Connection:
    con = sqlite3.connect(f"file:{CHAT_DB}?mode=ro", uri=True, timeout=5)
    con.row_factory = sqlite3.Row
    return con


def available() -> dict:
    try:
        with connect() as con:
            con.execute("select 1 from message limit 1").fetchone()
        return {"ok": True}
    except Exception as e:
        hint = " (grant Full Disk Access to JARVIS's Python)" if "authoriz" in str(e) or "unable to open" in str(e) else ""
        return {"ok": False, "error": f"Can't read Messages: {e}{hint}"}


def to_dt(apple: int | None) -> datetime | None:
    if not apple:
        return None
    secs = apple / 1e9 if apple > 1e12 else apple
    return (APPLE_EPOCH + timedelta(seconds=secs)).astimezone(TZ)


def to_apple(dt: datetime) -> int:
    return int((dt - APPLE_EPOCH).total_seconds() * 1e9)


def decode_attributed(blob: bytes | None) -> str | None:
    """Plain string from an attributedBody typedstream blob."""
    if not blob:
        return None
    i = blob.find(b"NSString")
    if i < 0:
        return None
    j = blob.find(b"\x01\x2b", i)
    if j < 0 or j - i > 16:
        return None
    k = j + 2
    n = blob[k]
    k += 1
    if n == 0x81:
        n = int.from_bytes(blob[k:k + 2], "little"); k += 2
    elif n == 0x82:
        n = int.from_bytes(blob[k:k + 3], "little"); k += 3
    elif n == 0x83:
        n = int.from_bytes(blob[k:k + 4], "little"); k += 4
    try:
        return blob[k:k + n].decode("utf-8")
    except UnicodeDecodeError:
        return None


def when(dt: datetime | None) -> str:
    if dt is None:
        return ""
    d = (now().date() - dt.date()).days
    if d == 0:
        return dt.strftime("%-I:%M %p")
    if d == 1:
        return "Yesterday " + dt.strftime("%-I:%M %p")
    if d < 7:
        return dt.strftime("%A %-I:%M %p")
    return dt.strftime("%b %-d")


# ---------- contacts ----------
_contacts = {"t": 0.0, "map": {}}
_contacts_lock = threading.Lock()


def norm_handle(h: str) -> str:
    h = (h or "").strip().lower()
    if "@" in h:
        return h
    digits = re.sub(r"\D", "", h)
    return digits[-10:] if len(digits) >= 10 else digits


def pretty_handle(h: str) -> str:
    d = re.sub(r"\D", "", h or "")
    if "@" not in (h or "") and len(d) in (10, 11) and (len(d) == 10 or d[0] == "1"):
        d = d[-10:]
        return f"({d[:3]}) {d[3:6]}-{d[6:]}"
    return h


def contacts() -> dict:
    """handle (last 10 digits or email) -> display name, from the Mac's Contacts. Refreshed every 10 min."""
    with _contacts_lock:
        if time.time() - _contacts["t"] < 600:
            return _contacts["map"]
        names = {}
        for path in glob.glob(AB_GLOB, recursive=True):
            try:
                con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=3)
                people = {}
                for pk, first, last, org in con.execute(
                        "select Z_PK, ZFIRSTNAME, ZLASTNAME, ZORGANIZATION from ZABCDRECORD"):
                    name = " ".join(x for x in (first, last) if x) or org
                    if name:
                        people[pk] = name
                for owner, num in con.execute("select ZOWNER, ZFULLNUMBER from ZABCDPHONENUMBER"):
                    if owner in people and num:
                        names[norm_handle(num)] = people[owner]
                for owner, addr in con.execute("select ZOWNER, ZADDRESS from ZABCDEMAILADDRESS"):
                    if owner in people and addr:
                        names[addr.strip().lower()] = people[owner]
                con.close()
            except Exception:
                continue
        _contacts.update(t=time.time(), map=names)
        return names


def name_for(handle: str) -> str:
    return contacts().get(norm_handle(handle)) or pretty_handle(handle)


# ---------- messages ----------
REACTION = "associated_message_type between 2000 and 3999"


def message_text(row) -> str:
    if row["date_retracted"]:
        return "(unsent)"
    t = row["text"] or decode_attributed(row["attributedBody"]) or ""
    t = t.replace("￼", "").strip()   # object-replacement char marks inline attachments
    if not t and row["cache_has_attachments"]:
        return "[Attachment]"
    if not t and row["balloon_bundle_id"]:
        return "[iMessage app]"
    return t


def _chat_names(con, chat_ids: list[int]) -> dict:
    """chat id -> (display name, is_group)."""
    out = {}
    q = ",".join("?" * len(chat_ids)) or "NULL"
    members: dict[int, list[str]] = {}
    for r in con.execute(f"select chj.chat_id, h.id from chat_handle_join chj join handle h on h.ROWID = chj.handle_id "
                         f"where chj.chat_id in ({q})", chat_ids):
        members.setdefault(r[0], []).append(r[1])
    for r in con.execute(f"select ROWID, display_name, chat_identifier, style from chat where ROWID in ({q})", chat_ids):
        people = members.get(r["ROWID"], [])
        group = r["style"] == 43 or len(people) > 1
        if r["display_name"]:
            name = r["display_name"]
        elif group:
            known = contacts()
            # first names for saved contacts, full formatted number otherwise; named people first
            names = [known[norm_handle(p)].split(" ")[0] for p in people if norm_handle(p) in known]
            names += [pretty_handle(p) for p in people if norm_handle(p) not in known]
            name = ", ".join(names[:3]) + (f" +{len(names) - 3}" if len(names) > 3 else "")
        else:
            name = name_for(people[0] if people else r["chat_identifier"])
        out[r["ROWID"]] = (name, group)
    return out


MSG_COLS = ("m.ROWID, m.text, m.attributedBody, m.date, m.is_from_me, m.is_read, m.cache_has_attachments, "
            "m.balloon_bundle_id, m.date_retracted, m.service, h.id as handle")


def conversations(limit: int = 30) -> dict:
    """Most recent conversations with last message and unread count."""
    try:
        with connect() as con:
            rows = con.execute(f"""
                select cmj.chat_id, max(m.date) as last_date from chat_message_join cmj
                join message m on m.ROWID = cmj.message_id
                where m.item_type = 0 and not ({REACTION})
                group by cmj.chat_id order by last_date desc limit ?""", (limit,)).fetchall()
            ids = [r["chat_id"] for r in rows]
            names = _chat_names(con, ids)
            since = to_apple(now() - timedelta(days=UNREAD_WINDOW_DAYS))
            out = []
            for r in rows:
                last = con.execute(f"""select {MSG_COLS} from message m join chat_message_join cmj on cmj.message_id = m.ROWID
                    left join handle h on h.ROWID = m.handle_id
                    where cmj.chat_id = ? and m.item_type = 0 and not ({REACTION})
                    order by m.date desc limit 1""", (r["chat_id"],)).fetchone()
                unread = con.execute(f"""select count(*) from message m join chat_message_join cmj on cmj.message_id = m.ROWID
                    where cmj.chat_id = ? and m.is_read = 0 and m.is_from_me = 0 and m.item_type = 0
                    and m.is_system_message = 0 and not ({REACTION}) and m.date > ? and m.ROWID > ?""",
                    (r["chat_id"], since, seen.chat_seen_upto(r["chat_id"]))).fetchone()[0]
                name, group = names.get(r["chat_id"], ("(unknown)", False))
                out.append({"id": r["chat_id"], "name": name, "group": group, "unread": unread,
                            "last": message_text(last), "last_from_me": bool(last["is_from_me"]),
                            "when": when(to_dt(last["date"])), "sms": last["service"] == "SMS"})
    except Exception as e:
        return {"ok": False, "error": f"Can't read Messages: {e}"}
    return {"ok": True, "conversations": out, "unread": sum(c["unread"] for c in out)}


def _thumb(att_id: int, path: str) -> str | None:
    """Small JPEG (data URI) for a photo attachment. HEIC from iPhones is converted with macOS's sips."""
    src = Path(os.path.expanduser(path)) if path else None
    if not src or not src.exists():
        return None
    THUMBS.mkdir(parents=True, exist_ok=True)
    out = THUMBS / f"{att_id}.jpg"
    if not out.exists():
        try:
            subprocess.run(["sips", "-s", "format", "jpeg", "-Z", str(THUMB_PX), str(src), "--out", str(out)],
                           capture_output=True, timeout=20, check=True)
        except Exception:
            return None
    return "data:image/jpeg;base64," + base64.b64encode(out.read_bytes()).decode()


VIDEOS = DATA / "videos"
FFMPEG_CANDIDATES = ["/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg"]
ATTACH_ROOT = HOME / "Library/Messages/Attachments"
_video_locks: dict[int, threading.Lock] = {}
_video_locks_guard = threading.Lock()


def _attachment_path(path: str | None) -> Path | None:
    """Real file for an attachment, only if it lives inside the Messages attachments folder."""
    if not path:
        return None
    src = Path(os.path.expanduser(path)).resolve()
    try:
        src.relative_to(ATTACH_ROOT.resolve())
    except ValueError:
        return None
    return src if src.exists() else None


def _poster(att_id: int, path: str) -> str | None:
    """Preview frame for a video (macOS Quick Look), as a small JPEG data URI."""
    src = _attachment_path(path)
    if not src:
        return None
    THUMBS.mkdir(parents=True, exist_ok=True)
    out = THUMBS / f"v{att_id}.jpg"
    if not out.exists():
        tmp = THUMBS / f"ql{att_id}"
        tmp.mkdir(exist_ok=True)
        try:
            subprocess.run(["qlmanage", "-t", "-s", str(THUMB_PX), "-o", str(tmp), str(src)],
                           capture_output=True, timeout=20)
            pngs = list(tmp.glob("*.png"))
            if pngs:
                subprocess.run(["sips", "-s", "format", "jpeg", str(pngs[0]), "--out", str(out)],
                               capture_output=True, timeout=20, check=True)
        except Exception:
            pass
        finally:
            for f in tmp.glob("*"):
                f.unlink()
            tmp.rmdir()
    if not out.exists():
        return None
    return "data:image/jpeg;base64," + base64.b64encode(out.read_bytes()).decode()


def video_file(att_id: int) -> tuple[Path | None, str]:
    """H.264 MP4 copy of a video attachment, converted on first request and cached.
    iPhone videos are usually HEVC, which Chromium on the Pi can't play."""
    try:
        with connect() as con:
            row = con.execute("select filename, mime_type from attachment where ROWID = ?", (att_id,)).fetchone()
    except Exception as e:
        return None, f"Can't read Messages: {e}"
    if not row or not (row["mime_type"] or "").lower().startswith("video/"):
        return None, "Not a video"
    src = _attachment_path(row["filename"])
    if not src:
        return None, "Video file isn't on this Mac (it may not have downloaded yet)"
    VIDEOS.mkdir(parents=True, exist_ok=True)
    out = VIDEOS / f"{att_id}.mp4"
    with _video_locks_guard:
        lock = _video_locks.setdefault(att_id, threading.Lock())
    with lock:                       # the browser may ask several times at once; convert only once
        if out.exists():
            return out, ""
        ffmpeg = next((p for p in FFMPEG_CANDIDATES if Path(p).exists()), None)
        if not ffmpeg:
            return None, "Video playback needs ffmpeg on the Mac: brew install ffmpeg"
        tmp = VIDEOS / f"{att_id}.part.mp4"
        try:
            subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-i", str(src),
                            "-vf", "scale='min(960,iw)':-2", "-c:v", "libx264", "-preset", "veryfast", "-crf", "24",
                            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(tmp)],
                           capture_output=True, timeout=300, check=True)
            tmp.replace(out)
        except subprocess.CalledProcessError as e:
            tmp.unlink(missing_ok=True)
            return None, "Couldn't convert video: " + (e.stderr or b"").decode(errors="replace")[-200:]
        except subprocess.TimeoutExpired:
            tmp.unlink(missing_ok=True)
            return None, "Video took too long to convert"
    return out, ""


def thread(chat_id: int, limit: int = 60) -> dict:
    """Recent messages in one conversation, oldest first, with photo thumbnails."""
    try:
        with connect() as con:
            names = _chat_names(con, [chat_id])
            if chat_id not in names:
                return {"ok": False, "error": "No such conversation"}
            rows = con.execute(f"""select {MSG_COLS} from message m join chat_message_join cmj on cmj.message_id = m.ROWID
                left join handle h on h.ROWID = m.handle_id
                where cmj.chat_id = ? and m.item_type = 0 and not ({REACTION})
                order by m.date desc limit ?""", (chat_id, limit)).fetchall()
            thumbs_left = MAX_THUMBS_PER_THREAD
            msgs = []
            for r in rows:   # newest first, so the thumbnail budget goes to recent photos
                photos, files, videos = [], [], []
                if r["cache_has_attachments"]:
                    for a in con.execute("""select a.ROWID, a.filename, a.mime_type, a.transfer_name from attachment a
                            join message_attachment_join maj on maj.attachment_id = a.ROWID where maj.message_id = ?""",
                                         (r["ROWID"],)):
                        mime = (a["mime_type"] or "").lower()
                        if mime.startswith("image/") and thumbs_left > 0:
                            uri = _thumb(a["ROWID"], a["filename"])
                            if uri:
                                photos.append(uri); thumbs_left -= 1
                                continue
                        if mime.startswith("video/"):
                            videos.append({"id": a["ROWID"], "poster": _poster(a["ROWID"], a["filename"]),
                                           "name": a["transfer_name"] or "Video"})
                            continue
                        files.append(a["transfer_name"] or "Attachment")
                text = message_text(r)
                if text == "[Attachment]" and (photos or files or videos):
                    text = ""
                msgs.append({"from_me": bool(r["is_from_me"]), "sender": "" if r["is_from_me"] else name_for(r["handle"] or ""),
                             "text": text, "when": when(to_dt(r["date"])), "photos": photos, "files": files,
                             "videos": videos})
    except Exception as e:
        return {"ok": False, "error": f"Can't read Messages: {e}"}
    name, group = names[chat_id]
    newest = max((r["ROWID"] for r in rows), default=0)
    msgs.reverse()
    return {"ok": True, "name": name, "group": group, "messages": msgs, "last_id": newest}


def recent_texts(contact: str = "", unread_only: bool = False, limit: int = 5) -> dict:
    """For the AI: latest messages, optionally from one person/group, optionally unread incoming only."""
    convs = conversations(limit=60)
    if not convs.get("ok"):
        return convs
    pool = convs["conversations"]
    if contact:
        c = contact.lower()
        pool = [x for x in pool if c in x["name"].lower()]
        if not pool:
            return {"ok": False, "error": f"No recent conversation with '{contact}'"}
        t = thread(pool[0]["id"], limit=limit)
        if not t.get("ok"):
            return t
        return {"ok": True, "conversation": t["name"], "messages": [
            {"from": "me" if m["from_me"] else m["sender"],
             "text": m["text"] or ", ".join(m["files"]) or ("[Video]" if m["videos"] else "[Photo]"),
             "when": m["when"]} for m in t["messages"]]}
    if unread_only:
        pool = [x for x in pool if x["unread"]]
    return {"ok": True, "unread_total": convs["unread"], "conversations": [
        {"with": x["name"], "unread": x["unread"], "last": x["last"], "last_from_me": x["last_from_me"], "when": x["when"]}
        for x in pool[:limit]]}
