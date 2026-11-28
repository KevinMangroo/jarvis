"""Network monitor for JARVIS (runs on the Mac).

- Every 15 s: ping the router and the internet (1.1.1.1). Averaged per minute, kept 24 h.
- Outages: internet unreachable for 30 s or more; cause = "router" if the router was unreachable too.
- Speed test every NET_SPEEDTEST_MINUTES (default 60) against Cloudflare's speed test servers:
  download and upload with 4 parallel streams for ~8 s each, plus ping and jitter.
- Wi-Fi details for the Mac (system_profiler) every minute.
- Devices on the network every 10 minutes: ping sweep of the /24, then the ARP table.
"""
import concurrent.futures as cf
import json
import os
import platform
import re
import socket
import statistics
import subprocess
import threading
import time
from pathlib import Path

import httpx

BASE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("JARVIS_DATA", BASE / "data"))
FILE = DATA / "network.json"
INTERNET_HOST = os.environ.get("NET_INTERNET_HOST", "1.1.1.1")
PING_EVERY = 15
SPEED_EVERY = max(10, int(os.environ.get("NET_SPEEDTEST_MINUTES", "60"))) * 60
DEVICES_EVERY = int(os.environ.get("NET_SCAN_MINUTES", "5")) * 60
CF = "https://speed.cloudflare.com"
IS_MAC = platform.system() == "Darwin"

lock = threading.Lock()
state = {"minutes": [], "speeds": [], "outages": [], "known": {}, "devices_ts": 0, "baseline_done": False}
live = {"router_ms": None, "internet_ms": None, "internet_loss": None, "router_loss": None, "online": None,
        "gateway": None, "wifi": None, "speed_running": False, "outage_since": None, "updated": 0}
_bucket = {"minute": 0, "r": [], "i": [], "loss": []}
_fails = {"n": 0, "router_down": False}


# ---------- storage ----------
def load():
    try:
        d = json.loads(FILE.read_text())
        with lock:
            for k in state:
                if k in d:
                    state[k] = d[k]
    except Exception:
        pass


def save():
    with lock:
        text = json.dumps(state)
    try:
        FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = FILE.with_suffix(".tmp")
        tmp.write_text(text)
        tmp.replace(FILE)
    except Exception:
        pass


# ---------- measurements ----------
def ping(host: str, count: int = 3) -> dict:
    """Packet loss %, average and jitter (stddev) in ms."""
    if not host:
        return {"loss": 100.0, "avg": None, "jitter": None}
    try:
        out = subprocess.run(["ping", "-c", str(count), "-i", "0.2", host], capture_output=True, text=True,
                             timeout=count + 4).stdout
    except Exception:
        return {"loss": 100.0, "avg": None, "jitter": None}
    return parse_ping(out)


def parse_ping(out: str) -> dict:
    m = re.search(r"(\d+) packets transmitted, (\d+) (?:packets )?received", out)
    sent, got = (int(m.group(1)), int(m.group(2))) if m else (1, 0)
    loss = round(100.0 * (sent - got) / sent, 1) if sent else 100.0
    t = re.search(r"= ([\d.]+)/([\d.]+)/([\d.]+)/([\d.]+) ms", out)
    return {"loss": loss, "avg": float(t.group(2)) if t else None, "jitter": float(t.group(4)) if t else None}


def default_gateway() -> str | None:
    try:
        if IS_MAC:
            out = subprocess.run(["route", "-n", "get", "default"], capture_output=True, text=True, timeout=3).stdout
            m = re.search(r"gateway:\s*([\d.]+)", out)
        else:
            out = subprocess.run(["ip", "route"], capture_output=True, text=True, timeout=3).stdout
            m = re.search(r"default via ([\d.]+)", out)
        return m.group(1) if m else None
    except Exception:
        return None


def quality(dbm) -> str:
    if dbm is None:
        return "unknown"
    return "excellent" if dbm >= -55 else "good" if dbm >= -67 else "fair" if dbm >= -75 else "poor"


