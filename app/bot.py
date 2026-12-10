"""
ATR pullback trading bot for an Alpaca PAPER account.

    python bot.py               run all day: checks every 15 min while the market is open
    python bot.py --once        one check, then exit
    python bot.py --dry-run     show what it would do, without placing or cancelling anything
    python bot.py --status      print account, positions and open orders

Kill switch: create a file named STOP in this folder (or run stop_bot.bat).
The bot places no new orders while it exists. Stops and targets already at
Alpaca stay in place, so open positions stay protected.
"""
from __future__ import annotations

import argparse
import csv
import logging
import socket
import sys
import time
from datetime import datetime, timedelta
from logging.handlers import RotatingFileHandler
from pathlib import Path
from tzutil import get_zone


import config as C
from companies import sector
import strategy as S

HERE = Path(__file__).resolve().parent
STOP_FILE = HERE / "STOP"
LOG_DIR = HERE / "logs"
TRADE_LOG = HERE / "trade_log.csv"
TZ = get_zone(C.TIMEZONE)
NY = get_zone("America/New_York")

log = logging.getLogger("atrbot")

# ---------------------------------------------------------------------------
# One bot at a time. Every bot (this one and Auto Stock Bot) must hold this
# private local port before it may trade. Windows lets only one program hold it.
# ---------------------------------------------------------------------------
TRADING_LOCK_PORT = 8766   # held by whichever bot is allowed to trade
APP_LOCK_PORT = 8767       # held by the running Auto Stock Bot dashboard
_lock_sockets: dict[int, socket.socket] = {}


def claim_port_lock(port: int) -> bool:
    """Reserves a private local port as a lock. It is only bound, never listened on,
    so nothing can connect and Windows frees it the moment the program closes."""
    if port in _lock_sockets:
        return True
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):  # Windows: never share this port
        s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    try:
        s.bind(("127.0.0.1", port))
    except OSError:
        s.close()
        return False
    _lock_sockets[port] = s
    return True


def claim_trading_lock() -> bool:
    return claim_port_lock(TRADING_LOCK_PORT)


def has_trading_lock() -> bool:
    return TRADING_LOCK_PORT in _lock_sockets

ANOTHER_BOT = ("Another bot is already running on this computer (Auto Stock Bot or the text-window bot). "
               "Only one bot may trade at a time, so this one won't start. Close the other one first.")


def setup_logging():
    LOG_DIR.mkdir(exist_ok=True)
    fmt = logging.Formatter("%(asctime)s  %(levelname)-7s %(message)s", "%Y-%m-%d %H:%M:%S")
    fh = RotatingFileHandler(LOG_DIR / "bot.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8")
    fh.setFormatter(fmt)
    log.handlers[:] = [fh]
    if sys.stdout is not None:  # no console when started without a window
        sh = logging.StreamHandler(sys.stdout)
        sh.setFormatter(fmt)
        log.handlers.append(sh)
    log.setLevel(logging.INFO)


TRADE_FIELDS = [
    "time_central", "action", "symbol", "shares", "entry_limit", "stop", "target", "atr",
    "stop_distance", "stop_atr_multiple", "dollars_at_risk", "risk_pct_of_account",
    "position_value", "position_pct_of_account", "order_id", "reason",
]


def write_trade_log(row: dict):
    new = not TRADE_LOG.exists()
    with TRADE_LOG.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=TRADE_FIELDS)
        if new:
            w.writeheader()
        w.writerow({k: row.get(k, "") for k in TRADE_FIELDS})


def hhmm(s: str):
    h, m = s.split(":")
    return int(h), int(m)


def in_entry_window(now: datetime) -> bool:
    local = now.astimezone(TZ)
    start = local.replace(hour=hhmm(C.NO_ENTRY_BEFORE)[0], minute=hhmm(C.NO_ENTRY_BEFORE)[1], second=0, microsecond=0)
    cutoff = C.NO_ENTRY_AFTER
    early = getattr(C, "EARLY_CLOSE_CUTOFF", {})   # {date: "HH:MM"} on half days (set by Auto Stock Bot)
    if local.date() in early and early[local.date()] < cutoff:
        cutoff = early[local.date()]
    end = local.replace(hour=hhmm(cutoff)[0], minute=hhmm(cutoff)[1], second=0, microsecond=0)
    return start <= local < end


