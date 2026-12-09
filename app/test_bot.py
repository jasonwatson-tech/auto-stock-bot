"""Offline tests: made-up prices and a fake broker, no internet needed.
Run:  python -m pytest -q test_bot.py   (or: python test_bot.py)"""
from __future__ import annotations

from datetime import datetime, timedelta
from tzutil import get_zone

import random

import config as C
import strategy as S
import bot
from broker import Order, parse_time

NY = get_zone("America/New_York")
CT = get_zone("America/Chicago")


def make_bars(n=300, start=100.0, drift=0.002, dip=0.0, seed=1):
    """Uptrend with daily noise; optional dip over the last 4 days. Weekdays ending Dec 2, 2026."""
    rng = random.Random(seed)
    closes, c = [], start
    for _ in range(n):
        c *= 1 + drift + rng.gauss(0, 0.01)
        closes.append(c)
    if dip:
        base = closes[-5]
        for k, f in enumerate((0.25, 0.5, 0.75, 1.0)):
            closes[-4 + k] = base * (1 - dip * f)
    days, d = [], datetime(2026, 12, 2, tzinfo=NY)
    while len(days) < n:
        if d.weekday() < 5:
            days.append(d)
        d -= timedelta(days=1)
    days.reverse()
    bars = []
    for i, (t, cl) in enumerate(zip(days, closes)):
        op = closes[i - 1] if i else cl
        bars.append({"t": t, "open": op, "high": max(op, cl) * 1.008, "low": min(op, cl) * 0.992, "close": cl, "volume": 1e6})
    return bars


# ---------------------------------------------------------------- strategy
def test_atr_rule_numbers():
    stop, target = S.stop_and_target(100.0, 2.0)
    assert stop == 97.0                       # 100 - 1.5 x 2
    assert target == 106.0                    # 100 + 2 x 3
    stop, target = S.stop_and_target(100.0, 2.3333)
    assert stop <= 100 - 1.5 * 2.3333         # rounded down, never tighter
    assert target >= 100 + 2 * (100 - stop)   # at least 2x the stop distance


def test_sizing_rounds_down_and_caps():
    sz = S.size_position(100_000, 100.0, 95.3)  # $1,000 risk / $4.70 = 212.8 -> 212... capped at 200 by the 20% limit
    assert sz.shares == 200
    sz = S.size_position(100_000, 50.0, 46.7)   # $1,000 / $3.30 = 303.03 -> 303 (value $15,150, under the cap)
    assert sz.shares == 303 and sz.dollars_at_risk <= 1000 and sz.risk_pct <= C.ABSOLUTE_MAX_RISK_PCT
    sz = S.size_position(100_000, 100.0, 99.9)  # tiny stop -> capped by 20% position size
    assert sz.position_value <= 20_000 and sz.shares == 200
    assert S.size_position(100_000, 100.0, 101.0).shares == 0  # stop above entry -> no trade


def test_setup_found_on_dip_in_uptrend():
    bars = make_bars(dip=0.04, seed=1)
    ind = S.add_indicators(bars)
    price = bars[-1]["close"] * 1.002
    st, why = S.evaluate("TEST", bars, price)
    assert st is not None, why
    atr = ind[-1]["atr"]
    assert 1.0 * atr <= st.entry - st.stop <= 2.0 * atr + 0.01
    assert st.target - st.entry >= 2 * (st.entry - st.stop) - 1e-9


def test_no_setup_without_dip_or_when_chasing():
    bars = make_bars(dip=0.0)
    p = bars[-1]["close"]
    st, why = S.evaluate("TEST", bars, p)
    assert st is None and ("dip" in why or "uptrend" in why)
    st, why = S.evaluate("TEST", make_bars(dip=0.04), make_bars(dip=0.04)[-1]["close"] * 1.05)
    assert st is None and "today" in why


def test_downtrend_rejected():
    bars = make_bars(drift=-0.004, dip=0.04)
    st, why = S.evaluate("TEST", bars, bars[-1]["close"])
    assert st is None


# ---------------------------------------------------------------- bot run
class FakeBroker:
    def __init__(self, now, bars, prices, positions=(), orders=(), equity=100_000.0, last_equity=100_000.0):
        self.now, self.bars, self.prices = now, bars, prices
        self._positions, self._orders = list(positions), list(orders)
        self.equity, self.last_equity = equity, last_equity
        self.submitted, self.cancelled = [], []

    def clock(self):
        return {"is_open": True, "now": self.now, "next_open": self.now + timedelta(days=1), "next_close": self.now}

    def account(self):
        return {"equity": self.equity, "last_equity": self.last_equity, "buying_power": self.equity * 2, "blocked": False, "number": "PAPER"}

    def positions(self):
        return self._positions

    def orders(self, status, after=None):
        if status == "open":
            return [o for o in self._orders if o.status in ("new", "held", "accepted")]
        return [o for o in self._orders if status == "all" or o.status == "filled"]

    def daily_bars(self, symbols, start, end):
        return {s: self.bars[s] for s in symbols if s in self.bars}

    def latest_prices(self, symbols):
        return {s: self.prices[s] for s in symbols if s in self.prices}

    def submit_bracket(self, symbol, qty, limit, stop, target, coid):
        self.submitted.append((symbol, qty, limit, stop, target, coid))
        o = Order("id-" + symbol, coid, symbol, "buy", "limit", "new", qty, 0, limit, None, self.now, None)
        self._orders.append(o)
        return o

    def cancel(self, oid):
        self.cancelled.append(oid)


