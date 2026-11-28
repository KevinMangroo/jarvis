"""Messages reader tests against a fake chat.db and Contacts database with the real schemas' relevant columns."""
import json
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_server import srv, TOKEN  # noqa: F401,E402


def typedstream(s: str) -> bytes:
    b = s.encode()
    head = (b"\x04\x0bstreamtyped\x81\xe8\x03\x84\x01@\x84\x84\x84\x12NSAttributedString\x00\x84\x84\x08NSObject"
            b"\x00\x85\x92\x84\x84\x84\x08NSString\x01\x94\x84\x01+")
    ln = bytes([len(b)]) if len(b) < 0x80 else b"\x81" + len(b).to_bytes(2, "little")
    return head + ln + b + b"\x86\x84\x02iI\x01"


@pytest.fixture()
def mdb(srv, tmp_path, monkeypatch):
    server, client = srv
    import messages as M
    chat_db, ab = tmp_path / "chat.db", tmp_path / "ab" / "Sources" / "X" / "AddressBook-v22.abcddb"
    ab.parent.mkdir(parents=True)
    monkeypatch.setattr(M, "CHAT_DB", chat_db)
    monkeypatch.setattr(M, "AB_GLOB", str(tmp_path / "ab" / "**" / "AddressBook-v22.abcddb"))
    monkeypatch.setattr(M, "THUMBS", tmp_path / "thumbs")
    monkeypatch.setattr(M, "VIDEOS", tmp_path / "videos")
    monkeypatch.setattr(M, "ATTACH_ROOT", tmp_path / "Attachments")
    M._contacts.update(t=0.0, map={})
    fixed = datetime(2026, 11, 15, 14, 0, tzinfo=M.TZ)
    monkeypatch.setattr(M, "now", lambda: fixed)

    c = sqlite3.connect(ab)
    c.executescript("""create table ZABCDRECORD (Z_PK integer, ZFIRSTNAME text, ZLASTNAME text, ZORGANIZATION text);
        create table ZABCDPHONENUMBER (ZOWNER integer, ZFULLNUMBER text);
        create table ZABCDEMAILADDRESS (ZOWNER integer, ZADDRESS text);
        insert into ZABCDRECORD values (1,'Mom',null,null),(2,'Sam','Lee',null),(3,null,null,'Pizza Place');
        insert into ZABCDPHONENUMBER values (1,'+1 (718) 555-0101'),(3,'718-555-0303');
        insert into ZABCDEMAILADDRESS values (2,'Sam@Example.com');""")
    c.commit(); c.close()

    c = sqlite3.connect(chat_db)
    c.executescript("""
        create table handle (ROWID integer primary key, id text, country text, service text, uncanonicalized_id text, person_centric_id text);
        create table chat (ROWID integer primary key, guid text, style integer, display_name text, chat_identifier text, service_name text);
        create table message (ROWID integer primary key, guid text, text text, attributedBody blob, handle_id integer,
            date integer, is_from_me integer, is_read integer, item_type integer default 0, is_system_message integer default 0,
            associated_message_type integer default 0, cache_has_attachments integer default 0, balloon_bundle_id text,
            date_retracted integer default 0, service text);
        create table chat_message_join (chat_id integer, message_id integer, message_date integer);
        create table chat_handle_join (chat_id integer, handle_id integer);
        create table attachment (ROWID integer primary key, filename text, mime_type text, transfer_name text, total_bytes integer);
        create table message_attachment_join (message_id integer, attachment_id integer);
        insert into handle values (1,'+17185550101','us','iMessage',null,null),(2,'sam@example.com','us','iMessage',null,null),
                                  (3,'+17185550303','us','SMS',null,null),(4,'+19175550404','us','iMessage',null,null);
        insert into chat values (1,'c1',45,null,'+17185550101','iMessage'),(2,'c2',45,null,'sam@example.com','iMessage'),
                                (3,'c3',43,null,'chat123','iMessage'),(4,'c4',43,'Fam Jam','chat456','iMessage'),
                                (5,'c5',45,null,'+17185550303','SMS');
        insert into chat_handle_join values (1,1),(2,2),(3,2),(3,4),(3,1),(4,1),(5,3);""")
    ap = lambda dt: M.to_apple(dt)
    msgs = [  # (chat, handle, from_me, read, minutes_ago, text, body, extra)
        (1, 1, 0, 0, 30, None, "Call me when you're up", {}),
        (1, 0, 1, 1, 60, "Morning!", None, {}),
        (1, 1, 0, 0, 29, None, None, {"associated_message_type": 2000}),        # a "loved" reaction: hidden
        (2, 2, 0, 1, 120, "Lunch tomorrow?", None, {}),
        (2, 0, 1, 1, 110, None, None, {"date_retracted": 5}),                     # unsent message
        (3, 4, 0, 0, 200, None, "Group plans?", {}),
        (4, 1, 0, 1, 300, None, None, {"cache_has_attachments": 1}),              # photo only
        (5, 3, 0, 0, 60 * 24 * 30, "Your order is ready", None, {"service": "SMS"}),  # old unread: not counted
    ]
    for i, (chat, h, me, read, mins, text, body, extra) in enumerate(msgs, start=1):
        row = {"ROWID": i, "guid": f"g{i}", "text": text, "attributedBody": typedstream(body or text) if (body or text) else None,
               "handle_id": h, "date": ap(fixed - timedelta(minutes=mins)), "is_from_me": me, "is_read": read,
               "service": "iMessage", **extra}
        cols = ",".join(row)
        c.execute(f"insert into message ({cols}) values ({','.join('?' * len(row))})", list(row.values()))
        c.execute("insert into chat_message_join values (?,?,?)", (chat, i, row["date"]))
    c.execute("insert into attachment values (1,'~/Library/Messages/Attachments/ab/IMG_1.heic','image/heic','IMG_1.heic',100)")
    c.execute("insert into message_attachment_join values (7,1)")
    (tmp_path / "Attachments" / "cd").mkdir(parents=True)
    (tmp_path / "Attachments" / "cd" / "IMG_2.MOV").write_bytes(b"fake mov")
    c.execute("insert into attachment values (2,?,'video/quicktime','IMG_2.MOV',8)", (str(tmp_path / "Attachments/cd/IMG_2.MOV"),))
    c.execute("insert into attachment values (3,'/etc/passwd','video/mp4','sneaky.mp4',8)")
    c.execute("insert into message_attachment_join values (7,2)")
    c.commit(); c.close()
    return M, server, client