def is_bot_order(o) -> bool:
    return o.client_order_id.startswith(C.ORDER_TAG + "-")


# ---------------------------------------------------------------------------
# Portfolio risk
# ---------------------------------------------------------------------------
def portfolio_risk(positions, open_orders, equity):
    """Dollars that would be lost if every stop hit (based on entry price),
    plus the value already invested. Pending bot buys count as if filled."""
    stops = {}
    for o in open_orders:
        if o.side == "sell" and o.stop_price:
            stops.setdefault(o.symbol, []).append(o.stop_price)
    total_risk, exposure, unprotected = 0.0, 0.0, []
    held = set()
    # a stock with a pending market sell is on its way out (e.g. you pressed Sell now), not unprotected
    selling = {o.symbol for o in open_orders if o.side == "sell" and o.type == "market"}
    for p in positions:
        held.add(p["symbol"])
        exposure += abs(p["market_value"])
        if p["symbol"] in stops:
            stop = max(stops[p["symbol"]])
            total_risk += max(0.0, p["avg_entry"] - stop) * p["qty"]
        elif p["symbol"] not in selling:
            unprotected.append(p["symbol"])
            total_risk += equity * C.RISK_PER_TRADE_PCT / 100  # assume a full unit of risk
    pending = [o for o in open_orders if o.side == "buy" and o.filled_qty < o.qty]
    for o in pending:
        remaining = o.qty - o.filled_qty
        limit = o.limit_price or 0
        exposure += remaining * limit
        if o.symbol in stops:
            total_risk += max(0.0, limit - max(stops[o.symbol])) * remaining
    return total_risk, exposure, unprotected, held, {o.symbol for o in pending}


# ---------------------------------------------------------------------------
# One check
# ---------------------------------------------------------------------------
def real_money(broker) -> bool:
    return bool(getattr(broker, "is_real", False))


def managed_symbols(broker, open_orders) -> set[str]:
    """Stocks the bot itself bought (or has its own orders for). In a real-money account
    the bot looks after only these, and leaves everything else in the account alone."""
    syms = {o.symbol for o in open_orders if is_bot_order(o)}
    try:
        since = datetime.now(TZ) - timedelta(days=200)
        syms |= {o.symbol for o in broker.orders("all", after=since) if is_bot_order(o) and o.side == "buy" and o.filled_qty > 0}
    except Exception:
        log.exception("Couldn't read past orders to tell the bot's stocks apart")
    return syms


