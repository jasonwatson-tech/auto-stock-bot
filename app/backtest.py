"""
Backtest: replay the same rules over past daily prices to see how they would
have done. It is a rough check, not a promise.

    python backtest.py              last 5 years, watchlist from config.py
    python backtest.py --years 3

Simplifications (be aware of them):
- One check per day, at the open. The live bot checks every 15 minutes.
- Entry fills at the day's open price.
- If the stop and the target are both touched on the same day, it assumes the
  stop hit first (the cautious assumption).
- A gap through the stop exits at the open price, like NVDA on Nov 5.
- No commissions (Alpaca has none) and no slippage beyond gaps.
- Uses today's watchlist, so it favours stocks that are big today
  ("survivorship bias"). Results look better than real life would.

Writes backtest_trades.csv and backtest_equity.csv.
"""
from __future__ import annotations

import argparse
import csv
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

import config as C
import strategy as S
from companies import sector

HERE = Path(__file__).resolve().parent


def run_backtest(data: dict[str, list[dict]], start_equity: float = 100_000.0, key: str | None = None, start_date=None):
    """key: which trading style to test (None = the active one).
    start_date: only trade from this date on (earlier data is used to warm up the averages)."""
    scan = S.universe(key)
    breakout = S.profile(key)["kind"] == "breakout"
    mkt = C.MARKET_FILTER_SYMBOL
    # per ticker: date -> today's bar, and date -> yesterday's indicator row
    bar_on, prev_ind = {}, {}
    for sym, bars in data.items():
        ind = S.add_indicators(bars)
        bar_on[sym] = {b["t"].date(): b for b in bars}
        prev_ind[sym] = {bars[i]["t"].date(): ind[i - 1] for i in range(1, len(bars))}
    dates = [b["t"].date() for b in data[mkt]]

    cash = start_equity
    open_pos = {}   # sym -> dict(shares, entry, stop, target, entry_date, atr)
    last_exit = {}  # sym -> date
    trades, curve = [], []

    def close_trade(sym, d, px, why):
        nonlocal cash
        p = open_pos.pop(sym)
        cash += p["shares"] * px
        trades.append({
            "symbol": sym, "entry_date": p["entry_date"], "exit_date": d, "shares": p["shares"],
            "entry": p["entry"], "stop": p["stop"], "target": p["target"], "atr": p["atr"],
            "exit": round(px, 2), "exit_reason": why,
            "pl": round((px - p["entry"]) * p["shares"], 2),
            "r_multiple": round((px - p["entry"]) / (p["entry"] - p["stop"]), 2),
        })
        last_exit[sym] = d

    def value_at(d, col):
        return sum(p["shares"] * (bar_on[s][d][col] if d in bar_on[s] else p["entry"]) for s, p in open_pos.items())

    for d in dates[C.TREND_SMA_LONG + 5:]:
        if start_date and d < start_date:
            continue
        # ---- manage open positions (stops and targets) ----
        for sym in list(open_pos):
            bar = bar_on[sym].get(d)
            if not bar:
                continue
            p = open_pos[sym]
            if bar["open"] <= p["stop"]:
                close_trade(sym, d, bar["open"], "stop (gap)")
            elif bar["open"] >= p["target"]:
                close_trade(sym, d, bar["open"], "target (gap)")
            elif bar["low"] <= p["stop"]:
                close_trade(sym, d, p["stop"], "stop")
            elif bar["high"] >= p["target"]:
                close_trade(sym, d, p["target"], "target")

        # ---- look for new entries at the open ----
        equity_open = cash + value_at(d, "open")
        mrow = prev_ind[mkt].get(d)
        mkt_ok = mrow and mrow["sma_long"] and bar_on[mkt][d]["open"] > mrow["sma_long"]
        if mkt_ok:
            risk = sum(max(0, p["entry"] - p["stop"]) * p["shares"] for p in open_pos.values())
            expo = value_at(d, "open")
            max_new = min(C.MAX_NEW_ENTRIES_PER_RUN, C.MAX_NEW_ENTRIES_PER_DAY, C.MAX_OPEN_POSITIONS - len(open_pos))
            setups = []
            for sym in scan:
                if sym in open_pos or sym not in bar_on or d not in bar_on[sym] or d not in prev_ind[sym]:
                    continue
                if sym in last_exit and (d - last_exit[sym]).days < C.COOLDOWN_DAYS:
                    continue
                row, bar = prev_ind[sym][d], bar_on[sym][d]
                price = bar["open"]
                if breakout and row.get("high_20"):
                    # the live bot checks during the day, so a breakout can be caught when the
                    # price crosses the 20-day high, not only at the open
                    trigger = row["high_20"] + 0.01
                    if bar["high"] >= trigger:
                        price = max(bar["open"], trigger)
                st, _ = S.evaluate_row(sym, row, price, key)
                if st:
                    setups.append(st)
            setups.sort(key=lambda s: s.rank_score, reverse=True)
            placed = 0
            in_sector = {}
            for s_ in open_pos:
                if sector(s_):
                    in_sector[sector(s_)] = in_sector.get(sector(s_), 0) + 1
            for st in setups:
                if placed >= max_new:
                    break
                sec = sector(st.symbol)
                if sec and in_sector.get(sec, 0) >= getattr(C, "MAX_PER_SECTOR", 99):
                    continue
                risk_left = equity_open * C.MAX_TOTAL_RISK_PCT / 100 - risk
                expo_left = equity_open * C.MAX_TOTAL_EXPOSURE_PCT / 100 - expo
                sz = S.size_position(equity_open, st.entry, st.stop, risk_budget=risk_left)
                if sz.position_value > expo_left:
                    shares = math.floor(expo_left / st.entry)
                    sz = S.size_position(equity_open, st.entry, st.stop, risk_budget=shares * (st.entry - st.stop))
                if sz.shares < 1 or sz.risk_pct < 0.25 or sz.position_value > cash:
                    continue
                cash -= sz.position_value
                open_pos[st.symbol] = {"shares": sz.shares, "entry": st.entry, "stop": st.stop,
                                       "target": st.target, "entry_date": d, "atr": round(st.atr, 2)}
                risk += sz.dollars_at_risk
                expo += sz.position_value
                placed += 1
                if sec:
                    in_sector[sec] = in_sector.get(sec, 0) + 1
                # did the stop or target also get hit later on the entry day?
                bar = bar_on[st.symbol][d]
                if bar["low"] <= st.stop:
                    close_trade(st.symbol, d, st.stop, "stop (same day)")
                elif bar["high"] >= st.target:
                    close_trade(st.symbol, d, st.target, "target (same day)")

        curve.append({"date": d, "equity": round(cash + value_at(d, "close"), 2), "positions": len(open_pos)})

    return trades, curve