def mac_wifi() -> dict:
    """Current Wi-Fi link of the Mac (or Ethernet if it isn't on Wi-Fi)."""
    try:
        out = subprocess.run(["system_profiler", "SPAirPortDataType", "-json"], capture_output=True, text=True,
                             timeout=20).stdout
        d = json.loads(out)
    except Exception:
        return {"connected": False, "error": "unavailable"}
    for iface in (d.get("SPAirPortDataType") or [{}])[0].get("spairport_airport_interfaces", []):
        cur = iface.get("spairport_current_network_information")
        if not cur:
            continue
        sig = re.findall(r"(-?\d+) dBm", str(cur.get("spairport_signal_noise", "")))
        signal, noise = (int(sig[0]), int(sig[1])) if len(sig) >= 2 else (None, None)
        chan = str(cur.get("spairport_network_channel", ""))
        band = "6 GHz" if "6GHz" in chan else "5 GHz" if "5GHz" in chan else "2.4 GHz" if "2GHz" in chan else ""
        name = cur.get("_name", "")
        return {"connected": True, "kind": "wifi", "ssid": "" if name.startswith("<") else name,
                "signal": signal, "noise": noise, "snr": (signal - noise) if signal is not None and noise is not None else None,
                "quality": quality(signal), "channel": chan.split(" ")[0], "band": band,
                "rate": cur.get("spairport_network_rate"), "phy": cur.get("spairport_network_phymode", ""),
                "security": str(cur.get("spairport_security_mode", "")).replace("spairport_security_mode_", "").replace("_", " ")}
    return {"connected": True, "kind": "ethernet"}


# ---------- speed test ----------
def _latency(client: httpx.Client, n: int = 12) -> tuple[float, float]:
    samples = []
    for _ in range(n):
        t = time.perf_counter()
        client.get(f"{CF}/__down", params={"bytes": 0}).raise_for_status()
        samples.append((time.perf_counter() - t) * 1000)
    samples = samples[2:]                                   # first requests include connection setup
    jitter = statistics.mean(abs(a - b) for a, b in zip(samples, samples[1:])) if len(samples) > 1 else 0.0
    return round(statistics.median(samples), 1), round(jitter, 1)


def _transfer(direction: str, seconds: float = 8.0, streams: int = 4) -> float:
    """Mbps over `seconds` with parallel streams."""
    total = [0]
    t_lock = threading.Lock()
    start = time.perf_counter()
    stop = start + seconds
    payload = os.urandom(4 * 1024 * 1024)

    def worker():
        with httpx.Client(timeout=15) as c:
            while time.perf_counter() < stop:
                try:
                    if direction == "down":
                        with c.stream("GET", f"{CF}/__down", params={"bytes": 50_000_000}) as r:
                            r.raise_for_status()
                            for chunk in r.iter_bytes(65536):
                                with t_lock:
                                    total[0] += len(chunk)
                                if time.perf_counter() >= stop:
                                    break
                    else:
                        c.post(f"{CF}/__up", content=payload).raise_for_status()
                        with t_lock:
                            total[0] += len(payload)
                except Exception:
                    time.sleep(0.2)

    with cf.ThreadPoolExecutor(streams) as ex:
        for f in [ex.submit(worker) for _ in range(streams)]:
            f.result()
    elapsed = time.perf_counter() - start
    return round(total[0] * 8 / elapsed / 1e6, 1) if elapsed > 0 else 0.0


def speed_test() -> dict:
    with lock:
        if live["speed_running"]:
            return {"ok": False, "error": "a speed test is already running"}
        live["speed_running"] = True
    try:
        with httpx.Client(timeout=10) as c:
            ping_ms, jitter = _latency(c)
        down = _transfer("down")
        up = _transfer("up")
        result = {"t": time.time(), "down": down, "up": up, "ping": ping_ms, "jitter": jitter, "server": "Cloudflare"}
        with lock:
            state["speeds"].append(result)
            del state["speeds"][:-200]
        save()
        return {"ok": True, **result}
    except Exception as e:
        return {"ok": False, "error": f"speed test failed: {e}"}
    finally:
        with lock:
            live["speed_running"] = False


