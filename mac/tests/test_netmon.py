import importlib
import sys
from pathlib import Path

import pytest


@pytest.fixture()
def nm(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_DATA", str(tmp_path))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    sys.modules.pop("netmon", None)
    import netmon
    monkeypatch.setattr(netmon, "default_gateway", lambda: "192.168.1.1")
    yield netmon
    sys.path.pop(0)


MAC_OUT = """PING 1.1.1.1 (1.1.1.1): 56 data bytes
--- 1.1.1.1 ping statistics ---
3 packets transmitted, 3 packets received, 0.0% packet loss
round-trip min/avg/max/stddev = 11.2/14.5/18.9/3.1 ms"""
LINUX_LOSS = """--- 1.1.1.1 ping statistics ---
3 packets transmitted, 0 received, 100% packet loss, time 2046ms"""


def test_parse_ping(nm):
    assert nm.parse_ping(MAC_OUT) == {"loss": 0.0, "avg": 14.5, "jitter": 3.1}
    assert nm.parse_ping(LINUX_LOSS) == {"loss": 100.0, "avg": None, "jitter": None}


def test_outage_detected_and_logged_with_cause(nm):
    ok = {"loss": 0.0, "avg": 12.0, "jitter": 1.0}
    dead = {"loss": 100.0, "avg": None, "jitter": None}
    t = 1_800_000_000
    nm.sample(t, ok, ok)
    nm.sample(t + 15, ok, dead)                      # one miss: not an outage yet
    assert nm.live["outage_since"] is None
    nm.sample(t + 30, ok, dead)
    assert nm.live["outage_since"] == t + 15
    assert nm.summary()["status"] == "down"
    nm.sample(t + 120, ok, ok)
    o = nm.state["outages"][-1]
    assert o["cause"] == "internet" and o["secs"] == 105
    nm.sample(t + 135, dead, dead); nm.sample(t + 150, dead, dead); nm.sample(t + 165, ok, ok)
    assert nm.state["outages"][-1]["cause"] == "router"


def test_minutes_are_averaged(nm):
    t = 1_800_000_000 - 1_800_000_000 % 60
    for k, ms in enumerate([10.0, 20.0, 30.0, 40.0]):
        nm.sample(t + k * 15, {"loss": 0.0, "avg": 1.0, "jitter": 0}, {"loss": 25.0 * (k % 2), "avg": ms, "jitter": 0})
    nm.sample(t + 60, {"loss": 0.0, "avg": 1.0, "jitter": 0}, {"loss": 0.0, "avg": 5.0, "jitter": 0})
    m = nm.state["minutes"][-1]
    assert m["t"] == t and m["i"] == 25.0 and m["r"] == 1.0 and m["loss"] == 12.5


def test_brief_shape(nm, monkeypatch):
    monkeypatch.setattr(nm.time, "time", lambda: 1_800_000_200)
    nm.state["speeds"].append({"t": 1_800_000_000, "down": 480.2, "up": 22.1, "ping": 14.0, "jitter": 2.0})
    nm.sample(1_800_000_190, {"loss": 0.0, "avg": 2.0, "jitter": 0}, {"loss": 0.0, "avg": 14.0, "jitter": 0})
    b = nm.brief()
    assert b["status"] == "good" and b["latest_speed"] == {"down": 480.2, "up": 22.1, "ping": 14.0}


def test_wifi_quality(nm):
    assert [nm.quality(x) for x in (-50, -60, -70, -80, None)] == ["excellent", "good", "fair", "poor", "unknown"]


def test_device_history_new_devices_and_names(nm, monkeypatch):
    monkeypatch.setenv("NET_DEVICE_NAMES", "192.168.1.86=Main PC,0a:11:22:33:44:55=Kevin's iPhone")
    monkeypatch.setattr(nm, "vendor", lambda mac: "Apple" if mac.startswith("f0") else "")
    t = 1_800_000_000
    scan1 = [{"ip": "192.168.1.1", "mac": "aa:aa:aa:aa:aa:01", "announced": "", "vendor": "Arris", "private": False},
             {"ip": "192.168.1.86", "mac": "aa:aa:aa:aa:aa:86", "announced": "DESKTOP-X", "vendor": "", "private": False},
             {"ip": "192.168.1.141", "mac": "0a:11:22:33:44:55", "announced": "", "vendor": "", "private": True}]
    nm.update_known(scan1, t, "192.168.1.1")             # first scan = baseline, nothing is "new"
    monkeypatch.setattr(nm.time, "time", lambda: t + 700)
    scan2 = [scan1[0], {"ip": "192.168.1.77", "mac": "f0:00:00:00:00:77", "announced": "Living Room TV",
                        "vendor": "Apple", "private": False}]
    nm.update_known(scan2, t + 600, "192.168.1.1")
    devs = {d["ip"]: d for d in nm.device_list(t + 700)}
    assert devs["192.168.1.1"]["name"] == "Router" and devs["192.168.1.86"]["name"] == "Main PC"
    assert devs["192.168.1.141"]["name"] == "Kevin's iPhone" and devs["192.168.1.141"]["online"] is False
    assert devs["192.168.1.77"]["is_new"] and not devs["192.168.1.86"]["is_new"]
    assert [d["name"] for d in nm.new_devices()] == ["Living Room TV"]
    assert nm.device_list(t + 700)[0]["ip"] == "192.168.1.77"      # new devices listed first
    nm.ack_new_devices()
    assert nm.new_devices() == []


def test_labels_and_private_addresses(nm):
    assert nm.is_private_mac("da:11:22:33:44:55") and not nm.is_private_mac("f0:18:98:00:00:01")
    assert nm.norm_mac("a:b:c:d:e:f") == "0a:0b:0c:0d:0e:0f"
    names = {}
    assert nm.label_for({"ip": "192.168.1.9", "mac": "da:00:00:00:00:01", "private": True}, "192.168.1.1", names) \
        == "Phone or tablet (private address)"
    assert nm.label_for({"ip": "192.168.1.9", "mac": "f0:00:00:00:00:01", "vendor": "Samsung"}, "192.168.1.1", names) \
        == "Samsung device"
    assert nm._short_vendor("Apple, Inc.") == "Apple" and nm._short_vendor("Raspberry Pi Trading Ltd") == "Raspberry Pi Trading"