def test_decode_matches_check_script(mdb):
    M, _, _ = mdb
    for s in ["hi", "x" * 400, "emoji \U0001F600 ok"]:
        assert M.decode_attributed(typedstream(s)) == s
    assert M.decode_attributed(None) is None and M.decode_attributed(b"garbage") is None


def test_conversations_names_unread_and_order(mdb):
    M, _, _ = mdb
    r = M.conversations()
    assert r["ok"]
    got = [(c["name"], c["unread"], c["last"]) for c in r["conversations"]]
    assert got == [
        ("Mom", 1, "Call me when you're up"),           # reaction ignored, contact name from phone
        ("Sam Lee", 0, "(unsent)"),                     # email handle matched case-insensitively
        ("Sam, Mom, (917) 555-0404", 1, "Group plans?"),  # unnamed group: first names / formatted numbers
        ("Fam Jam", 0, "[Attachment]"),                 # named group
        ("Pizza Place", 0, "Your order is ready"),      # organization name; 30-day-old unread not counted
    ]
    assert r["unread"] == 2
    assert r["conversations"][2]["group"] and not r["conversations"][0]["group"]


def test_thread_oldest_first_with_senders(mdb):
    M, _, _ = mdb
    t = M.thread(1)
    assert t["name"] == "Mom"
    assert [(m["from_me"], m["sender"], m["text"]) for m in t["messages"]] == [
        (True, "", "Morning!"), (False, "Mom", "Call me when you're up")]
    assert M.thread(999)["ok"] is False


def test_thread_photo_thumbnail_and_fallback(mdb, monkeypatch):
    M, _, _ = mdb
    t = M.thread(4)                                   # no sips here: falls back to the file name
    assert t["messages"][0]["files"] == ["IMG_1.heic"] and t["messages"][0]["text"] == ""
    monkeypatch.setattr(M, "_thumb", lambda att_id, path: "data:image/jpeg;base64,AAA")
    t = M.thread(4)
    assert t["messages"][0]["photos"] == ["data:image/jpeg;base64,AAA"] and t["messages"][0]["files"] == []