# ---------- devices ----------
KNOWN_DAYS = 30            # forget devices not seen for this long
LIST_DAYS = 7              # show devices seen within this many days
NEW_ALERT_HOURS = 24
OUI_FILE = DATA / "oui.json"
MDNS_TYPES = ["_device-info._tcp.local.", "_companion-link._tcp.local.", "_airplay._tcp.local.",
              "_raop._tcp.local.", "_googlecast._tcp.local.", "_ipp._tcp.local.", "_printer._tcp.local.",
              "_smb._tcp.local.", "_hap._tcp.local.", "_spotify-connect._tcp.local.", "_workstation._tcp.local.",
              "_ssh._tcp.local.", "_sleep-proxy._udp.local.", "_amzn-wplay._tcp.local.", "_androidtvremote2._tcp.local."]


def _names() -> dict:
    """NET_DEVICE_NAMES=ip=Name,aa:bb:cc:dd:ee:ff=Name,... (IP or hardware address)."""
    names = {}
    for pair in os.environ.get("NET_DEVICE_NAMES", "192.168.1.17=JARVIS Pi").split(","):
        if "=" in pair:
            key, name = pair.split("=", 1)
            names[key.strip().lower()] = name.strip()
    return names


def is_private_mac(mac: str) -> bool:
    """Phones and newer laptops use a made-up ("private") Wi-Fi address: 2nd hex digit is 2, 6, A or E."""
    return len(mac) >= 2 and mac[1].lower() in "26ae"


def norm_mac(mac: str) -> str:
    """arp on macOS drops leading zeros (a:b:c...); make it aa:bb:cc..."""
    parts = mac.lower().split(":")
    return ":".join(p.zfill(2) for p in parts) if len(parts) == 6 else mac.lower()


_oui: dict = {}


def vendor(mac: str) -> str:
    if not mac or is_private_mac(mac):
        return ""
    if not _oui:
        _load_oui()
    return _oui.get(mac.replace(":", "")[:6].upper(), "")


def _short_vendor(name: str) -> str:
    name = re.sub(r"[,.]?\s+(inc|incorporated|co|corp|corporation|ltd|limited|llc|gmbh|technologies|technology|"
                  r"electronics|international|company|co\.,\s*ltd)\.?$", "", name.strip(), flags=re.I)
    name = re.sub(r"[,.]?\s+(inc|co|corp|ltd|llc)\.?$", "", name, flags=re.I)
    return name.strip(" ,.")[:28]


def _load_oui():
    """Manufacturer list from the IEEE (downloaded once a month, ~4 MB, cached as data/oui.json)."""
    try:
        if OUI_FILE.exists() and time.time() - OUI_FILE.stat().st_mtime < 30 * 86400:
            _oui.update(json.loads(OUI_FILE.read_text()))
            return
    except Exception:
        pass
    try:
        r = httpx.get("https://standards-oui.ieee.org/oui/oui.csv", timeout=30, follow_redirects=True,
                      headers={"User-Agent": "Mozilla/5.0 (JARVIS home network monitor)"})
        r.raise_for_status()
        import csv
        import io
        table = {}
        for row in csv.reader(io.StringIO(r.text)):
            if len(row) >= 3 and len(row[1]) == 6:
                table[row[1].upper()] = _short_vendor(row[2])
        if len(table) > 1000:
            _oui.update(table)
            OUI_FILE.write_text(json.dumps(table))
    except Exception:
        try:
            _oui.update(json.loads(OUI_FILE.read_text()))     # stale copy is better than none
        except Exception:
            pass


