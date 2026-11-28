"""What you have already looked at on the Pi. JARVIS only has read access, so it can't mark mail
or texts as read at the source; instead it remembers what was opened on the touchscreen and stops
counting it as unread everywhere in JARVIS (badges, Today panel, voice).

data/seen.json: {"chats": {"<chat id>": <newest message ROWID seen>}, "mail": ["<account>|<id>", ...]}
"""
import json
import os
import threading
from pathlib import Path

DATA = Path(os.environ.get("JARVIS_DATA", Path(__file__).resolve().parent / "data"))
FILE = DATA / "seen.json"
MAX_MAIL = 3000   # keep the newest ids only
_lock = threading.Lock()


def _load() -> dict:
    try:
        d = json.loads(FILE.read_text())
        return {"chats": d.get("chats", {}), "mail": d.get("mail", [])}
    except (OSError, ValueError):
        return {"chats": {}, "mail": []}


def _save(d: dict):
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(d))
    tmp.replace(FILE)


def chat_seen_upto(chat_id: int) -> int:
    return int(_load()["chats"].get(str(chat_id), 0))


def mark_chat(chat_id: int, upto_rowid: int):
    with _lock:
        d = _load()
        if int(upto_rowid) > int(d["chats"].get(str(chat_id), 0)):
            d["chats"][str(chat_id)] = int(upto_rowid)
            _save(d)


def mail_key(account: str, msg_id: str) -> str:
    a = (account or "").lower()
    return f"{a if a.startswith(('google:', 'outlook')) else 'google:' + a}|{msg_id}"


def mail_seen() -> set:
    return set(_load()["mail"])


def mark_mail(account: str, msg_id: str):
    with _lock:
        d = _load()
        k = mail_key(account, msg_id)
        if k not in d["mail"]:
            d["mail"].append(k)
            d["mail"] = d["mail"][-MAX_MAIL:]
            _save(d)