def run_once(broker, dry_run: bool = False, progress=None, approve=None, waiting_approval=None, reviewer=None) -> dict:
    """Returns a short summary dict (used by the tests). progress(step) is told which step is running.
    approve(plan) is called instead of placing a buy when C.ASK_BEFORE_BUY is on (real money);
    waiting_approval is the set of tickers already waiting for the person's answer.
    reviewer(plan) is the optional AI reviewer: it returns None (no opinion) or a dict with
    "verdict" ("allow"/"block"), "reason" and "enforced" (True = a block stops the buy). It can
    only stop a buy the rules already chose, never add one."""
    step = progress or (lambda _s: None)
    summary = {"placed": [], "orders": [], "cancelled": [], "skipped": {}, "setups": [], "halt": None, "dry_run": dry_run,
               "queued": [], "real": real_money(broker), "ai_blocked": []}
    real = summary["real"]
    waiting_approval = set(waiting_approval or ())

    def halt(msg):
        summary["halt"] = msg
        log.info("No new entries: %s", msg)
        return summary

    if STOP_FILE.exists():
        return halt("kill switch is on (STOP file exists)")

    step("account")
    clock = broker.clock()
    now = clock["now"]
    if not clock["is_open"]:
        return halt(f"market closed, next open {clock['next_open'].astimezone(TZ):%a %b %d %I:%M %p} Central")

    acct = broker.account()
    equity = acct["equity"]
    if acct["blocked"]:
        return halt(f"{getattr(broker, 'name', 'The broker')} reports the account is blocked from trading")
    cap = None
    if real:
        cap = float(getattr(C, "REAL_MONEY_CAP", 0) or 0)
        if cap <= 0:
            return halt("real money: set the most the bot may use in Settings first")
    day_pl_pct = (equity / acct["last_equity"] - 1) * 100 if acct["last_equity"] else 0.0
    log.info(f"Account equity ${equity:,.2f} ({day_pl_pct:+.2f}% today), buying power ${acct['buying_power']:,.2f}")

    # 1. Cancel the bot's own buy orders that have waited too long unfilled.
    open_orders = broker.orders("open")
    for o in open_orders:
        if o.side == "buy" and is_bot_order(o) and o.filled_qty == 0 and o.submitted_at:
            age_min = (now - o.submitted_at).total_seconds() / 60
            if age_min >= C.CANCEL_UNFILLED_AFTER_MIN:
                if dry_run:
                    log.info("[dry run] would cancel unfilled %s buy (%.0f min old)", o.symbol, age_min)
                else:
                    broker.cancel(o.id)
                    log.info("Cancelled unfilled %s buy after %.0f min", o.symbol, age_min)
                    write_trade_log({
                        "time_central": now.astimezone(TZ).strftime("%Y-%m-%d %H:%M"),
                        "action": "CANCEL unfilled buy", "symbol": o.symbol, "shares": int(o.qty),
                        "entry_limit": o.limit_price, "order_id": o.id,
                        "reason": f"not filled within {C.CANCEL_UNFILLED_AFTER_MIN} min; price moved away",
                    })
                summary["cancelled"].append(o.symbol)
    if summary["cancelled"] and not dry_run:
        open_orders = broker.orders("open")

    positions = broker.positions()
    others = set()
    if real:   # only the bot's own stocks count; the rest of the account is left alone
        mine = managed_symbols(broker, open_orders)
        others = {p["symbol"] for p in positions if p["symbol"] not in mine}
        positions = [p for p in positions if p["symbol"] in mine]
        open_orders_mine = [o for o in open_orders if o.symbol in mine or is_bot_order(o)]
    else:
        open_orders_mine = open_orders
    total_risk, exposure, unprotected, held, pending = portfolio_risk(positions, open_orders_mine, equity)
    pending |= waiting_approval
    for sym in unprotected:
        log.warning("Position %s has NO stop order at Alpaca. Check it in the Alpaca dashboard.", sym)
    for p in positions:
        log.info(f"  holding {p['symbol']} {p['qty']:.0f} sh @ {p['avg_entry']:.2f}, now {p['price']:.2f}, P/L ${p['unrealized_pl']:,.2f}")
    log.info(f"Open risk ${total_risk:,.0f} ({total_risk / equity * 100:.2f}%), invested ${exposure:,.0f} "
             f"({exposure / equity * 100:.1f}%), {len(held)} positions + {len(pending)} pending buys")

    # 2. Account-level gates
    if not in_entry_window(now):
        return halt(f"outside the entry window {C.NO_ENTRY_BEFORE}-{C.NO_ENTRY_AFTER} Central")
    if day_pl_pct <= -C.DAILY_LOSS_LIMIT_PCT:
        return halt(f"daily loss limit hit ({day_pl_pct:.2f}% today)")
    if real:
        lost = acct["last_equity"] - equity
        limit = float(getattr(C, "REAL_DAILY_LOSS_DOLLARS", 0) or 0)
        if limit > 0 and lost >= limit:
            return halt(f"real money: down ${lost:,.0f} today, your stop-for-the-day limit is ${limit:,.0f}")
    today_start = now.astimezone(TZ).replace(hour=0, minute=0, second=0, microsecond=0)
    todays = [o for o in broker.orders("all", after=today_start)
              if o.side == "buy" and is_bot_order(o) and (o.filled_qty > 0 or o.status in ("new", "accepted", "partially_filled", "pending_new"))]
    entries_left_today = C.MAX_NEW_ENTRIES_PER_DAY - len(todays)
    slots = C.MAX_OPEN_POSITIONS - len(held | pending)
    risk_left = equity * C.MAX_TOTAL_RISK_PCT / 100 - total_risk
    exposure_cap = equity * C.MAX_TOTAL_EXPOSURE_PCT / 100
    if cap is not None:
        exposure_cap = min(exposure_cap, cap)    # never more than the person allowed
    exposure_left = exposure_cap - exposure
    if real and exposure_left < 1:
        return halt(f"real money: the bot already uses ${exposure:,.0f} of the ${cap:,.0f} you allowed")
    max_new = min(C.MAX_NEW_ENTRIES_PER_RUN, entries_left_today, slots)
    if max_new <= 0:
        return halt(f"limit reached (entries left today {entries_left_today}, open slots {slots})")
    if risk_left < equity * 0.25 / 100:
        return halt(f"total open risk is at the {C.MAX_TOTAL_RISK_PCT}% cap")

    # 3. Cooldown: tickers sold recently
    since = now - timedelta(days=C.COOLDOWN_DAYS)
    cooldown = {o.symbol for o in broker.orders("closed", after=since) if o.side == "sell" and o.filled_qty > 0}

    # 4. Market data
    step("prices")
    symbols = sorted(set(C.WATCHLIST) | {C.MARKET_FILTER_SYMBOL})
    today_ny = now.astimezone(NY).date()
    end = datetime(today_ny.year, today_ny.month, today_ny.day, tzinfo=NY)  # completed bars only
    bars = broker.daily_bars(symbols, end - timedelta(days=430), end)
    bars = {s: [x for x in rows if x["t"].astimezone(NY).date() < today_ny] for s, rows in bars.items()}
    prices = broker.latest_prices(symbols)

    step("market")
    mkt = C.MARKET_FILTER_SYMBOL
    if mkt not in bars or mkt not in prices:
        return halt(f"no data for {mkt}")
    ok, why = S.market_ok(bars[mkt], prices[mkt])
    log.info("Market filter: %s", why)
    if not ok:
        return halt("market filter: " + why)

    # 5. Scan
    step("scan")
    setups = []
    scan_list = S.universe()
    for sym in scan_list:
        if sym in held or sym in pending:
            reason = "already held or pending"
        elif sym in others:
            reason = "you already own it yourself (the bot leaves your own stocks alone)"
        elif sym in cooldown:
            reason = f"sold within the last {C.COOLDOWN_DAYS} days (cooldown)"
        elif sym in C.EARNINGS_BLACKOUT:
            reason = "on the earnings blackout list"
        elif sym in getattr(C, "EARNINGS_AUTO", {}):
            reason = f"reports earnings soon ({C.EARNINGS_AUTO[sym]})"
        elif sym not in bars or sym not in prices:
            reason = "no price data"
        else:
            setup, reason = S.evaluate(sym, bars[sym], prices[sym])
            if setup:
                setups.append(setup)
        summary["skipped"][sym] = reason
    setups.sort(key=lambda s: s.rank_score, reverse=True)  # strongest 3-month trend first
    summary["setups"] = [s.symbol for s in setups]
    log.info("Scanned %d tickers: %d setups (%s)", len(scan_list), len(setups), ", ".join(s.symbol for s in setups) or "none")

    # 6. Place orders
    step("orders")
    in_sector = {}
    for s_ in held | pending:
        if sector(s_):
            in_sector[sector(s_)] = in_sector.get(sector(s_), 0) + 1
    summary["sector_skips"] = []
    for st in setups:
        if len(summary["placed"]) + len(summary["queued"]) >= max_new:
            break
        sec = sector(st.symbol)
        if sec and in_sector.get(sec, 0) >= getattr(C, "MAX_PER_SECTOR", 99):
            log.info("Skip %s: already %d %s stocks (limit %d)", st.symbol, in_sector[sec], sec, C.MAX_PER_SECTOR)
            summary["sector_skips"].append((st.symbol, sec))
            continue
        budget = risk_left
        if real:   # real money uses its own, usually smaller, risk per trade
            budget = min(budget, equity * min(float(getattr(C, "REAL_RISK_PCT", 0.5)), C.RISK_PER_TRADE_PCT) / 100)
        sz = S.size_position(equity, st.entry, st.stop, risk_budget=budget)
        if sz.shares > 0 and sz.position_value > exposure_left:
            sz = S.size_position(equity, st.entry, st.stop, risk_budget=min(budget, exposure_left / st.entry * (st.entry - st.stop)))
        if sz.shares < 1 or (sz.risk_pct < 0.25 and not real):   # a small real-money limit makes small trades
            log.info("Skip %s: not enough room left under the risk/exposure caps", st.symbol)
            continue
        if sz.risk_pct > C.ABSOLUTE_MAX_RISK_PCT:  # belt and braces for your 5% rule
            log.error("Refusing %s: risk %.2f%% is above %.1f%%", st.symbol, sz.risk_pct, C.ABSOLUTE_MAX_RISK_PCT)
            continue
        dist = st.entry - st.stop
        row = {
            "time_central": now.astimezone(TZ).strftime("%Y-%m-%d %H:%M"),
            "action": "BUY bracket (limit, GTC)", "symbol": st.symbol, "shares": sz.shares,
            "entry_limit": f"{st.entry:.2f}", "stop": f"{st.stop:.2f}", "target": f"{st.target:.2f}",
            "atr": f"{st.atr:.2f}", "stop_distance": f"{dist:.2f}", "stop_atr_multiple": f"{dist / st.atr:.2f}",
            "dollars_at_risk": f"{sz.dollars_at_risk:.2f}", "risk_pct_of_account": f"{sz.risk_pct:.2f}",
            "position_value": f"{sz.position_value:.2f}", "position_pct_of_account": f"{sz.position_pct:.1f}",
            "reason": f"{st.reason}; {sz.note}",
        }
        log.info(f"{'[dry run] would ' if dry_run else ''}BUY {st.symbol} {sz.shares} sh limit {st.entry:.2f} | "
                 f"ATR {st.atr:.2f} | stop {st.stop:.2f} ({dist:.2f} away, {dist / st.atr:.2f} x ATR) | "
                 f"target {st.target:.2f} | risk ${sz.dollars_at_risk:,.0f} ({sz.risk_pct:.2f}%) | "
                 f"value ${sz.position_value:,.0f} ({sz.position_pct:.1f}%) | {st.reason}")
        if reviewer is not None:
            try:
                verdict = reviewer({"symbol": st.symbol, "shares": sz.shares, "entry": st.entry, "stop": st.stop,
                                    "target": st.target, "risk": sz.dollars_at_risk, "value": sz.position_value,
                                    "reason": st.reason, "market": why, "real": real, "dry_run": dry_run,
                                    "closes": [round(b["close"], 2) for b in bars.get(st.symbol, [])[-20:]]})
            except Exception as e:   # the AI is an extra check; if it fails, the normal rules decide
                log.warning("AI reviewer failed for %s: %s", st.symbol, e)
                verdict = None
            if verdict and verdict.get("verdict") == "block":
                if verdict.get("enforced"):
                    log.info("AI reviewer blocked %s: %s", st.symbol, verdict.get("reason", ""))
                    summary["ai_blocked"].append((st.symbol, verdict.get("reason", "")))
                    summary["skipped"][st.symbol] = "AI reviewer: " + verdict.get("reason", "")
                    continue
                log.info("AI reviewer would have blocked %s (advice only): %s", st.symbol, verdict.get("reason", ""))
        if dry_run:
            if sec:
                in_sector[sec] = in_sector.get(sec, 0) + 1
            summary["placed"].append(st.symbol)
            summary["orders"].append(row)
            continue
        coid = f"{C.ORDER_TAG}-{st.symbol}-{now.astimezone(TZ):%Y%m%d%H%M%S}"
        if approve is not None and getattr(C, "ASK_BEFORE_BUY", False):
            approve({"symbol": st.symbol, "shares": sz.shares, "entry": st.entry, "stop": st.stop, "target": st.target,
                     "risk": sz.dollars_at_risk, "value": sz.position_value, "coid": coid, "row": row, "reason": st.reason})
            log.info("Asked you to approve buying %s (%d shares)", st.symbol, sz.shares)
            if sec:
                in_sector[sec] = in_sector.get(sec, 0) + 1
            summary["queued"].append(st.symbol)
            summary["orders"].append(row)
            risk_left -= sz.dollars_at_risk
            exposure_left -= sz.position_value
            continue
        try:
            order = broker.submit_bracket(st.symbol, sz.shares, st.entry, st.stop, st.target, coid)
        except Exception as e:  # one rejected order shouldn't stop the run
            log.error("Order for %s was rejected: %s", st.symbol, e)
            continue
        row["order_id"] = order.id
        write_trade_log(row)
        if sec:
            in_sector[sec] = in_sector.get(sec, 0) + 1
        summary["placed"].append(st.symbol)
        summary["orders"].append(row)
        risk_left -= sz.dollars_at_risk
        exposure_left -= sz.position_value
    if not summary["placed"] and not summary["queued"]:
        log.info("No trade this run. Doing nothing is a valid decision.")
    return summary


