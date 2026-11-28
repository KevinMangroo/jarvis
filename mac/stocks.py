"""Stocks: watchlist/holdings, live quotes, today's price line, and a news feed (Finnhub, free key).

FINNHUB_API_KEY in mac/.env (free at finnhub.io). Free tier: ~60 calls/min, real-time US quotes,
company + market news. Historical candles are paid, so the chart is today's line recorded here.
"""
import json
import os
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

BASE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("JARVIS_DATA", BASE / "data"))
FILE = DATA / "stocks.json"
API = "https://finnhub.io/api/v1"
ET = ZoneInfo("America/New_York")
MAX_SYMBOLS = 25

lock = threading.Lock()
state = {"holdings": [], "names": {}}          # holdings: [{symbol, shares, cost}]
quotes: dict = {}                              # symbol -> quote dict
lines: dict = {}                               # symbol -> {"day": "YYYY-MM-DD", "points": [[t, price], ...]}
news_cache = {"items": [], "ts": 0.0}
_company_news: dict = {}                       # symbol -> (ts, items)
status = {"error": None, "updated": 0.0}


def api_key() -> str:
    return os.environ.get("FINNHUB_API_KEY", "").strip()


def _get(path: str, **params):
    r = httpx.get(f"{API}{path}", params={**params, "token": api_key()}, timeout=10)
    if r.status_code == 429:
        raise RuntimeError("Finnhub rate limit hit; slowing down")
    if r.status_code in (401, 403):
        raise RuntimeError("Finnhub key rejected (check FINNHUB_API_KEY)")
    r.raise_for_status()
    return r.json()


# ---------- storage ----------
def load():
    try:
        d = json.loads(FILE.read_text())
        with lock:
            state["holdings"] = d.get("holdings", [])
            state["names"] = d.get("names", {})
            for sym, ln in d.get("lines", {}).items():
                lines[sym] = ln
    except Exception:
        pass


def save():
    with lock:
        text = json.dumps({**state, "lines": lines})
    try:
        FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = FILE.with_suffix(".tmp")
        tmp.write_text(text)
        tmp.replace(FILE)
    except Exception:
        pass


# ---------- market hours ----------
def market_phase(now: datetime | None = None) -> str:
    """open, pre, after, closed (weekends; US holidays not tracked)."""
    now = (now or datetime.now(ET)).astimezone(ET)
    if now.weekday() >= 5:
        return "closed"
    hm = now.hour * 60 + now.minute
    if 9 * 60 + 30 <= hm < 16 * 60:
        return "open"
    if 4 * 60 <= hm < 9 * 60 + 30:
        return "pre"
    if 16 * 60 <= hm < 20 * 60:
        return "after"
    return "closed"


# ---------- watchlist ----------
def symbols() -> list[str]:
    with lock:
        return [h["symbol"] for h in state["holdings"]]


def add(symbol: str, shares=None, cost=None) -> dict:
    symbol = (symbol or "").strip().upper().replace(" ", "")
    if not symbol or len(symbol) > 12:
        return {"ok": False, "error": "Enter a ticker like AAPL"}
    if not api_key():
        return {"ok": False, "error": "Stocks aren't set up: add FINNHUB_API_KEY to mac/.env"}
    try:
        q = _get("/quote", symbol=symbol)
    except Exception as e:
        return {"ok": False, "error": str(e)}
    if not q or not q.get("c"):
        return {"ok": False, "error": f"{symbol} not found (US stocks and ETFs only)"}
    name = ""
    try:
        name = (_get("/stock/profile2", symbol=symbol) or {}).get("name", "")
    except Exception:
        pass
    with lock:
        if symbol not in [h["symbol"] for h in state["holdings"]] and len(state["holdings"]) >= MAX_SYMBOLS:
            return {"ok": False, "error": f"Watchlist is limited to {MAX_SYMBOLS} symbols"}
        state["holdings"] = [h for h in state["holdings"] if h["symbol"] != symbol]
        state["holdings"].append({"symbol": symbol, "shares": _num(shares), "cost": _num(cost)})
        if name:
            state["names"][symbol] = name
        quotes[symbol] = _quote(q)
    _record(symbol, quotes[symbol]["price"])
    save()
    _company_news.pop(symbol, None)
    news_cache["ts"] = 0
    return {"ok": True, "symbol": symbol, "name": name}


def remove(symbol: str) -> dict:
    symbol = (symbol or "").upper()
    with lock:
        state["holdings"] = [h for h in state["holdings"] if h["symbol"] != symbol]
        quotes.pop(symbol, None)
        lines.pop(symbol, None)
    save()
    news_cache["ts"] = 0
    return {"ok": True}


def _num(v):
    try:
        f = float(v)
        return f if f > 0 else None
    except (TypeError, ValueError):
        return None


# ---------- quotes ----------
def _quote(q: dict) -> dict:
    return {"price": q.get("c"), "change": q.get("d"), "pct": q.get("dp"), "high": q.get("h"),
            "low": q.get("l"), "open": q.get("o"), "prev": q.get("pc"), "t": q.get("t")}


