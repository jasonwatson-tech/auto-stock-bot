"""
The trading logic: indicators, the entry setup, and position sizing.

Pure calculation with plain Python (no add-on packages), so the live bot and
the backtest use exactly the same rules.

A "bar" is one day of prices: {"t": datetime, "open", "high", "low", "close", "volume"}.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import config as C

# ---------------------------------------------------------------------------
# Trading styles. The live bot uses `active`; the backtest can test any of them.
# ---------------------------------------------------------------------------
FUNDS = ["SPY", "QQQ", "IWM", "XLK", "XLF", "XLV", "XLE", "XLI", "XLP", "XLY", "XLU"]

PROFILES = {
    "dip": {
        "name": "Careful dip buyer",
        "short": "Buys strong stocks after a small dip.",
        "kind": "dip", "universe": "all", "stop_atr": 1.5, "reward": 2.0,
        "steps": [
            "Looks at about 50 big companies and funds, and keeps only the ones that have been rising for months.",
            "Waits for a short, small dip, then buys. It never buys after a big jump.",
            "Safety stop 1.5 normal days' moves below the price; profit target twice as far above it.",
        ],
        "nothing": "It buys strong stocks only after a small dip, and none of them had one just now.",
    },
    "trend": {
        "name": "Trend rider",
        "short": "Buys strong stocks as they reach new highs, and aims for bigger wins.",
        "kind": "breakout", "universe": "all", "stop_atr": 2.0, "reward": 3.0,
        "steps": [
            "Looks at about 50 big companies and funds, and keeps only the ones that have been rising for months.",
            "Buys when a stock climbs above its highest price of the last 4 weeks, but not if it has already run too far.",
            "Wider safety stop (2 normal days' moves) and a bigger target (3× as far), so wins tend to be larger but less frequent.",
        ],
        "nothing": "It buys when a strong stock reaches a new 4-week high, and none did just now.",
    },
    "funds": {
        "name": "Steady funds",
        "short": "Only buys broad funds (like the S&P 500) after a dip. Calmer, fewer trades.",
        "kind": "dip", "universe": "funds", "stop_atr": 2.0, "reward": 2.0,
        "steps": [
            "Only looks at 11 broad funds, such as the S&P 500 fund and sector funds, never single companies.",
            "Waits for a fund that has been rising for months to dip a little, then buys.",
            "Safety stop 2 normal days' moves below the price; profit target twice as far above it.",
        ],
        "nothing": "It buys broad funds only after a small dip, and none had one just now.",
    },
}
active = "dip"


def profile(key: str | None = None) -> dict:
    return PROFILES.get(key or active, PROFILES["dip"])


def universe(key: str | None = None) -> list[str]:
    return list(FUNDS) if profile(key)["universe"] == "funds" else list(C.WATCHLIST)


# ---------------------------------------------------------------------------
# Indicators
# ---------------------------------------------------------------------------
def add_indicators(bars: list[dict]) -> list[dict]:
    """Returns a copy of each bar with atr, sma_long, sma_mid, high_n and ret_63
    added (None until there is enough history). Oldest bar first."""
    out = []
    closes = [b["close"] for b in bars]
    prefix = [0.0]
    for c in closes:
        prefix.append(prefix[-1] + c)
    atr = None
    for i, b in enumerate(bars):
        if i == 0:
            tr = b["high"] - b["low"]
        else:
            pc = bars[i - 1]["close"]
            tr = max(b["high"] - b["low"], abs(b["high"] - pc), abs(b["low"] - pc))
        # Wilder's smoothing, the standard ATR formula
        atr = tr if atr is None else atr + (tr - atr) / C.ATR_PERIOD
        r = dict(b)
        r["atr"] = atr if i >= C.ATR_PERIOD - 1 else None
        r["sma_long"] = _sma(prefix, i, C.TREND_SMA_LONG)
        r["sma_mid"] = _sma(prefix, i, C.TREND_SMA_MID)
        n = C.DIP_LOOKBACK
        r["high_n"] = max(x["high"] for x in bars[i - n + 1:i + 1]) if i >= n - 1 else None
        r["high_20"] = max(x["high"] for x in bars[i - 19:i + 1]) if i >= 19 else None
        r["ret_63"] = closes[i] / closes[i - 63] - 1 if i >= 63 else None  # ~3-month return, for ranking
        out.append(r)
    return out


def _sma(prefix, i, n):
    return (prefix[i + 1] - prefix[i + 1 - n]) / n if i >= n - 1 else None


def market_ok(index_bars: list[dict], current_price: float) -> tuple[bool, str]:
    """Market weather: the index must be above its 200-day average."""
    if not index_bars:
        return False, "no market data"
    sma = add_indicators(index_bars)[-1]["sma_long"]
    if sma is None:
        return False, "not enough history for the market filter"
    if current_price < sma:
        return False, f"{C.MARKET_FILTER_SYMBOL} {current_price:.2f} is below its 200-day average {sma:.2f}"
    return True, f"{C.MARKET_FILTER_SYMBOL} {current_price:.2f} is above its 200-day average {sma:.2f}"


# ---------------------------------------------------------------------------
# Entry setup
# ---------------------------------------------------------------------------
@dataclass
class Setup:
    symbol: str
    entry: float
    stop: float
    target: float
    atr: float
    rank_score: float
    reason: str


def evaluate(symbol: str, bars: list[dict], current_price: float, key: str | None = None) -> tuple[Setup | None, str]:
    """
    bars: completed daily bars only (yesterday is the last one).
    current_price: the latest trade price today.
    Returns (Setup, reason) when the dip-in-uptrend setup is present,
    otherwise (None, reason it was skipped).
    """
    if len(bars) < C.TREND_SMA_LONG + 5:
        return None, "not enough price history"
    return evaluate_row(symbol, add_indicators(bars)[-1], current_price, key)


def evaluate_row(symbol: str, last: dict, current_price: float, key: str | None = None) -> tuple[Setup | None, str]:
    """Same check, given yesterday's indicator row (the backtest uses this directly)."""
    atr, sma_l, sma_m, high_n = last["atr"], last["sma_long"], last["sma_mid"], last["high_n"]
    prev_close = last["close"]
    if any(x is None for x in (atr, sma_l, sma_m, high_n)) or atr <= 0:
        return None, "indicators not ready"

    day_move = (current_price / prev_close - 1) * 100
    if abs(day_move) > C.MAX_DAY_MOVE_PCT:
        return None, f"moved {day_move:+.1f}% today (limit {C.MAX_DAY_MOVE_PCT}%)"
    if not (current_price > sma_l and sma_m > sma_l):
        return None, "not in an uptrend (needs price > 200-day and 50-day > 200-day)"
    p = profile(key)
    if p["kind"] == "breakout":
        high_20 = last.get("high_20")
        if high_20 is None:
            return None, "indicators not ready"
        if current_price <= high_20:
            return None, f"no breakout (price {current_price:.2f} is below the 20-day high {high_20:.2f})"
        if current_price > high_20 + atr:
            return None, "already ran too far above the 20-day high (no chasing)"
        detail = f"broke above the 20-day high {high_20:.2f}"
    else:
        if current_price < sma_m:
            return None, "dip went below the 50-day average"
        dip_atr = (high_n - current_price) / atr
        if dip_atr < C.MIN_DIP_ATR:
            return None, f"no real dip ({dip_atr:.1f} x ATR below the {C.DIP_LOOKBACK}-day high)"
        if dip_atr > C.MAX_DIP_ATR:
            return None, f"drop too large ({dip_atr:.1f} x ATR), looks like a breakdown"
        detail = f"dip of {dip_atr:.1f} x ATR from the {C.DIP_LOOKBACK}-day high {high_n:.2f}"

    entry = round(current_price, 2)
    stop, target = stop_and_target(entry, atr, key)
    reason = (
        f"uptrend (price {entry:.2f} > 50-day {sma_m:.2f} > 200-day {sma_l:.2f}); "
        f"{detail}; today {day_move:+.1f}%"
    )
    rank = last["ret_63"] if last["ret_63"] is not None else 0.0
    return Setup(symbol, entry, stop, target, float(atr), rank, reason), "setup found"