# ---------------------------------------------------------------------------
# Status and loop
# ---------------------------------------------------------------------------
def print_status(broker):
    a = broker.account()
    c = broker.clock()
    print(f"Paper account {a['number']}: equity ${a['equity']:,.2f}, buying power ${a['buying_power']:,.2f}")
    print(f"Market {'OPEN' if c['is_open'] else 'closed'}; next open {c['next_open'].astimezone(TZ):%a %b %d %I:%M %p} Central")
    for p in broker.positions():
        print(f"  {p['symbol']:6} {p['qty']:>6.0f} sh  entry {p['avg_entry']:.2f}  now {p['price']:.2f}  P/L ${p['unrealized_pl']:,.2f}")
    for o in broker.orders("open"):
        px = o.limit_price or o.stop_price
        print(f"  order {o.side:4} {o.symbol:6} {o.qty:>5.0f} {o.type:6} @ {px}  [{o.status}]  {o.client_order_id}")
    print("Kill switch:", "ON (STOP file present)" if STOP_FILE.exists() else "off")


def sleep_until_next(broker):
    try:
        c = broker.clock()
    except Exception:
        log.exception("Could not read the market clock; retrying in 5 minutes")
        c = None
    if c is None:
        secs = 300
    elif c["is_open"]:
        secs = C.RUN_EVERY_MIN * 60
    else:
        secs = max(60, (c["next_open"] - c["now"]).total_seconds() + 5 * 60)
        log.info("Market closed. Sleeping until %s Central.", (c["now"] + timedelta(seconds=secs)).astimezone(TZ).strftime("%a %I:%M %p"))
    end = time.time() + secs
    while time.time() < end:  # wake every minute to honour the kill switch
        if STOP_FILE.exists():
            return
        time.sleep(min(60, end - time.time()))