def test_recent_texts_for_ai(mdb):
    M, server, _ = mdb
    r = json.loads(server.tool_get_texts(contact="mom"))
    assert r["conversation"] == "Mom" and r["messages"][-1] == {"from": "Mom", "text": "Call me when you're up", "when": "1:30 PM"}
    r = json.loads(server.tool_get_texts(unread_only=True))
    assert r["unread_total"] == 2 and [c["with"] for c in r["conversations"]] == ["Mom", "Sam, Mom, (917) 555-0404"]
    assert "No recent conversation" in server.tool_get_texts(contact="Zed")


def test_endpoints_and_dashboard(mdb, monkeypatch):
    M, server, client = mdb
    import integrations as ix
    monkeypatch.setattr(ix, "weather_alerts", lambda: {"ok": True, "alerts": []})
    assert client.get("/messages/conversations").json()["unread"] == 2
    assert client.get("/messages/thread", params={"id": 2}).json()["name"] == "Sam Lee"
    d = client.get("/dashboard").json()
    assert d["texts"] == {"ok": True, "unread": 2, "from": ["Mom", "Sam, Mom, (917) 555-0404"]}


def test_no_access_is_graceful(mdb, monkeypatch, tmp_path):
    M, _, _ = mdb
    monkeypatch.setattr(M, "CHAT_DB", tmp_path / "missing" / "chat.db")
    assert M.conversations()["ok"] is False
    assert "Full Disk Access" in M.available()["error"]


def test_video_in_thread_and_streaming(mdb, monkeypatch, tmp_path):
    M, server, client = mdb
    monkeypatch.setattr(M, "_poster", lambda att_id, path: "data:image/jpeg;base64,POSTER")
    msg = M.thread(4)["messages"][0]
    assert msg["videos"] == [{"id": 2, "poster": "data:image/jpeg;base64,POSTER", "name": "IMG_2.MOV"}]
    assert msg["files"] == ["IMG_1.heic"]                      # photo still falls back without sips

    # No ffmpeg on the Mac: clear message
    monkeypatch.setattr(M, "FFMPEG_CANDIDATES", [str(tmp_path / "nope")])
    assert "brew install ffmpeg" in M.video_file(2)[1]
    # Paths outside the Messages attachments folder are refused; non-videos too
    assert M.video_file(3)[0] is None and M.video_file(1)[1] == "Not a video"

    # Fake ffmpeg: copies input to the last argument
    fake = tmp_path / "ffmpeg"
    fake.write_text('#!/bin/sh\nfor a; do last="$a"; done\nprintf "MP4DATA-0123456789" > "$last"\n')
    fake.chmod(0o755)
    monkeypatch.setattr(M, "FFMPEG_CANDIDATES", [str(fake)])
    path, err = M.video_file(2)
    assert err == "" and path.read_bytes() == b"MP4DATA-0123456789"
    r = client.get("/messages/video", params={"id": 2}, headers={"Range": "bytes=0-6"})
    assert r.status_code == 206 and r.content == b"MP4DATA" and r.headers["content-type"] == "video/mp4"
    assert client.get("/messages/video", params={"id": 3}).status_code == 404


def test_seen_on_pi_clears_unread_until_new_message(mdb):
    M, server, client = mdb
    assert M.conversations()["unread"] == 2
    t = M.thread(1)
    assert t["last_id"] == 2                                  # highest ROWID shown in Mom's chat
    assert client.post("/messages/seen", json={"id": 1, "last_id": t["last_id"]}).json() == {"ok": True}
    convs = {c["name"]: c["unread"] for c in M.conversations()["conversations"]}
    assert convs["Mom"] == 0 and M.conversations()["unread"] == 1
    # a newer message arrives: unread again
    import sqlite3
    c = sqlite3.connect(M.CHAT_DB)
    c.execute("insert into message (ROWID, guid, text, handle_id, date, is_from_me, is_read, service) values (9,'g9','Hello?',1,?,0,0,'iMessage')",
              (M.to_apple(M.now()),))
    c.execute("insert into chat_message_join values (1, 9, 0)"); c.commit(); c.close()
    assert {c["name"]: c["unread"] for c in M.conversations()["conversations"]}["Mom"] == 1
