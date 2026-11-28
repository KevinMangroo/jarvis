"""iPhone notification store: parsing, invisible-character cleanup, the ancs4linux dismiss-id quirk."""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dashboard"))
import notify  # noqa: E402

SNAP = {"device_name": "Kevin’s iPhone", "device_handle": "/org/bluez/hci0/dev_E8", "app_id": "com.toyopagroup.picaboo",
        "app_name": "Snapchat", "id": 68086048, "title": "‎Emily", "body": "‎sent you a chat • \U0001f525",
        "positive_action": None, "negative_action": "Clear"}
SMS = {**SNAP, "app_id": "com.apple.MobileSMS", "app_name": "Messages", "id": 68086046, "title": "Kate", "body": "Monkey"}


def test_add_cleans_invisible_marks():
    got = []
    s = notify.NotificationStore(on_new=got.append)
    n = s.add(json.dumps(SNAP))
    assert n["title"] == "Emily" and n["body"] == "sent you a chat • \U0001f525" and n["app"] == "Snapchat"
    assert got == [n] and s.add("not json") is None


def test_dismiss_matches_raw_id_despite_offset():
    removed = []
    s = notify.NotificationStore(on_removed=removed.append)
    s.add(json.dumps(SMS)); s.add(json.dumps(SNAP))
    assert s.dismiss_raw(46) == 68086046          # phone reports raw id 46; we stored 68086000 + 46
    assert [n["title"] for n in s.list()] == ["Emily"] and removed == [68086046]
    assert s.dismiss_raw(999) is None             # unknown: ignored


def test_modified_replaces_and_newest_first_and_prune(monkeypatch):
    s = notify.NotificationStore()
    s.add(json.dumps(SMS)); s.add(json.dumps(SNAP))
    s.add(json.dumps({**SMS, "body": "Monkey!!"}))          # modified notification, same id
    assert [n["body"] for n in s.list()] == ["Monkey!!", "sent you a chat • \U0001f525"]
    later = time.time() + notify.KEEP_SECONDS + 5
    monkeypatch.setattr(notify.time, "time", lambda: later)
    assert s.list() == []


def test_cap():
    s = notify.NotificationStore()
    for i in range(notify.MAX_KEEP + 7):
        s.add(json.dumps({**SNAP, "id": 1000 + i}))
    assert len(s.list()) == notify.MAX_KEEP
