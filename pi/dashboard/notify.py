"""iPhone notifications for JARVIS, via ancs4linux (Apple Notification Center Service over Bluetooth).

ancs4linux's observer service emits two D-Bus signals on the system bus:
  ShowNotification(json)   {"app_name", "app_id", "title", "body", "id", "device_handle", ...}
  DismissNotification(id)  the phone removed a notification
Receiving them needs root or the `ancs4linux` group (its D-Bus policy).

Quirk handled here: ShowNotification ids are the phone's id plus a random per-session offset that
is a multiple of 1000, but DismissNotification reports the phone's raw id. We match them back up.
"""
import json
import threading
import time
import unicodedata
from collections import OrderedDict

MAX_KEEP = 100
KEEP_SECONDS = 48 * 3600
OBSERVER = "ancs4linux.Observer"


def clean(s: str) -> str:
    """Drop invisible formatting characters (Snapchat wraps names in left-to-right marks)."""
    return "".join(ch for ch in (s or "") if unicodedata.category(ch) != "Cf").strip()


class NotificationStore:
    def __init__(self, on_new=None, on_removed=None):
        self.items: "OrderedDict[int, dict]" = OrderedDict()
        self.lock = threading.Lock()
        self.on_new = on_new            # called with the stored dict for each new notification
        self.on_removed = on_removed    # called with the id when the phone clears one

    def add(self, raw_json: str) -> dict | None:
        try:
            d = json.loads(raw_json)
        except ValueError:
            return None
        n = {"id": int(d.get("id", 0)), "app": clean(d.get("app_name") or d.get("app_id") or "App"),
             "app_id": d.get("app_id", ""), "title": clean(d.get("title", "")), "body": clean(d.get("body", "")),
             "device": d.get("device_handle", ""), "ts": time.time()}
        with self.lock:
            self.items.pop(n["id"], None)        # "modified" notifications re-arrive with the same id
            self.items[n["id"]] = n
            self._prune()
        if self.on_new:
            self.on_new(n)
        return n

    def dismiss_raw(self, raw_id: int) -> int | None:
        """Phone cleared a notification; raw_id lacks the session offset. Returns our id if matched."""
        with self.lock:
            for nid in reversed(self.items):
                diff = nid - raw_id
                if diff == 0 or (diff > 0 and diff % 1000 == 0):
                    del self.items[nid]
                    break
            else:
                return None
        if self.on_removed:
            self.on_removed(nid)
        return nid

    def remove(self, nid: int) -> dict | None:
        with self.lock:
            return self.items.pop(nid, None)

    def clear(self) -> list[dict]:
        with self.lock:
            gone = list(self.items.values())
            self.items.clear()
            return gone

    def list(self) -> list[dict]:
        with self.lock:
            self._prune()
            return sorted(self.items.values(), key=lambda n: n["ts"], reverse=True)

    def _prune(self):
        cutoff = time.time() - KEEP_SECONDS
        for nid in [k for k, v in self.items.items() if v["ts"] < cutoff]:
            del self.items[nid]
        while len(self.items) > MAX_KEEP:
            self.items.popitem(last=False)


class Listener:
    """Subscribes to ancs4linux on the system bus in a background GLib loop."""

    def __init__(self, store: NotificationStore):
        self.store = store
        self.bus = None
        self.error = None

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        try:
            from gi.repository import Gio, GLib
        except Exception as e:
            self.error = f"python3-gi missing: {e}"
            return
        while True:
            try:
                self.bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)

                def on_signal(conn, sender, path, iface, name, params, *_):
                    if name == "ShowNotification":
                        self.store.add(params.unpack()[0])
                    elif name == "DismissNotification":
                        self.store.dismiss_raw(int(params.unpack()[0]))
                self.bus.signal_subscribe(OBSERVER, OBSERVER, None, "/", None, Gio.DBusSignalFlags.NONE, on_signal)
                self.error = None
                GLib.MainLoop().run()
            except Exception as e:     # bus hiccup: retry rather than dying silently
                self.error = str(e)
                time.sleep(10)

    def clear_on_phone(self, n: dict) -> bool:
        """Ask the iPhone to clear the notification (its 'Clear' action)."""
        if not self.bus or not n.get("device"):
            return False
        try:
            from gi.repository import GLib
            self.bus.call_sync(OBSERVER, "/", OBSERVER, "InvokeDeviceAction",
                               GLib.Variant("(sub)", (n["device"], n["id"], False)), None, 0, 5000, None)
            return True
        except Exception:
            return False