def _record(symbol: str, price):
    """Today's price line, one point per minute at most, kept for the current trading day."""
    if not price:
        return
    now = time.time()
    day = datetime.now(ET).strftime("%Y-%m-%d")
    with lock:
        ln = lines.get(symbol)
        if not ln or ln.get("day") != day:
            ln = lines[symbol] = {"day": day, "points": []}
        pts = ln["points"]
        if pts and now - pts[-1][0] < 55:
            pts[-1] = [now, price]
        else:
            pts.append([now, price])
        del pts[:-1000]


def refresh_quotes():
    if not api_key():
        status["error"] = "Add FINNHUB_API_KEY to mac/.env"
        return
    for sym in symbols():
        try:
            q = _get("/quote", symbol=sym)
            with lock:
                quotes[sym] = _quote(q)
            if market_phase() in ("open", "pre", "after"):
                _record(sym, q.get("c"))
            status["error"] = None
        except Exception as e:
            status["error"] = str(e)
            if "rate limit" in str(e):
                time.sleep(20)
        time.sleep(0.3)
    status["updated"] = time.time()


# ---------- news ----------
def _item(n: dict, related: str = "") -> dict:
    return {"id": n.get("id"), "headline": n.get("headline", ""), "summary": (n.get("summary") or "")[:600],
            "source": n.get("source", ""), "url": n.get("url", ""), "image": n.get("image", ""),
            "t": n.get("datetime", 0), "related": related or n.get("related", "")}


def news(symbol: str = "", limit: int = 40) -> list[dict]:
    """Company news for the watchlist plus general market news, newest first. Cached ~10 minutes."""
    if not api_key():
        return []
    now = time.time()
    today = datetime.now(ET).date()
    frm = (today - timedelta(days=3)).isoformat()
    syms = [symbol.upper()] if symbol else symbols()
    out = []
    for sym in syms:
        ts, items = _company_news.get(sym, (0, []))
        if now - ts > 900:
            try:
                items = [_item(n, sym) for n in _get("/company-news", symbol=sym, **{"from": frm}, to=today.isoformat())[:15]]
                _company_news[sym] = (now, items)
            except Exception:
                pass
        out += items
    if not symbol:
        if now - news_cache["ts"] > 600:
            try:
                news_cache["items"] = [_item(n) for n in _get("/news", category="general")[:30]]
                news_cache["ts"] = now
            except Exception:
                pass
        out += news_cache["items"]
    seen, uniq = set(), []
    for n in sorted(out, key=lambda n: n["t"], reverse=True):
        key = n["headline"].strip().lower()
        if key and key not in seen:
            seen.add(key)
            uniq.append(n)
    return uniq[:limit]


# ---------- reports ----------
def portfolio() -> dict:
    with lock:
        hs = [dict(h) for h in state["holdings"]]
        names = dict(state["names"])
        qs = dict(quotes)
        lns = {k: list(v["points"]) for k, v in lines.items()
               if v.get("day") == datetime.now(ET).strftime("%Y-%m-%d")}
    rows, value, day_change, cost_total, value_with_cost = [], 0.0, 0.0, 0.0, 0.0
    for h in hs:
        q = qs.get(h["symbol"], {})
        price = q.get("price")
        row = {**h, "name": names.get(h["symbol"], ""), **q,
               "line": [p for _, p in lns.get(h["symbol"], [])][-390:]}
        if price and h.get("shares"):
            row["value"] = round(price * h["shares"], 2)
            value += row["value"]
            if q.get("change") is not None:
                day_change += q["change"] * h["shares"]
            if h.get("cost"):
                row["gain"] = round((price - h["cost"]) * h["shares"], 2)
                row["gain_pct"] = round((price / h["cost"] - 1) * 100, 2)
                cost_total += h["cost"] * h["shares"]
                value_with_cost += row["value"]
        rows.append(row)
    has_shares = any(h.get("shares") for h in hs)
    return {"ok": True, "market": market_phase(), "error": status["error"], "updated": status["updated"],
            "holdings": rows,
            "total": {"value": round(value, 2), "day_change": round(day_change, 2),
                      "day_pct": round(day_change / (value - day_change) * 100, 2) if value - day_change else None,
                      "gain": round(value_with_cost - cost_total, 2) if cost_total else None,
                      "gain_pct": round((value_with_cost / cost_total - 1) * 100, 2) if cost_total else None}
            if has_shares else None}


def brief() -> dict:
    p = portfolio()
    movers = sorted([h for h in p["holdings"] if h.get("pct") is not None], key=lambda h: abs(h["pct"]), reverse=True)
    return {"market": p["market"], "total": p["total"],
            "movers": [{"symbol": h["symbol"], "price": h["price"], "pct": h["pct"]} for h in movers[:3]],
            "headlines": [{"headline": n["headline"], "source": n["source"], "about": n["related"]}
                          for n in news(limit=5)]}


# ---------- background ----------
def run_forever():
    load()
    last_save = 0.0
    while True:
        phase = market_phase()
        try:
            refresh_quotes()
        except Exception as e:
            status["error"] = str(e)
        if time.time() - last_save > 300:
            save()
            last_save = time.time()
        # every minute while trading (pre/after included), every 15 minutes otherwise
        time.sleep(60 if phase in ("open", "pre", "after") else 900)


def start():
    threading.Thread(target=run_forever, daemon=True).start()
