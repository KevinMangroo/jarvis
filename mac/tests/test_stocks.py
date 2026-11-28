import sys
from datetime import datetime
from pathlib import Path

import pytest


@pytest.fixture()
def st(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_DATA", str(tmp_path))
    monkeypatch.setenv("FINNHUB_API_KEY", "k")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    sys.modules.pop("stocks", None)
    import stocks
    quotes = {"AAPL": {"c": 200.0, "d": 2.0, "dp": 1.0101, "h": 201, "l": 197, "o": 198, "pc": 198.0, "t": 1},
              "NVDA": {"c": 100.0, "d": -5.0, "dp": -4.7619, "h": 106, "l": 99, "o": 105, "pc": 105.0, "t": 1}}

    def fake_get(path, **p):
        if path == "/quote":
            return quotes.get(p["symbol"], {"c": 0, "d": None, "dp": None, "h": 0, "l": 0, "o": 0, "pc": 0, "t": 0})
        if path == "/stock/profile2":
            return {"name": {"AAPL": "Apple Inc", "NVDA": "NVIDIA Corp"}.get(p["symbol"], "")}
        if path == "/company-news":
            return [{"id": 1, "headline": f"{p['symbol']} news", "datetime": 100, "source": "X"},
                    {"id": 9, "headline": "Same story", "datetime": 50, "source": "Y"}]
        if path == "/news":
            return [{"id": 2, "headline": "Market up", "datetime": 200, "source": "Z"},
                    {"id": 3, "headline": "same story", "datetime": 40, "source": "W"}]
        raise AssertionError(path)
    monkeypatch.setattr(stocks, "_get", fake_get)
    yield stocks
    sys.path.pop(0)


def test_add_validates_and_portfolio_math(st):
    assert st.add("zzzz")["ok"] is False
    assert st.add("aapl", 10, 150)["name"] == "Apple Inc"
    assert st.add("NVDA", 5)["ok"]
    p = st.portfolio()
    assert [h["symbol"] for h in p["holdings"]] == ["AAPL", "NVDA"]
    t = p["total"]
    assert t["value"] == 2500.0 and t["day_change"] == -5.0          # 10*2 + 5*(-5)
    assert t["gain"] == 500.0 and t["gain_pct"] == 33.33             # only AAPL has a cost
    assert p["holdings"][0]["gain_pct"] == 33.33
    st.remove("NVDA")
    assert st.symbols() == ["AAPL"]


def test_watchlist_without_shares_has_no_totals(st):
    st.add("AAPL")
    assert st.portfolio()["total"] is None


def test_news_merged_deduped_newest_first(st):
    st.add("AAPL")
    heads = [n["headline"] for n in st.news()]
    assert heads == ["Market up", "AAPL news", "Same story"]
    assert st.news()[1]["related"] == "AAPL"


def test_market_phase(st):
    et = st.ET
    assert st.market_phase(datetime(2026, 11, 16, 10, 0, tzinfo=et)) == "open"     # Monday
    assert st.market_phase(datetime(2026, 11, 16, 8, 0, tzinfo=et)) == "pre"
    assert st.market_phase(datetime(2026, 11, 16, 17, 0, tzinfo=et)) == "after"
    assert st.market_phase(datetime(2026, 11, 15, 12, 0, tzinfo=et)) == "closed"   # Sunday


def test_missing_key(st, monkeypatch):
    monkeypatch.delenv("FINNHUB_API_KEY")
    assert "FINNHUB_API_KEY" in st.add("AAPL")["error"]