def summarize(trades, curve, spy_bars, start_equity=100_000.0, max_points=260) -> dict:
    """Plain numbers for the dashboard, plus the S&P 500 (SPY) bought and held over the same days."""
    if not curve:
        return {"error": "Not enough price history to test this period."}
    first, last = curve[0]["date"], curve[-1]["date"]
    years = max((last - first).days / 365.25, 0.01)
    spy = {b["t"].date(): b["close"] for b in spy_bars}
    spy_days = sorted(d for d in spy if first <= d <= last)
    spy0 = spy[spy_days[0]] if spy_days else None

    def worst_drop(values):
        peak, worst = values[0], 0.0
        for v in values:
            peak = max(peak, v)
            worst = min(worst, v / peak - 1)
        return round(worst * 100, 1)

    pts, last_spy = [], spy0
    for c in curve:
        last_spy = spy.get(c["date"], last_spy)
        pts.append({"d": c["date"].isoformat(), "eq": c["equity"],
                    "spy": round(start_equity * last_spy / spy0, 2) if spy0 else None})
    step = max(1, -(-len(pts) // max_points))  # round up, so the chart gets at most ~max_points
    thin = pts[::step]
    if thin[-1] is not pts[-1]:
        thin.append(pts[-1])
    end_eq = curve[-1]["equity"]
    spy_vals = [p["spy"] for p in pts if p["spy"]]
    rs = [t["r_multiple"] for t in trades]
    return {
        "start": first.isoformat(), "end": last.isoformat(), "years": round(years, 1),
        "start_equity": start_equity, "end_equity": round(end_eq, 2),
        "total_pct": round((end_eq / start_equity - 1) * 100, 1),
        "per_year_pct": round(((end_eq / start_equity) ** (1 / years) - 1) * 100, 1),
        "worst_drop_pct": worst_drop([c["equity"] for c in curve]),
        "spy_end": spy_vals[-1] if spy_vals else None,
        "spy_total_pct": round((spy_vals[-1] / start_equity - 1) * 100, 1) if spy_vals else None,
        "spy_worst_drop_pct": worst_drop(spy_vals) if spy_vals else None,
        "trades": len(trades),
        "trades_per_year": round(len(trades) / years),
        "win_rate": round(sum(1 for t in trades if t["pl"] > 0) / len(trades) * 100) if trades else None,
        "avg_r": round(sum(rs) / len(rs), 2) if rs else None,
        "time_in_market_pct": round(sum(1 for c in curve if c["positions"] > 0) / len(curve) * 100),
        "curve": thin,
        "recent_trades": [{**t, "entry_date": str(t["entry_date"]), "exit_date": str(t["exit_date"])} for t in trades[-8:]][::-1],
    }


def report(trades, curve, spy_bars, start_equity=100_000.0):
    print("\n=== Backtest results ===")
    if not curve:
        print("Not enough data.")
        return
    first, last = curve[0]["date"], curve[-1]["date"]
    years = max((last - first).days / 365.25, 0.01)
    end_eq = curve[-1]["equity"]
    total = (end_eq / start_equity - 1) * 100
    cagr = ((end_eq / start_equity) ** (1 / years) - 1) * 100

    def worst_drop(values):
        peak, worst = values[0], 0.0
        for v in values:
            peak = max(peak, v)
            worst = min(worst, v / peak - 1)
        return worst * 100

    spy = [b["close"] for b in spy_bars if first <= b["t"].date() <= last]
    print(f"Period            {first} to {last} ({years:.1f} years)")
    print(f"Start / end       ${start_equity:,.0f} -> ${end_eq:,.0f}")
    print(f"Total return      {total:+.1f}%   (per year {cagr:+.1f}%)")
    print(f"Worst drop        {worst_drop([c['equity'] for c in curve]):.1f}%  (largest fall from a high point)")
    print(f"SPY buy-and-hold  {(spy[-1] / spy[0] - 1) * 100:+.1f}%   worst drop {worst_drop(spy):.1f}%")
    if not trades:
        print("Trades            0")
        return
    rs = [t["r_multiple"] for t in trades]
    wins = sum(1 for t in trades if t["pl"] > 0)
    print(f"Trades            {len(trades)}  ({len(trades) / years:.0f} per year)")
    print(f"Win rate          {wins / len(trades) * 100:.0f}%")
    print(f"Average result    {sum(rs) / len(rs):+.2f} R  (R = the amount risked per trade)")
    print(f"Biggest loss      {min(rs):+.2f} R  (below -1 R means a gap through the stop)")
    print(f"Time in market    {sum(1 for c in curve if c['positions'] > 0) / len(curve) * 100:.0f}% of days")
    print("\nFiles: backtest_trades.csv, backtest_equity.csv")


def write_csv(path, rows):
    if not rows:
        return
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--years", type=float, default=5)
    args = ap.parse_args()
    from broker import AlpacaBroker, load_env
    load_env(HERE / ".env")
    b = AlpacaBroker()
    end = datetime.now(timezone.utc) - timedelta(minutes=20)
    start = end - timedelta(days=int(365.25 * args.years) + 420)  # extra year for the 200-day average
    symbols = sorted(set(C.WATCHLIST) | {C.MARKET_FILTER_SYMBOL})
    print(f"Downloading daily prices for {len(symbols)} tickers...")
    data = b.daily_bars(symbols, start, end)
    trades, curve = run_backtest(data)
    write_csv(HERE / "backtest_trades.csv", trades)
    write_csv(HERE / "backtest_equity.csv", curve)
    report(trades, curve, data[C.MARKET_FILTER_SYMBOL])


if __name__ == "__main__":
    main()