def main():
    ap = argparse.ArgumentParser(description="ATR pullback bot (Alpaca paper only)")
    ap.add_argument("--once", action="store_true", help="run one check and exit")
    ap.add_argument("--dry-run", action="store_true", help="never place or cancel orders")
    ap.add_argument("--status", action="store_true", help="show account, positions and orders")
    args = ap.parse_args()

    from broker import AlpacaBroker, LiveKeyError, load_env
    load_env(HERE / ".env")
    setup_logging()
    try:
        broker = AlpacaBroker()
    except LiveKeyError as e:
        log.error(str(e))
        sys.exit(1)

    if args.status:
        print_status(broker)
        return

    log.info("ATR bot starting (%s). Paper account only. Create a file named STOP to halt.",
             "DRY RUN, no orders" if args.dry_run else "LIVE ON PAPER")
    errors = 0
    while True:
        if STOP_FILE.exists():
            log.info("Kill switch found (STOP file). Exiting. Existing stops and targets stay active at Alpaca.")
            break
        try:
            run_once(broker, dry_run=args.dry_run)
            errors = 0
        except Exception:
            errors += 1
            log.exception("Run failed (%d in a row)", errors)
            if errors >= 5:
                log.error("5 failures in a row; stopping. Existing stops and targets stay active at Alpaca.")
                sys.exit(2)
        if args.once:
            break
        sleep_until_next(broker)


if __name__ == "__main__":
    main()