def mdns_names(seconds: float = 5) -> dict:
    """Names devices announce on the network (Bonjour/mDNS): iPhones, Macs, TVs, printers, speakers."""
    try:
        from zeroconf import ServiceBrowser, ServiceListener, Zeroconf
    except ImportError:
        return {}
    seen: set = set()

    class L(ServiceListener):
        def add_service(self, zc, type_, name):
            seen.add((type_, name))
        update_service = add_service

        def remove_service(self, zc, type_, name):
            pass

    zc = Zeroconf()
    found: dict = {}
    try:
        browsers = [ServiceBrowser(zc, t, L()) for t in MDNS_TYPES]
        time.sleep(seconds)
        for type_, name in list(seen):
            info = zc.get_service_info(type_, name, timeout=1000)
            if not info:
                continue
            label = name[: -len(type_) - 1] if name.endswith(type_) else name
            props = {k.decode(errors="ignore"): (v or b"").decode(errors="ignore") for k, v in (info.properties or {}).items()}
            label = props.get("fn") or props.get("n") or label          # Chromecast/Google TV friendly name
            if "@" in label:                                             # AirPlay audio: "MACADDR@Kitchen"
                label = label.split("@", 1)[1]
            label = label.replace("\\032", " ").strip()
            for ip in info.parsed_addresses():
                if ":" not in ip and label:
                    # prefer a person-style name over model codes
                    if ip not in found or (type_ == "_companion-link._tcp.local."):
                        found[ip] = label[:40]
        del browsers
    except Exception:
        pass
    finally:
        zc.close()
    return found


def _arp_table(prefix: str) -> dict:
    try:
        arp = subprocess.run(["arp", "-an"], capture_output=True, text=True, timeout=5).stdout
    except Exception:
        return {}
    found = {}
    for ip, mac in re.findall(r"\(([\d.]+)\) at ([0-9a-fA-F:]+)", arp):
        mac = norm_mac(mac)
        if ip.startswith(prefix + ".") and not ip.endswith(".255") and mac != "ff:ff:ff:ff:ff:ff":
            found[ip] = mac
    return found


def scan_devices(gateway: str | None) -> list[dict]:
    """Ping sweep + ARP + mDNS + reverse DNS. Returns what is on the network right now."""
    if not gateway:
        return []
    prefix = gateway.rsplit(".", 1)[0]
    wait = ["-W", "1000"] if IS_MAC else ["-W", "1"]

    def poke(i):
        subprocess.run(["ping", "-c", "1", *wait, f"{prefix}.{i}"], capture_output=True, timeout=3)

    with cf.ThreadPoolExecutor(64) as ex:
        mdns_future = ex.submit(mdns_names)
        list(ex.map(lambda i: _safe(poke, i), range(1, 255)))
        mdns = _safe(mdns_future.result) or {}
    found = _arp_table(prefix)
    me = _my_ip()
    if me and me.startswith(prefix + ".") and me not in found:
        found[me] = ""

    def rdns(ip):
        try:
            socket.setdefaulttimeout(1)
            host = socket.gethostbyaddr(ip)[0]
            return "" if host == ip else host.split(".")[0]
        except Exception:
            return ""
        finally:
            socket.setdefaulttimeout(None)

    with cf.ThreadPoolExecutor(16) as ex:
        ask = [ip for ip in found if ip not in mdns]
        dns = dict(zip(ask, ex.map(rdns, ask)))
    out = []
    for ip, mac in found.items():
        out.append({"ip": ip, "mac": mac, "announced": mdns.get(ip) or dns.get(ip) or "",
                    "vendor": vendor(mac), "private": is_private_mac(mac), "me": ip == me})
    return out


def label_for(d: dict, gateway: str | None, names: dict) -> str:
    """Best name: yours (NET_DEVICE_NAMES) > known roles > announced > manufacturer."""
    for key in (d.get("mac", ""), d.get("ip", "")):
        if key and key.lower() in names:
            return names[key.lower()]
    if d.get("ip") == gateway:
        return "Router"
    if d.get("me"):
        return "Mac mini (JARVIS)"
    if d.get("announced"):
        return d["announced"]
    if d.get("vendor"):
        return f"{d['vendor']} device"
    if d.get("private"):
        return "Phone or tablet (private address)"
    return "Unknown"