def _market(tmp_path, monkeypatch, now, **kw):
    monkeypatch.setattr(bot, "STOP_FILE", tmp_path / "STOP")
    monkeypatch.setattr(bot, "TRADE_LOG", tmp_path / "trade_log.csv")
    monkeypatch.setattr(C, "WATCHLIST", ["AAA", "BBB", "CCC", "DDD"])
    bars = {"SPY": make_bars(seed=9)}
    prices = {"SPY": bars["SPY"][-1]["close"]}
    for i, s in enumerate(C.WATCHLIST):
        bars[s] = make_bars(dip=0.04, seed=(1, 6, 14, 16)[i], start=50 + 40 * i)
        prices[s] = bars[s][-1]["close"]
    return FakeBroker(now, bars, prices, **kw)


def test_run_places_capped_bracket_orders(tmp_path, monkeypatch):
    now = datetime(2026, 12, 3, 10, 0, tzinfo=CT)
    b = _market(tmp_path, monkeypatch, now)
    summary = bot.run_once(b)
    assert summary["halt"] is None, summary
    assert 1 <= len(b.submitted) <= C.MAX_NEW_ENTRIES_PER_RUN
    for sym, qty, limit, stop, target, coid in b.submitted:
        assert coid.startswith("atrbot-")
        risk = (limit - stop) * qty
        assert risk <= 100_000 * C.RISK_PER_TRADE_PCT / 100 + 1e-6
        assert qty * limit <= 100_000 * C.MAX_POSITION_PCT / 100
        assert target - limit >= 2 * (limit - stop) - 1e-9
    assert (tmp_path / "trade_log.csv").exists()


def test_dry_run_places_nothing(tmp_path, monkeypatch):
    b = _market(tmp_path, monkeypatch, datetime(2026, 12, 3, 10, 0, tzinfo=CT))
    s = bot.run_once(b, dry_run=True)
    assert s["placed"] and not b.submitted and not (tmp_path / "trade_log.csv").exists()


def test_gates(tmp_path, monkeypatch):
    # after 2 PM: nothing
    b = _market(tmp_path, monkeypatch, datetime(2026, 12, 3, 14, 30, tzinfo=CT))
    assert "entry window" in bot.run_once(b)["halt"] and not b.submitted
    # daily loss limit
    b = _market(tmp_path, monkeypatch, datetime(2026, 12, 3, 10, 0, tzinfo=CT), equity=97_500, last_equity=100_000)
    assert "daily loss" in bot.run_once(b)["halt"] and not b.submitted
    # kill switch
    b = _market(tmp_path, monkeypatch, datetime(2026, 12, 3, 10, 0, tzinfo=CT))
    (tmp_path / "STOP").touch()
    assert "kill switch" in bot.run_once(b)["halt"] and not b.submitted


def test_market_filter_blocks_in_downtrend(tmp_path, monkeypatch):
    b = _market(tmp_path, monkeypatch, datetime(2026, 12, 3, 10, 0, tzinfo=CT))
    b.bars["SPY"] = make_bars(drift=-0.003, seed=9)
    b.prices["SPY"] = b.bars["SPY"][-1]["close"]
    assert "market filter" in bot.run_once(b)["halt"] and not b.submitted


def test_total_risk_cap_respected(tmp_path, monkeypatch):
    now = datetime(2026, 12, 3, 10, 0, tzinfo=CT)
    # existing positions already risk 2.9% of the account
    pos = [{"symbol": "ZZZ", "qty": 290, "avg_entry": 100.0, "price": 100.0, "market_value": 29_000, "unrealized_pl": 0}]
    stop = Order("s1", "atrbot-ZZZ-x", "ZZZ", "sell", "stop", "new", 290, 0, None, 90.0, now, None)
    b = _market(tmp_path, monkeypatch, now, positions=pos, orders=[stop])
    s = bot.run_once(b)
    assert not b.submitted, s  # only 0.1% left -> below the 0.25% minimum


def test_stale_entry_cancelled_only_if_bots(tmp_path, monkeypatch):
    now = datetime(2026, 12, 3, 11, 0, tzinfo=CT)
    old = now - timedelta(minutes=90)
    mine = Order("m1", "atrbot-AAA-1", "AAA", "buy", "limit", "new", 10, 0, 50.0, None, old, None)
    users = Order("u1", "manual-123", "BBB", "buy", "limit", "new", 10, 0, 50.0, None, old, None)
    b = _market(tmp_path, monkeypatch, now, orders=[mine, users])
    bot.run_once(b)
    assert b.cancelled == ["m1"]


def test_alpaca_time_parsing():
    t = parse_time("2026-12-03T15:00:00.123456789Z")
    assert t.year == 2026 and t.utcoffset() == timedelta(0) and t.microsecond == 123456
    assert parse_time("2026-12-03T09:30:00-05:00").hour == 9


if __name__ == "__main__":
    import pytest, sys
    sys.exit(pytest.main(["-q", __file__]))