def stop_and_target(entry: float, atr: float, key: str | None = None) -> tuple[float, float]:
    """Your ATR rule. Prices go to whole cents (the broker requires it): the stop
    is rounded down and the target up, so neither ends up tighter than the rule."""
    p = profile(key)
    mult = min(max(p.get("stop_atr", C.STOP_ATR_MULTIPLE), C.MIN_STOP_ATR), C.MAX_STOP_ATR)
    stop = math.floor((entry - mult * atr) * 100) / 100
    target = math.ceil((entry + p.get("reward", C.REWARD_MULTIPLE) * (entry - stop)) * 100) / 100
    return stop, target


# ---------------------------------------------------------------------------
# Position sizing
# ---------------------------------------------------------------------------
@dataclass
class Sizing:
    shares: int
    dollars_at_risk: float
    risk_pct: float
    position_value: float
    position_pct: float
    note: str


def size_position(equity: float, entry: float, stop: float, risk_budget: float | None = None) -> Sizing:
    """shares = dollars at risk / (entry - stop), always rounded down,
    then capped by the position-size limit."""
    risk_pct = min(C.RISK_PER_TRADE_PCT, C.ABSOLUTE_MAX_RISK_PCT)
    dollars = equity * risk_pct / 100
    if risk_budget is not None:
        dollars = min(dollars, risk_budget)
    per_share = entry - stop
    if per_share <= 0 or dollars <= 0:
        return Sizing(0, 0, 0, 0, 0, "no risk budget")
    shares = math.floor(dollars / per_share)
    note = "sized by risk"
    max_by_value = math.floor(equity * C.MAX_POSITION_PCT / 100 / entry)
    if shares > max_by_value:
        shares, note = max_by_value, f"capped at {C.MAX_POSITION_PCT}% position size"
    at_risk = shares * per_share
    value = shares * entry
    return Sizing(shares, at_risk, at_risk / equity * 100, value, value / equity * 100, note)