def update_known(current: list[dict], now: float, gateway: str | None = None):
    """Merge a scan into the device history; flag never-seen-before devices as new."""
    names = _names()
    with lock:
        known = state.setdefault("known", {})
        first_scan = not state.get("baseline_done")
        for d in current:
            key = d["mac"] or d["ip"]
            old = known.get(key)
            entry = old or {"first_seen": now, "new": not first_scan, "acked": first_scan}
            entry.update(ip=d["ip"], mac=d["mac"], vendor=d.get("vendor") or entry.get("vendor", ""),
                         private=d.get("private", False), last_seen=now,
                         announced=d.get("announced") or entry.get("announced", ""), me=d.get("me", False))
            entry["name"] = label_for(entry, gateway, names)
            known[key] = entry
        for key in [k for k, v in known.items() if now - v["last_seen"] > KNOWN_DAYS * 86400]:
            del known[key]
        state["baseline_done"] = True
        state["devices_ts"] = now


def ack_new_devices():
    with lock:
        for v in state.get("known", {}).values():
            v["acked"] = True
    save()


def device_list(now: float | None = None) -> list[dict]:
    now = now or time.time()
    with lock:
        known = [dict(v) for v in state.get("known", {}).values()]
        scan_ts = state.get("devices_ts", 0)
    out = []
    for v in known:
        if now - v["last_seen"] > LIST_DAYS * 86400:
            continue
        v["online"] = v["last_seen"] >= scan_ts - 1
        v["is_new"] = bool(v.get("new")) and not v.get("acked") and now - v["first_seen"] < NEW_ALERT_HOURS * 3600
        out.append(v)
    out.sort(key=lambda d: (not d["is_new"], not d["online"], tuple(int(x) for x in d["ip"].split("."))))
    return out


def new_devices(hours: float = NEW_ALERT_HOURS) -> list[dict]:
    now = time.time()
    return [{"name": d["name"], "ip": d["ip"], "vendor": d.get("vendor", ""),
             "at": time.strftime("%-I:%M %p", time.localtime(d["first_seen"]))}
            for d in device_list(now) if d["is_new"] and now - d["first_seen"] < hours * 3600]


def _my_ip() -> str | None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("1.1.1.1", 80))
            return s.getsockname()[0]
    except Exception:
        return None


def _safe(fn, *a):
    try:
        return fn(*a)
    except Exception:
        return None


