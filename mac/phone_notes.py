"""Copy of recent iPhone notifications, pushed by the Pi, so voice and the briefing can use them.
data/phone_notifications.json: newest 200, last 48 hours."""
import json
import os
import threading
import time
from pathlib import Path

DATA = Path(os.environ.get("JARVIS_DATA", Path(__file__).resolve().parent / "data"))
FILE = DATA / "phone_notifications.json"
KEEP = 200
KEEP_SECONDS = 48 * 3600
_lock = threading.Lock()


def _load() -> list:
    try:
        return json.loads(FILE.read_text())
    except (OSError, ValueError):
        return []


def _save(items: list):
    DATA.mkdir(parents=True, exist_ok=True)
    cutoff = time.time() - KEEP_SECONDS
    items = [n for n in items if n.get("ts", 0) >= cutoff][-KEEP:]
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(items))
    tmp.replace(FILE)


def push(n: dict):
    with _lock:
        items = [x for x in _load() if x.get("id") != n.get("id")]
        items.append({"id": int(n.get("id", 0)), "app": str(n.get("app", ""))[:60], "title": str(n.get("title", ""))[:200],
                      "body": str(n.get("body", ""))[:500], "ts": float(n.get("ts") or time.time())})
        _save(items)


def remove(ids: list):
    ids = {int(i) for i in ids}
    with _lock:
        _save([x for x in _load() if x.get("id") not in ids])


def recent(hours: float = 12, app: str = "") -> list:
    cutoff = time.time() - hours * 3600
    a = (app or "").lower()
    return sorted([n for n in _load() if n.get("ts", 0) >= cutoff and (not a or a in n.get("app", "").lower())],
                  key=lambda n: n["ts"], reverse=True)


def summary(hours: float = 12) -> dict:
    items = recent(hours)
    by_app: dict[str, int] = {}
    for n in items:
        by_app[n["app"]] = by_app.get(n["app"], 0) + 1
    return {"count": len(items), "by_app": by_app}
