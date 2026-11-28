"""Checks that JARVIS can read Messages on this Mac. Prints structure and counts only,
never message text, names or phone numbers, so the output is safe to share.

    cd ~/jarvis/mac && .venv/bin/python messages_check.py
"""
import platform
import sqlite3
import time
from pathlib import Path

DB = Path.home() / "Library/Messages/chat.db"
APPLE_EPOCH = 978307200  # 2001-01-01


def decode_attributed(blob: bytes) -> str | None:
    """Pull the plain string out of an attributedBody typedstream blob."""
    if not blob:
        return None
    i = blob.find(b"NSString")
    if i < 0:
        return None
    j = blob.find(b"\x01\x2b", i)       # '+' marks the start of the string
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


print("macOS:", platform.mac_ver()[0])
print("Database exists:", DB.exists())
try:
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    con.execute("select count(*) from message").fetchone()
except Exception as e:
    print("CANNOT READ:", e)
    print("-> Full Disk Access is missing for this Python. Check System Settings > Privacy & Security > Full Disk Access.")
    raise SystemExit(1)

tables = [r[0] for r in con.execute("select name from sqlite_master where type='table' order by name")]
print("Tables:", ", ".join(t for t in tables if t in ("message", "chat", "handle", "chat_message_join", "chat_handle_join", "attachment", "message_attachment_join")))
for t in ("message", "chat", "handle"):
    cols = [r[1] for r in con.execute(f"pragma table_info({t})")]
    print(f"{t} columns ({len(cols)}):", ", ".join(cols))

total = con.execute("select count(*) from message").fetchone()[0]
chats = con.execute("select count(*) from chat").fetchone()[0]
with_text = con.execute("select count(*) from message where text is not null and text != ''").fetchone()[0]
with_body = con.execute("select count(*) from message where attributedBody is not null").fetchone()[0]
print(f"Messages: {total}  Conversations: {chats}  plain text: {with_text}  attributedBody: {with_body}")

rows = con.execute("select text, attributedBody from message where attributedBody is not null "
                   "order by date desc limit 50").fetchall()
ok = sum(1 for t, b in rows if decode_attributed(b))
match = sum(1 for t, b in rows if t and decode_attributed(b) == t)
print(f"Decoded {ok}/{len(rows)} recent attributedBody blobs (matches text column where present: {match})")

last = con.execute("select max(date) from message").fetchone()[0]
if last:
    secs = last / 1e9 if last > 1e12 else last
    age = time.time() - (secs + APPLE_EPOCH)
    print(f"Newest message: {age / 60:.0f} minutes ago")
services = con.execute("select service, count(*) from message group by service").fetchall()
print("By service:", ", ".join(f"{s or 'unknown'}={n}" for s, n in services))
print("All good." if total and (ok == len(rows)) else "Send this output to Claude.")