# ---------- loop ----------
def sample(now: float | None = None, router: dict | None = None, internet: dict | None = None):
    """One 15-second measurement. Arguments are for tests."""
    now = now or time.time()
    gw = live["gateway"] or default_gateway()
    router = router if router is not None else ping(gw)
    internet = internet if internet is not None else ping(INTERNET_HOST)
    down = internet["loss"] >= 100
    with lock:
        live.update(gateway=gw, router_ms=router["avg"], router_loss=router["loss"], internet_ms=internet["avg"],
                    internet_loss=internet["loss"], online=not down, updated=now)
        minute = int(now // 60) * 60
        if _bucket["minute"] and minute != _bucket["minute"]:
            _flush_bucket()
        _bucket["minute"] = minute
        if router["avg"] is not None:
            _bucket["r"].append(router["avg"])
        if internet["avg"] is not None:
            _bucket["i"].append(internet["avg"])
        _bucket["loss"].append(internet["loss"])
        # outages: two failed samples in a row (30 s)
        if down:
            _fails["n"] += 1
            _fails["router_down"] = _fails["router_down"] or router["loss"] >= 100
            if _fails["n"] == 2:
                live["outage_since"] = now - PING_EVERY
        else:
            if live["outage_since"]:
                state["outages"].append({"start": live["outage_since"], "end": now,
                                         "secs": round(now - live["outage_since"]),
                                         "cause": "router" if _fails["router_down"] else "internet"})
                del state["outages"][:-100]
                live["outage_since"] = None
            _fails.update(n=0, router_down=False)


def _flush_bucket():
    b = _bucket
    entry = {"t": b["minute"],
             "r": round(statistics.mean(b["r"]), 1) if b["r"] else None,
             "i": round(statistics.mean(b["i"]), 1) if b["i"] else None,
             "loss": round(statistics.mean(b["loss"]), 1) if b["loss"] else None}
    state["minutes"].append(entry)
    del state["minutes"][:-1440]
    b.update(r=[], i=[], loss=[])


def run_forever():
    load()
    last_speed = state["speeds"][-1]["t"] if state["speeds"] else 0
    last_wifi = 0.0
    last_save = time.time()
    while True:
        t = time.time()
        _safe(sample)
        if IS_MAC and t - last_wifi > 60:
            w = _safe(mac_wifi)
            with lock:
                live["wifi"] = w
            last_wifi = t
        if t - state.get("devices_ts", 0) > DEVICES_EVERY:
            devs = _safe(scan_devices, live["gateway"])
            if devs:
                _safe(update_known, devs, time.time(), live["gateway"])
            else:
                with lock:
                    state["devices_ts"] = t
        if t - last_speed > SPEED_EVERY and live["online"]:
            threading.Thread(target=speed_test, daemon=True).start()
            last_speed = t
        if t - last_save > 60:
            save()
            last_save = t
        time.sleep(max(1.0, PING_EVERY - (time.time() - t)))


def start():
    threading.Thread(target=run_forever, daemon=True).start()


# ---------- reports ----------
def summary(hours: float = 24) -> dict:
    now = time.time()
    with lock:
        mins = [m for m in state["minutes"] if m["t"] >= now - hours * 3600]
        speeds = list(state["speeds"])
        outages = [o for o in state["outages"] if o["end"] >= now - hours * 3600]
        lv = dict(live)
    last_hour = [m for m in mins if m["t"] >= now - 3600]
    vals = [m["i"] for m in last_hour if m["i"] is not None]
    losses = [m["loss"] for m in last_hour if m["loss"] is not None]
    status = ("starting" if lv["online"] is None else "down" if not lv["online"]
              else "router" if (lv["router_loss"] or 0) >= 100 else
              "unstable" if (losses and statistics.mean(losses) >= 5) or (vals and statistics.mean(vals) > 150) else "good")
    return {
        "ok": True, "status": status, "now": lv, "speed": speeds[-1] if speeds else None,
        "speeds": speeds[-48:],
        "hour": {"avg_ms": round(statistics.mean(vals), 1) if vals else None,
                 "max_ms": max(vals) if vals else None,
                 "loss": round(statistics.mean(losses), 2) if losses else None},
        "minutes": mins, "outages": outages[-20:], "devices": device_list(now), "devices_ts": state.get("devices_ts", 0),
    }


def brief(hours: float = 12) -> dict:
    """Short version for the morning briefing and voice."""
    s = summary(hours)
    return {"status": s["status"],
            "outages": [{"minutes": round(o["secs"] / 60, 1), "cause": o["cause"],
                         "at": time.strftime("%-I:%M %p", time.localtime(o["start"]))} for o in s["outages"]],
            "latest_speed": {k: s["speed"][k] for k in ("down", "up", "ping")} if s["speed"] else None,
            "ping_ms_last_hour": s["hour"]["avg_ms"], "loss_pct_last_hour": s["hour"]["loss"],
            "wifi": {k: (s["now"].get("wifi") or {}).get(k) for k in ("signal", "quality", "band")},
            "devices_online": sum(1 for d in s["devices"] if d["online"]),
            "new_devices": new_devices(hours)}
