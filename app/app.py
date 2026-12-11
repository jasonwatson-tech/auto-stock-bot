"""
Auto Stock Bot dashboard.

Runs the same trading engine as bot.py, with a friendly page in your web
browser instead of a text window. It only listens on this computer
(http://127.0.0.1:8765), and it uses only Python's built-in parts.

    python app.py           open the dashboard
    python app.py --demo    open it with made-up data (no Alpaca connection)
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import math
import logging
import os
import secrets
import sys
import threading
import re
import time
import traceback
import urllib.parse
import urllib.request
import webbrowser

import ai as AI
import notify as NOTIFY
from collections import deque
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import config as C
import bot
import strategy as S
import features as F
import backtest as BT
from companies import DESCRIPTIONS, sector
from broker import AlpacaBroker, AlpacaError, BROKERS, LiveKeyError, configured_broker, load_env, make_broker, real_money_unlocked
from brokers_common import BrokerError, SetupError

HERE = Path(__file__).resolve().parent
WEB = HERE / "web"
SETTINGS_FILE = HERE / "settings.json"
JOURNAL_FILE = HERE / "journal.json"
NOTICES_FILE = HERE / "notices.json"   # health warnings from the last day, so they can be read again
EXPECT_FILE = HERE / "expectations.json"
DEFAULT_WATCHLIST = list(C.WATCHLIST)
ENV_FILE = HERE / ".env"
HOST, PORT = "127.0.0.1", 8765
APP_VERSION = "1.11.4"
APP_NAME = "Auto Stock Bot"  # change the name here
BOOT_ID = secrets.token_hex(4)  # changes each time the app starts
TOKEN = secrets.token_hex(16)  # the page must send this back, so other websites can't press the buttons

log = logging.getLogger("atrbot")

# Settings a non-technical user may change, with safe ranges. Everything else stays in config.py.
EDITABLE = {
    "risk_per_trade_pct": ("RISK_PER_TRADE_PCT", 0.25, 2.0, float),
    "max_open_positions": ("MAX_OPEN_POSITIONS", 1, 8, int),
    "max_new_entries_per_day": ("MAX_NEW_ENTRIES_PER_DAY", 1, 5, int),
    "daily_loss_limit_pct": ("DAILY_LOSS_LIMIT_PCT", 0.5, 5.0, float),
    "check_every_min": ("RUN_EVERY_MIN", 15, 60, int),
    "max_per_sector": ("MAX_PER_SECTOR", 1, 5, int),
}
CHECK_CHOICES = (15, 30, 60)
# Real-money limits: (setting, lowest, highest, default)
REAL_LIMITS = (("real_cap", 50, 1_000_000, 1000), ("real_daily_loss", 10, 100_000, 50), ("real_risk_pct", 0.1, 1.0, 0.5))
APPROVAL_MINUTES = 15   # a buy waiting for your OK expires after this long
AI_MODES = ("off", "advise", "block")   # AI reviewer: off / gives its opinion only / can stop a buy
AI_LOG = HERE / "ai_reviews.json"
EVENT_GROUP = {"buy": "trades", "sell": "trades", "lock": "trades", "approve": "approvals",
               "alarm": "problems", "warn": "problems", "problem": "problems", "summary": "daily"}


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------
def load_settings() -> dict:
    s = {"watch_only": True, "was_running": False, "earnings_blackout": [],
         "keep_awake": True, "start_with_windows": False, "tour_done": False, "check_every_min": 30, "strategy": "dip",
         "auto_earnings": True, "lock_gains": False, "watchlist_add": [], "watchlist_remove": [],
         "real_money_on": False, "real_cap": 1000, "real_daily_loss": 50, "real_risk_pct": 0.5, "ask_before_buy": True,
         "phone_on": False, "phone_topic": "", "phone_kinds": ["trades", "approvals", "problems", "daily"], "ai_mode": "off"}
    try:
        s.update(json.loads(SETTINGS_FILE.read_text(encoding="utf-8")))
    except (FileNotFoundError, ValueError):
        pass
    return apply_settings(s)


def apply_settings(s: dict) -> dict:
    if "check_every_min" in s:  # only 15, 30 or 60 minutes
        try:
            s["check_every_min"] = min(CHECK_CHOICES, key=lambda c: abs(c - int(s["check_every_min"])))
        except (TypeError, ValueError):
            s["check_every_min"] = 30
    for name, (attr, lo, hi, kind) in EDITABLE.items():
        if name in s:
            try:
                s[name] = kind(min(max(kind(s[name]), lo), hi))
            except (TypeError, ValueError):
                s[name] = getattr(C, attr)
        else:
            s[name] = getattr(C, attr)
        setattr(C, attr, s[name])
    tickers = s.get("earnings_blackout") or []
    s["earnings_blackout"] = sorted({str(t).strip().upper() for t in tickers if str(t).strip()})[:50]
    C.EARNINGS_BLACKOUT = set(s["earnings_blackout"])
    s["strategy"] = s.get("strategy") if s.get("strategy") in S.PROFILES else "dip"
    S.active = s["strategy"]
    clean = lambda xs: sorted({str(t).strip().upper() for t in (xs or []) if re.fullmatch(r"[A-Za-z][A-Za-z.]{0,9}", str(t).strip())})
    s["watchlist_add"] = [t for t in clean(s.get("watchlist_add")) if t not in DEFAULT_WATCHLIST][:40]
    s["watchlist_remove"] = [t for t in clean(s.get("watchlist_remove")) if t in DEFAULT_WATCHLIST]
    C.WATCHLIST = [t for t in DEFAULT_WATCHLIST if t not in s["watchlist_remove"]] + s["watchlist_add"]
    for k in ("watch_only", "keep_awake", "start_with_windows", "tour_done", "was_running", "auto_earnings", "lock_gains",
              "real_money_on", "ask_before_buy"):
        s[k] = bool(s.get(k, k in ("watch_only", "keep_awake", "auto_earnings", "ask_before_buy")))
    for k, lo, hi, default in REAL_LIMITS:
        try:
            s[k] = float(min(max(float(s.get(k, default)), lo), hi))
        except (TypeError, ValueError):
            s[k] = float(default)
    if not real_money_unlocked():
        s["real_money_on"] = False
    s["phone_on"] = bool(s.get("phone_on"))
    s["phone_topic"] = str(s.get("phone_topic") or "")[:80]
    s["phone_kinds"] = [k for k in (s.get("phone_kinds") or []) if k in NOTIFY.PRIORITY]
    if s.get("ai_mode") not in AI_MODES:
        s["ai_mode"] = "off"
    C.REAL_MONEY_CAP = s["real_cap"]
    C.REAL_DAILY_LOSS_DOLLARS = s["real_daily_loss"]
    C.REAL_RISK_PCT = s["real_risk_pct"]
    C.ASK_BEFORE_BUY = s["ask_before_buy"]
    return s


def save_settings(s: dict):
    SETTINGS_FILE.write_text(json.dumps(s, indent=2), encoding="utf-8")


# ---------------------------------------------------------------------------
# The engine: runs checks in the background and remembers what happened
# ---------------------------------------------------------------------------
class Engine:
    def __init__(self, broker, settings):
        self.broker = broker
        self.settings = settings
        self.running = False
        self.thread = None
        self.wake = threading.Event()
        self.check_lock = threading.Lock()
        self.activity = deque(maxlen=150)
        self.next_check = None
        self.wake_at = None
        self.last_check = None
        self.checking = False
        self.check_step = None
        self.last_scan = None
        self._cache = {}
        self._cache_lock = threading.Lock()
        self.keep_awake = F.KeepAwake()
        self.bt = {"status": "idle"}     # the latest strategy test
        self.earnings = {"by_symbol": {}, "fetched": None, "error": None}
        self._earnings_at = 0.0
        self._lock_tried = set()         # stop orders we already tried to move
        self._last_tick = time.time()
        self.sleep_gaps = deque(maxlen=5)  # times the computer was asleep
        try:
            self.notices = json.loads(NOTICES_FILE.read_text(encoding="utf-8"))
        except Exception:
            self.notices = {}
        self._notices_saved = json.dumps(self.notices, sort_keys=True)
        self._saw_open = None            # last day the market was seen open
        self._summary_sent = None
        self.events_cal = []             # upcoming holidays / half days
        self.approvals = {}              # real money: buys waiting for your OK, by ticker
        self._managed = (0.0, set())     # real money: (when, the bot's own stocks)
        self.phone_error = None          # last problem sending a phone notification
        self._fail_streak, self._fail_told = 0, False
        try:
            self.ai_reviews = json.loads(AI_LOG.read_text(encoding="utf-8"))[-200:]
        except (FileNotFoundError, ValueError):
            self.ai_reviews = []
        self.ai_error = None
        self.weather = None
        self.expectation = None          # what the backtest predicts for the active style
        try:
            self.notes = json.loads(JOURNAL_FILE.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            self.notes = {}
        try:
            self.expectation = json.loads(EXPECT_FILE.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            pass
        self._bt_cache = {}
        self.events = deque(maxlen=50)   # pop-up alerts for the page
        self._event_id = 0
        self._seen_sales = None          # filled sales already reported
        self._alarmed = set()            # unprotected stocks already alerted
        threading.Thread(target=self._monitor, daemon=True).start()

    # ---- controls ------------------------------------------------------
    @property
    def bname(self) -> str:
        return getattr(self.broker, "name", "Alpaca") if self.broker else "your broker"

    @property
    def is_real(self) -> bool:
        return bool(getattr(self.broker, "is_real", False))

    def start(self):
        if not self.broker:
            raise RuntimeError("Connect your broker account first.")
        if self.is_real and not self.settings.get("real_money_on"):
            raise RuntimeError("This is a real-money account. Turn on real money in Settings (type REAL MONEY) before starting.")
        if not isinstance(self.broker, DemoBroker) and not bot.claim_trading_lock():
            raise RuntimeError(bot.ANOTHER_BOT.replace("this one won't start", "Auto Stock Bot can't start trading"))
        if bot.STOP_FILE.exists():
            bot.STOP_FILE.unlink()
        self.running = True
        self.settings["was_running"] = True
        save_settings(self.settings)
        if not (self.thread and self.thread.is_alive()):
            self.thread = threading.Thread(target=self._loop, daemon=True)
            self.thread.start()
        if self.settings.get("keep_awake"):
            self.keep_awake.on()
        if self.settings["watch_only"]:
            mode = "Watch only: it will show what it would buy, without buying"
        elif self.is_real:
            mode = (f"REAL MONEY at {self.bname}: up to ${C.REAL_MONEY_CAP:,.0f}"
                    + (", and it asks you before each buy" if C.ASK_BEFORE_BUY else ", buying on its own"))
        else:
            mode = "Practice trading: it will place paper orders"
        self.add("start", "Bot started", mode + f". It checks the market every {C.RUN_EVERY_MIN} minutes while it's open.")

    def stop(self):
        self.running = False
        self.settings["was_running"] = False
        save_settings(self.settings)
        self.next_check = None
        self.wake.set()
        self.keep_awake.off()
        self.add("stop", "Bot stopped", f"No new orders will be placed. Stops and targets already at {self.bname} stay in place, so open positions stay protected.")

    def check_now(self):
        if self.checking:
            return
        if self.running:
            self.wake.set()
        else:
            threading.Thread(target=self._check, daemon=True).start()

    # ---- loop ----------------------------------------------------------
    def _loop(self):
        me = threading.current_thread()
        while self.running and self.thread is me:   # a replacement loop (from the watchdog) takes over cleanly
            try:
                self._loop_beat = time.time()
                self._check()
                if not self.running:
                    break
                secs = C.RUN_EVERY_MIN * 60
                try:
                    clock = self.broker.clock()
                    if not clock["is_open"]:
                        secs = max(60, (clock["next_open"] - clock["now"]).total_seconds() + 5 * 60)
                except Exception as ex:
                    log.warning("Couldn't read the market clock (%s); trying again in 5 minutes", ex)
                    secs = 300
                self.next_check = datetime.now(timezone.utc) + timedelta(seconds=secs)
                self.wake_at = None
                log.info("Next check at %s", self.next_check.astimezone(bot.TZ).strftime("%a %I:%M %p Central"))
                while self.running and not self.wake.is_set() and self.thread is me:
                    self._loop_beat = time.time()
                    target = self.wake_at or self.next_check
                    left = (target - datetime.now(timezone.utc)).total_seconds()
                    if left <= 0:
                        break
                    self.wake.wait(min(left, 30))
                self.wake.clear()
            except Exception as ex:   # never let the loop die quietly
                log.error("Check loop error: %s\n%s", ex, traceback.format_exc())
                time.sleep(30)
        if self.thread is me:
            self.next_check = None

    def _watchdog(self):
        """Runs every minute from the monitor: makes sure the checking loop is alive and on time."""
        if not self.running or self.checking:
            return
        now = time.time()
        alive = bool(self.thread and self.thread.is_alive())
        late = self.next_check is not None and (datetime.now(timezone.utc) - self.next_check).total_seconds() > 180
        stuck = alive and now - getattr(self, "_loop_beat", now) > 300
        if alive and not late and not stuck:
            return
        why = "stopped" if not alive else "is late" if late else "stopped responding"
        if alive:   # write down exactly where it was, so the cause can be fixed
            frame = sys._current_frames().get(self.thread.ident)
            if frame is not None:
                log.error("Watchdog: the check loop %s. It was here:\n%s", why, "".join(traceback.format_stack(frame)))
        else:
            log.error("Watchdog: the check loop %s", why)
        self._restarts = getattr(self, "_restarts", 0) + 1
        self.add("warn", "The bot missed a check, so it restarted its timer",
                 "It's checking the market now. If this keeps happening, tell us.")
        self.notify("The bot missed a market check", "It restarted its timer and is checking now.", kind="problem")
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def _set_step(self, step):
        self.check_step = step

    def _check(self):
        if not self.check_lock.acquire(blocking=False):
            return
        self.checking = True
        try:
            self._expire_approvals()
            dry = self.settings["watch_only"] or (self.is_real and not self.settings.get("real_money_on"))   # real money off: look only
            summary = bot.run_once(self.broker, dry_run=dry, progress=self._set_step,
                                   approve=self._ask_approval if self.is_real else None,
                                   waiting_approval=set(self.approvals),
                                   reviewer=self._ai_review if self.settings.get("ai_mode", "off") != "off" else None)
            self.last_check = datetime.now(timezone.utc)
            self.last_scan = scan_results(summary, self.last_check)
            for kind, title, detail, sym in describe(summary):
                self.add(kind, title, detail, sym)
                if kind == "buy" and not summary.get("dry_run"):
                    self.event("buy", title, detail.split(" Why:")[0], sym)
                elif kind == "warn":
                    self.event("warn", title, detail)
        except Exception as e:
            log.error("Check failed: %s\n%s", e, traceback.format_exc())
            self.add("error", "Something went wrong during the check", f"{e}. The bot will try again at the next check.")
        finally:
            self.checking = False
            self.check_step = None
            self.check_lock.release()
            self.invalidate()

    # ---- real money: buys waiting for your OK -----------------------------
    def _ask_approval(self, plan):
        plan = dict(plan, asked=datetime.now(timezone.utc).isoformat(),
                    expires=(datetime.now(timezone.utc) + timedelta(minutes=APPROVAL_MINUTES)).isoformat())
        self.approvals[plan["symbol"]] = plan
        title = f"Approve buying {plan['symbol']}?"
        body = (f"{plan['shares']} shares at up to ${plan['entry']:,.2f} (${plan['value']:,.0f}). "
                f"Most you could lose: about ${plan['risk']:,.0f}. Expires in {APPROVAL_MINUTES} min.")
        self.add("approve", title, body + " Why: " + plan.get("reason", ""), plan["symbol"])
        self.event("approve", title, body, plan["symbol"])

    def _expire_approvals(self):
        now = datetime.now(timezone.utc)
        for sym, p in list(self.approvals.items()):
            if datetime.fromisoformat(p["expires"]) <= now:
                self.approvals.pop(sym, None)
                self.add("idle", f"Didn't buy {sym}", f"Nobody approved it within {APPROVAL_MINUTES} minutes, so it was skipped.", sym)

    def answer_approval(self, symbol: str, ok: bool) -> dict:
        self._expire_approvals()
        plan = self.approvals.pop(symbol, None)
        if not plan:
            raise ValueError(f"There's no buy of {symbol} waiting any more (it may have expired).")
        if not ok:
            self.add("cancel", f"You skipped buying {symbol}", "Nothing was bought.", symbol)
            return {"ok": True, "placed": False}
        if not self.broker or not self.is_real or not self.settings.get("real_money_on"):
            raise ValueError("Real money isn't on any more, so nothing was bought.")
        clock = self.broker.clock()
        if not clock["is_open"] or not bot.in_entry_window(clock["now"]):
            raise ValueError("The buying window has closed for today, so nothing was bought.")
        if self.settings.get("watch_only"):
            raise ValueError("The bot is in Watch only mode, so nothing was bought.")
        order = self.broker.submit_bracket(symbol, plan["shares"], plan["entry"], plan["stop"], plan["target"], plan["coid"])
        row = dict(plan["row"], order_id=order.id, reason=plan["row"].get("reason", "") + "; approved by you")
        bot.write_trade_log(row)
        title = f"Bought {plan['shares']} {symbol} (you approved)"
        detail = (f"Limit order at ${plan['entry']:,.2f} with a safety stop at ${plan['stop']:,.2f} and a profit target at "
                  f"${plan['target']:,.2f}. Most it can lose: about ${plan['risk']:,.0f}.")
        self.add("buy", title, detail, symbol)
        self.event("buy", title, detail, symbol)
        self.invalidate()
        return {"ok": True, "placed": True, "order_id": order.id}

    def managed(self, orders=None) -> set:
        """Real money: the stocks the bot bought itself (it leaves everything else alone)."""
        when, syms = self._managed
        if time.time() - when > 120 or orders is not None and not syms:
            syms = bot.managed_symbols(self.broker, orders if orders is not None else self.broker.orders("open"))
            self._managed = (time.time(), syms)
        return syms

    def add(self, kind, title, detail="", symbol=None):
        now = datetime.now(timezone.utc).isoformat()
        last = self.activity[0] if self.activity else None
        if kind == "idle" and last and last["kind"] == "idle" and last["title"] == title:
            # same "nothing to do" result as last time: update that line instead of adding another
            last.update(time=now, detail=detail, count=last.get("count", 1) + 1)
            return
        self.activity.appendleft({"time": now, "first_time": now, "kind": kind, "count": 1,
                                  "title": title, "detail": detail, "symbol": symbol})

    def event(self, kind, title, body="", symbol=None):
        self._event_id += 1
        self.events.append({"id": self._event_id, "kind": kind, "title": title, "body": body, "symbol": symbol})
        self.notify(title, body, kind=kind)

    # ---- phone notifications ----------------------------------------------
    def notify(self, title, body="", kind="problem", force=False):
        """Sends a phone notification in the background, if the person turned them on for this kind."""
        group = EVENT_GROUP.get(kind, kind)
        st = self.settings
        if isinstance(self.broker, DemoBroker) and not force:
            return
        if not force and not (st.get("phone_on") and st.get("phone_topic") and group in st.get("phone_kinds", [])):
            return
        prefix = "REAL MONEY: " if self.is_real and group in ("trades", "approvals") else ("Practice: " if group == "trades" else "")
        # practice trades arrive quietly (ntfy priority 2); real-money trades and anything needing action are louder
        send_as = "practice" if group == "trades" and not self.is_real else group

        def go():
            try:
                NOTIFY.send(st.get("phone_topic"), prefix + title, body or title, send_as)
                self.phone_error = None
            except Exception as ex:
                self.phone_error = str(ex)
                log.warning("Phone notification failed: %s", ex)
        if force:
            go()
            if self.phone_error:
                raise ValueError(f"Couldn't send it ({self.phone_error}).")
        else:
            threading.Thread(target=go, daemon=True).start()

    def _daily_jobs(self):
        """Tells the phone once if the broker can't be reached for 15 minutes while the bot runs."""
        if self._fail_streak >= 15 and self.running and not self._fail_told:
            self._fail_told = True
            self.notify(f"Can't reach {self.bname}", "The bot couldn't reach your broker for 15 minutes. "
                        "Check the computer's internet connection.", kind="problem")
        if self._fail_streak == 0:
            self._fail_told = False

    # ---- AI reviewer ----------------------------------------------------------
    def _ai_review(self, plan):
        """Called by the bot before each buy. Returns None (no opinion) or the AI's verdict."""
        mode = self.settings.get("ai_mode", "off")
        key = os.getenv("ANTHROPIC_API_KEY", "").strip()
        if mode == "off" or not key:
            return None
        sym = plan["symbol"]
        try:
            news = self.broker.news(sym, limit=8)
        except Exception:
            news = []
        earn = (self.earnings or {}).get("by_symbol", {}).get(sym) if isinstance(self.earnings, dict) else None
        ctx = {"name": (DESCRIPTIONS.get(sym) or "").split(".")[0][:80] if DESCRIPTIONS.get(sym) else sym,
               "sector": sector(sym), "news": news,
               "earnings": f"{earn['date']} ({earn.get('when', '')})" if earn else None,
               "price": plan["closes"][-1] if plan.get("closes") else None,
               "today": datetime.now(bot.TZ).strftime("%A %B %d, %Y")}
        try:
            v = AI.review(key, plan, ctx)
            self.ai_error = None
        except Exception as ex:
            self.ai_error = str(ex)
            log.warning("AI reviewer couldn't review %s: %s", sym, ex)
            self.add("ai", f"AI reviewer couldn't check {sym}", f"{ex}. The bot's normal rules decide this one.", sym)
            return None
        rec = {"time": datetime.now(timezone.utc).isoformat(), "symbol": sym, "mode": mode, "verdict": v["verdict"],
               "reason": v["reason"], "explain": v["explain"], "entry": plan["entry"], "stop": plan["stop"],
               "target": plan["target"], "watch_only": bool(plan.get("dry_run")), "tokens": v.get("tokens", 0)}
        self.ai_reviews = (self.ai_reviews + [rec])[-200:]
        try:
            AI_LOG.write_text(json.dumps(self.ai_reviews), encoding="utf-8")
        except OSError:
            pass
        if v["verdict"] == "block":
            title = f"AI reviewer {'stopped' if mode == 'block' else 'would have stopped'} buying {sym}"
            self.add("ai", title, v["reason"] + ("" if mode == "block" else " (Advice only: the bot's rules still decide.)"), sym)
        else:
            self.add("ai", f"AI reviewer: OK to buy {sym}", v["explain"] or v["reason"], sym)
        return dict(v, enforced=(mode == "block"))

    def ai_state(self) -> dict:
        return {"mode": self.settings.get("ai_mode", "off"), "has_key": bool(os.getenv("ANTHROPIC_API_KEY", "").strip()),
                "model": AI.MODEL, "error": self.ai_error, "recent": list(reversed(self.ai_reviews[-12:])),
                "blocked": sum(1 for r in self.ai_reviews if r["verdict"] == "block"),
                "reviewed": len(self.ai_reviews)}

    # ---- AI explainer: answers questions about the bot from its own records -----
    def explain_facts(self, about=None, question: str = "") -> str:
        """The bot's current facts as compact JSON for the explainer. Nothing secret (no keys, no account number)."""
        st = self.state()
        cut = lambda x, n=300: (str(x)[:n] if x is not None else None)
        acct = st.get("account") or {}
        prof = S.PROFILES.get(self.settings.get("strategy"), {})
        facts = {
            "now_central": datetime.now(bot.TZ).strftime("%a %b %d %Y, %I:%M %p"),
            "broker": self.bname if self.broker else None,
            "money": "REAL money" if self.is_real else "practice (paper) money",
            "bot_running": st.get("running"), "mode": "Watch only (no orders)" if self.settings.get("watch_only") else "Places trades",
            "last_check": st.get("last_check"), "next_check": st.get("next_check"),
            "market_open": (st.get("clock") or {}).get("is_open"),
            "trading_style": {"name": prof.get("name"), "how": prof.get("steps")},
            "rules": {
                "risk_per_trade_pct": C.RISK_PER_TRADE_PCT, "safety_stop": f"{C.STOP_ATR_MULTIPLE} x the stock's average daily move (ATR) below the buy price",
                "profit_target": f"{C.REWARD_MULTIPLE} x the risk above the buy price",
                "buys_only_between_central": f"{C.NO_ENTRY_BEFORE} and {C.NO_ENTRY_AFTER}",
                "max_positions": C.MAX_OPEN_POSITIONS, "max_buys_per_day": C.MAX_NEW_ENTRIES_PER_DAY,
                "max_total_risk_pct": C.MAX_TOTAL_RISK_PCT, "max_per_industry": C.MAX_PER_SECTOR,
                "pause_after_daily_loss_pct": C.DAILY_LOSS_LIMIT_PCT,
                "max_position_pct": C.MAX_POSITION_PCT,
                "market_weather_rule": "No new buys while the S&P 500 (SPY) is below its 200-day average",
                "lock_in_gains": "Once a stock rises by as much as it risked, its safety stop moves up to the price paid" if self.settings.get("lock_gains") else "off",
                "skip_stocks_with_earnings_soon": bool(self.settings.get("auto_earnings")),
                "ai_reviewer": self.settings.get("ai_mode", "off"),
            },
            "account": {k: acct.get(k) for k in ("equity", "cash", "last_equity", "buying_power")},
            "today": st.get("summary"), "periods": st.get("periods"),
            "market_weather": {k: (st.get("weather") or {}).get(k) for k in ("title", "text", "level")} if st.get("weather") else None,
            "owned": [{k: p.get(k) for k in ("symbol", "qty", "avg_entry", "price", "unrealized_pl", "pl_pct", "stop", "target", "yours")}
                      for p in st.get("positions") or []],
            "waiting_buy_orders": st.get("waiting"),
            "finished_trades_90_days": [{k: t.get(k) for k in ("symbol", "shares", "entry", "exit", "pl", "pl_pct", "reason", "opened", "closed", "days_held", "even")}
                                        for t in (st.get("finished") or [])[:20]],
            "score": st.get("score"), "report_card": cut((st.get("report") or {}).get("text"), 600) if st.get("report") else None,
            "earnings_soon": {s: {"date": e.get("date"), "skip": e.get("skip")} for s, e in (st.get("earnings") or {}).items()},
            "recent_activity": [{"time": a.get("time"), "what": cut(a.get("title"), 200), "detail": cut(a.get("detail"), 300)}
                                for a in (st.get("activity") or [])[:25]],
            "ai_reviews": [{k: r.get(k) for k in ("time", "symbol", "verdict", "reason")} for r in self.ai_reviews[-6:]],
            "problems": [i.get("text") for i in ((st.get("health") or {}).get("items") or [])][:8],
        }
        sym = str((about or {}).get("symbol") or "").upper()
        if sym and re.fullmatch(r"[A-Z][A-Z0-9.]{0,9}", sym) and self.broker:
            try:
                orders = [o for o in self.trades_data()["orders"] if o.symbol == sym][:25]
                facts["about"] = {"kind": (about or {}).get("kind"), "symbol": sym, "trade_id": (about or {}).get("id"),
                                  "orders_for_this_stock_newest_first": [{
                                      "side": o.side, "type": o.type, "status": o.status, "qty": o.qty, "filled_qty": o.filled_qty,
                                      "limit": o.limit_price, "stop": o.stop_price, "filled_price": o.filled_avg_price,
                                      "submitted": o.submitted_at.isoformat() if o.submitted_at else None,
                                      "filled": o.filled_at.isoformat() if o.filled_at else None} for o in orders],
                                  "note": cut(self.notes.get(f"open:{sym}") or self.notes.get(f"trade:{(about or {}).get('id')}"))}
                now = datetime.now(timezone.utc)
                bars = self.broker.daily_bars([sym], now - timedelta(days=45), now - timedelta(minutes=16)).get(sym) or []
                facts["about"]["daily_closes_last_20"] = [[b["t"].astimezone(bot.NY).date().isoformat(), round(b["close"], 2)] for b in bars[-20:]]
            except Exception as ex:
                log.info("Explainer: couldn't add details for %s: %s", sym, ex)
        if self.broker and question:
            asked = [t for t in self.tickers_in(question) if t != sym]
            if asked:
                facts["stocks_asked_about"] = []
                for t in asked:
                    try:
                        facts["stocks_asked_about"].append(self._cached("askstock:" + t, 300, lambda t=t: self.stock_facts(t)))
                    except Exception as ex:
                        log.info("Explainer: couldn't look up %s: %s", t, ex)
        return json.dumps(facts, default=str, separators=(",", ":"))[:60000]

    TICKER_WORDS = {"I", "A", "AM", "PM", "OK", "US", "USA", "AI", "ETF", "IPO", "CEO", "API", "ATR", "SMA", "EPS", "PE",
                    "THE", "AND", "OR", "IS", "IT", "MY", "ME", "TO", "IN", "ON", "AT", "OF", "DO", "BE", "SO", "IF", "NO",
                    "YES", "BUY", "SELL", "WHY", "HOW", "WHAT", "NYSE", "LOL", "FYI", "ASAP", "S", "P", "Q", "UTC", "CT", "ET"}

    def tickers_in(self, text: str) -> list[str]:
        """Stock symbols the person mentioned: $TUSK, TUSK, or a known symbol in any case."""
        text = str(text or "")
        found = [m.upper() for m in re.findall(r"\$([A-Za-z]{1,5}(?:\.[A-Za-z])?)\b", text)]
        found += [m for m in re.findall(r"\b([A-Z]{1,5}(?:\.[A-Z])?)\b", text) if m not in self.TICKER_WORDS]
        known = set(C.WATCHLIST) | {p.get("symbol") for p in (self._cache.get("live", (0, {}))[1] or {}).get("positions", [])}
        found += [w.upper() for w in re.findall(r"\b([A-Za-z]{2,5})\b", text) if w.upper() in known and w.upper() not in self.TICKER_WORDS]
        out = []
        for t in found:
            if t not in out:
                out.append(t)
        return out[:3]

    def stock_facts(self, sym: str) -> dict:
        """What the explainer needs to talk about any stock: trend, moves, earnings, news, and the bot's own rules check."""
        b = self.broker
        f = {"symbol": sym, "on_bot_watchlist": sym in C.WATCHLIST, "industry": sector(sym) or None,
             "about": (DESCRIPTIONS.get(sym) or "")[:400] or None}
        try:
            a = b.asset(sym)
            f["name"], f["exchange"], f["tradable"] = a.get("name"), a.get("exchange"), a.get("tradable")
        except Exception as ex:
            return {"symbol": sym, "found": False, "note": f"No stock with the symbol {sym} was found ({str(ex)[:80]})."}
        now = datetime.now(timezone.utc)
        try:
            bars = b.daily_bars([sym], now - timedelta(days=430), now - timedelta(minutes=16)).get(sym) or []
        except Exception:
            bars = []
        today = now.astimezone(bot.NY).date()
        done = [x for x in bars if x["t"].astimezone(bot.NY).date() < today]
        price = None
        try:
            price = b.latest_prices([sym]).get(sym)
        except Exception:
            pass
        price = price or (bars[-1]["close"] if bars else None)
        f["price"] = round(price, 2) if price else None
        if done:
            rows = S.add_indicators(done)
            last = rows[-1]
            r = lambda v: round(v, 2) if v is not None else None
            f.update({"previous_close": r(last["close"]), "avg_50_day": r(last["sma_mid"]), "avg_200_day": r(last["sma_long"]),
                      "typical_daily_move_atr": r(last["atr"]),
                      "typical_daily_move_pct": r(last["atr"] / last["close"] * 100) if last["atr"] else None,
                      "change_3_months_pct": r(last["ret_63"] * 100) if last["ret_63"] is not None else None,
                      "high_52_weeks": r(max(x["high"] for x in done[-252:])), "low_52_weeks": r(min(x["low"] for x in done[-252:])),
                      "avg_daily_dollar_volume": round(sum(x["close"] * x.get("volume", 0) for x in done[-20:]) / min(20, len(done))),
                      "closes_last_10_days": [[x["t"].astimezone(bot.NY).date().isoformat(), r(x["close"])] for x in done[-10:]]})
            if price:
                try:
                    setup, why = S.evaluate(sym, done, price)
                    check = {"bot_would_buy_on_its_rules": bool(setup), "reason": why if not setup else setup.reason}
                    if setup:
                        check.update(entry=setup.entry, safety_stop=round(setup.stop, 2), target=round(setup.target, 2))
                    try:
                        spy = self._cached("spy_bars_ai", 1800, lambda: b.daily_bars([C.MARKET_FILTER_SYMBOL], now - timedelta(days=430), now - timedelta(minutes=16)).get(C.MARKET_FILTER_SYMBOL) or [])
                        sp = b.latest_prices([C.MARKET_FILTER_SYMBOL]).get(C.MARKET_FILTER_SYMBOL) or (spy[-1]["close"] if spy else 0)
                        ok, mwhy = S.market_ok([x for x in spy if x["t"].astimezone(bot.NY).date() < today], sp)
                        check["market_weather_allows_buying"], check["market_weather"] = ok, mwhy
                    except Exception:
                        pass
                    check["trading_style"] = S.profile().get("name")
                    if not f["on_bot_watchlist"]:
                        check["note"] = "Not on the bot's watchlist, so the bot won't look at it unless it's added in Settings."
                    f["rules_check"] = check
                except Exception as ex:
                    f["rules_check"] = {"note": f"couldn't run the rules check: {ex}"}
        ear = (self.earnings.get("by_symbol") or {}).get(sym)
        f["next_earnings"] = ear.get("date") if ear else "not in the bot's earnings calendar (it only tracks its own stocks)"
        try:
            f["news"] = [{"date": str(n.get("time", ""))[:10], "headline": n.get("headline", "")[:200]} for n in b.news(sym, 5)]
        except Exception:
            f["news"] = []
        return f

    def ask_ai(self, question: str, about=None, history=None) -> dict:
        key = os.getenv("ANTHROPIC_API_KEY", "").strip()
        if not key:
            raise ValueError("Add your Anthropic key in Settings → AI reviewer first.")
        q = str(question or "").strip()
        if not q:
            raise ValueError("Type a question first.")
        res = AI.explain(key, q, self.explain_facts(about, q), history if isinstance(history, list) else [])
        log.info("Explainer answered a question (%s tokens)", res.get("tokens"))
        return {"answer": res["answer"]}

    # ---- big chart (opens in its own tab) ----------------------------------
    CHART_TF = {"1D": None, "1H": ("1Hour", 45), "5M": ("5Min", 6)}

    def _intraday_source(self):
        b = self.broker
        if hasattr(b, "intraday_bars"):
            return b
        if hasattr(b, "backup") and b.backup():
            return b.backup()
        try:
            from broker import AlpacaBroker
            return AlpacaBroker(real=False)
        except Exception:
            raise ValueError("5-minute and 1-hour candles come from Alpaca's free data, and no Alpaca keys are set up. Daily candles work.") from None

    def chart_data(self, symbol: str, tf: str = "1D") -> dict:
        sym = str(symbol or "").strip().upper()
        if not re.fullmatch(r"[A-Z][A-Z0-9.]{0,9}", sym):
            raise ValueError("Type a stock symbol like AAPL.")
        if not self.broker:
            raise ValueError("Connect a broker first.")
        tf = tf if tf in self.CHART_TF else "1D"
        now = datetime.now(timezone.utc)

        def load():
            if hasattr(self.broker, "chart_bars"):
                return self.broker.chart_bars(sym, tf)
            if tf == "1D":
                return self.broker.daily_bars([sym], now - timedelta(days=560), now - timedelta(minutes=16)).get(sym) or []
            frame, days = self.CHART_TF[tf]
            return self._intraday_source().intraday_bars(sym, frame, now - timedelta(days=days), now)
        bars = self._cached(f"chart:{sym}:{tf}", 50, load)
        if not bars:
            raise ValueError(f"No prices found for {sym}. Check the symbol.")
        closes = [b["close"] for b in bars]

        def avg(n):
            out, run = [], 0.0
            for i, c in enumerate(closes):
                run += c
                if i >= n:
                    run -= closes[i - n]
                out.append(round(run / n, 4) if i >= n - 1 else None)
            return out
        show = {"1D": 180, "1H": 210, "5M": 234}[tf]
        ma50, ma200 = (avg(50), avg(200)) if tf == "1D" else (avg(20), [None] * len(closes))
        rows = [{"t": b["t"].isoformat(), "o": round(b["open"], 4), "h": round(b["high"], 4), "l": round(b["low"], 4),
                 "c": round(b["close"], 4), "v": b.get("volume", 0), "a": ma50[i], "b": ma200[i]}
                for i, b in enumerate(bars)][-show:]
        first = datetime.fromisoformat(rows[0]["t"])
        marks = []
        try:
            for o in self.trades_data()["orders"]:
                if o.symbol == sym and o.filled_qty > 0 and o.filled_at and o.filled_avg_price and o.filled_at >= first:
                    marks.append({"t": o.filled_at.isoformat(), "side": o.side, "price": round(o.filled_avg_price, 2),
                                  "qty": o.filled_qty, "why": F.EXIT_REASONS.get(o.type, "Sold") if o.side == "sell" else "Bot bought"})
        except Exception as ex:
            log.info("Chart: no trade marks for %s: %s", sym, ex)
        pos = None
        try:
            p = next((p for p in self._cached("live", 15, self.live_data)["positions"] if p["symbol"] == sym), None)
            if p:
                pos = {"qty": p["qty"], "entry": p["avg_entry"], "stop": p.get("stop"), "target": p.get("target")}
        except Exception:
            pass
        try:
            name = self._cached("asset:" + sym, 3600, lambda: self.broker.asset(sym))["name"]
        except Exception:
            name = sym
        last = rows[-1]["c"]
        try:
            last = self.broker.latest_prices([sym]).get(sym) or last
        except Exception:
            pass
        prev = None
        if tf == "1D" and len(rows) > 1:
            today = now.astimezone(bot.NY).date()
            done = [r for r in rows if datetime.fromisoformat(r["t"]).astimezone(bot.NY).date() < today]
            prev = done[-1]["c"] if done else rows[-2]["c"]
        picks = []
        try:
            picks = [p["symbol"] for p in self._cached("live", 15, self.live_data)["positions"]]
        except Exception:
            pass
        return {"symbol": sym, "name": name, "tf": tf, "bars": rows, "marks": marks, "position": pos,
                "last": last, "prev_close": prev, "avg_labels": ["50-day average", "200-day average"] if tf == "1D" else ["20-candle average", None],
                "picks": {"owned": picks, "watchlist": list(C.WATCHLIST)[:60]},
                "market_open": bool((self._cached("live", 15, self.live_data).get("clock") or {}).get("is_open")) if self.broker else False}

    # ---- watching for sales and missing stops between checks -------------
    def _monitor(self):
        while True:
            now = time.time()
            if now - self._last_tick > 300:   # this loop runs every minute, so a long gap means the PC slept
                self.sleep_gaps.append((self._last_tick, now))
                log.info("The computer seems to have been asleep for %.0f minutes", (now - self._last_tick) / 60)
            self._last_tick = now
            if self.broker:
                if now - self._earnings_at > 6 * 3600:
                    self._earnings_at = now
                    self.refresh_earnings()
                    self.refresh_calendar()
                self.refresh_weather()
                self.refresh_expectation()
                try:
                    self._watch_once()
                    self._fail_streak = 0
                except Exception as e:
                    self._fail_streak += 1
                    log.warning("Monitor: %s", e)
            try:
                self._watchdog()
                self._daily_jobs()
            except Exception as e:
                log.warning("Watchdog: %s", e)
            time.sleep(60)

    def _watch_once(self):
        trades = self.trades_data(force=True)["finished"]
        ids = {t["id"] for t in trades}
        if self._seen_sales is None:      # first look: remember, don't announce old sales
            self._seen_sales = ids
        else:
            for t in reversed(trades):
                if t["id"] in self._seen_sales:
                    continue
                self._seen_sales.add(t["id"])
                if f"open:{t['symbol']}" in self.notes and f"trade:{t['id']}" not in self.notes:
                    self.notes[f"trade:{t['id']}"] = self.notes.pop(f"open:{t['symbol']}")
                    self.save_notes()
                won = t["pl"] > 0
                title = f"Sold {t['symbol']}: {t['reason'].lower()}, {'+' if won else '-'}${abs(t['pl']):,.0f}"
                detail = (f"Sold {t['shares']:.0f} shares at ${t['exit']:,.2f} (bought at ${t['entry']:,.2f}). "
                          + ("Nice: the plan worked." if won else "The safety stop did its job and kept the loss small."))
                self.add("sell-win" if won else "sell-loss", title, detail, t["symbol"])
                self.event("sell", title, detail, t["symbol"])
        live = self._cached("live", 15, self.live_data)
        for sym in live["risk"]["unprotected"]:
            if sym not in self._alarmed:
                self._alarmed.add(sym)
                self.event("alarm", f"{sym} has no safety stop", "Open the dashboard and press Add safety stop.", sym)
        self._alarmed &= set(live["risk"]["unprotected"])
        if live["clock"].get("is_open"):
            self._saw_open = datetime.now(bot.TZ).date()
            if self.settings.get("lock_gains") and self.running:
                self._lock_gains(live)
        self._maybe_send_summary(live)

    # ---- lock in gains ---------------------------------------------------------
    def _lock_gains(self, live):
        orders = self.broker.orders("open")
        for p in live["positions"]:
            sym = p["symbol"]
            if p.get("yours"):
                continue    # real money: not one of the bot's stocks
            stops = [o for o in orders if o.symbol == sym and o.side == "sell" and o.stop_price]
            if p["qty"] <= 0 or not stops:
                continue
            st = max(stops, key=lambda o: o.stop_price)
            entry = p["avg_entry"]
            risk = entry - st.stop_price
            if risk <= 0 or p["price"] < entry + risk or st.id in self._lock_tried:
                continue
            new_stop = math.ceil(entry * 100) / 100
            if new_stop >= p["price"] - 0.01:
                continue
            self._lock_tried.add(st.id)
            try:
                self.broker.replace_stop(st.id, new_stop)
            except Exception as ex:
                self.add("warn", f"Couldn't move {sym}'s safety stop up", f"{self.bname} said: {ex}. The original stop is still in place.", sym)
                continue
            if not isinstance(self.broker, DemoBroker):
                bot.write_trade_log({"time_central": datetime.now(bot.TZ).strftime("%Y-%m-%d %H:%M"), "action": "MOVE stop up (lock in gains)",
                                     "symbol": sym, "shares": int(p["qty"]), "stop": f"{new_stop:.2f}",
                                     "reason": f"price {p['price']:.2f} rose {risk:.2f} above the purchase price {entry:.2f}"})
            title = f"Locked in {sym}: safety stop moved up to ${new_stop:,.2f}"
            detail = (f"{sym} rose ${risk:,.2f} a share above what you paid, as much as it risked. Its safety stop is now at the purchase "
                      "price, so this trade can no longer lose money (unless the price jumps down overnight).")
            self.add("start", title, detail, sym)
            self.event("lock", title, "This trade can no longer turn into a loss.", sym)
            self.invalidate()

    # ---- summaries ------------------------------------------------------------
    def period_summary(self, out, td) -> dict:
        acct, hist = out["account"], out.get("history") or []
        today = datetime.now(bot.TZ).date()
        monday = today - timedelta(days=today.weekday())
        spy = out.get("spy") or {}
        closes, spy_now = spy.get("closes") or {}, spy.get("now")

        first_day = datetime.fromtimestamp(hist[0]["t"], bot.NY).date() if hist else None

        def one(since: date, label: str):
            started = None
            if label != "today" and first_day and first_day > since:
                started, since = first_day, first_day      # account is newer than the period
            bought = sorted({o.symbol for o in td["orders"] if o.side == "buy" and o.filled_qty > 0 and o.filled_at
                             and o.filled_at.astimezone(bot.TZ).date() >= since})
            sold = [t for t in td.get("finished_year", td["finished"]) if datetime.fromisoformat(t["closed"]).astimezone(bot.TZ).date() >= since]
            base = acct["last_equity"]
            if label != "today":
                before = [h["equity"] for h in hist if datetime.fromtimestamp(h["t"], bot.NY).date() < since]
                base = before[-1] if before else (hist[0]["equity"] if hist else base)
            prev = [v for k, v in sorted(closes.items()) if k < since.isoformat()]
            return {
                "bought": bought,
                "sold": [{"symbol": t["symbol"], "pl": t["pl"], "reason": t["reason"]} for t in sold],
                "realized": round(sum(t["pl"] for t in sold), 2),
                "change": round(acct["equity"] - base, 2),
                "change_pct": round((acct["equity"] / base - 1) * 100, 2) if base else 0.0,
                "spy_pct": round((spy_now / prev[-1] - 1) * 100, 2) if (prev and spy_now) else None,
                "started": started.isoformat() if started else None,
            }
        return {"today": one(today, "today"), "week": one(monday, "week"),
                "month": one(today.replace(day=1), "month"), "year": one(date(today.year, 1, 1), "year")}

    def _maybe_send_summary(self, live):
        now = datetime.now(bot.TZ)
        if self._saw_open != now.date() or live["clock"].get("is_open") or now.hour < 15 or self._summary_sent == now.date():
            return
        self._summary_sent = now.date()
        st = self.state()
        per = st.get("periods")
        if not per:
            return

        def text(p, word):
            parts = [f"Account {'+' if p['change'] >= 0 else '-'}${abs(p['change']):,.0f} {word} ({p['change_pct']:+.2f}%)"]
            if p["spy_pct"] is not None:
                parts.append(f"S&P 500 {p['spy_pct']:+.2f}%")
            parts.append(("Bought " + ", ".join(p["bought"])) if p["bought"] else "No buys")
            parts.append(("Sold " + ", ".join(f"{x['symbol']} ({'+' if x['pl'] >= 0 else '-'}${abs(x['pl']):,.0f})" for x in p["sold"]))
                         if p["sold"] else "Nothing sold")
            return ". ".join(parts) + "."
        t = text(per["today"], "today")
        self.add("summary", "Market closed: today's summary", t)
        self.event("summary", "Today's summary", t)
        if now.weekday() == 4:
            w = text(per["week"], "this week")
            self.add("summary", "This week's summary", w)
            self.event("summary", "This week's summary", w)

    # ---- earnings dates ------------------------------------------------------------
    def refresh_earnings(self):
        if isinstance(self.broker, DemoBroker):
            d = date.today()
            self.earnings = {"by_symbol": {"MSFT": {"date": (d + timedelta(days=4)).isoformat(), "when": "after the market closes"},
                                           "COST": {"date": (d + timedelta(days=2)).isoformat(), "when": "after the market closes"}},
                             "fetched": datetime.now(timezone.utc).isoformat(), "error": None}
        else:
            syms = set(C.WATCHLIST)
            try:
                syms |= {p["symbol"] for p in self.broker.positions()}
            except Exception:
                pass
            try:
                found = F.fetch_earnings(sorted(syms), days=10)
                self.earnings = {"by_symbol": found, "fetched": datetime.now(timezone.utc).isoformat(), "error": None}
            except Exception as ex:
                log.warning("Couldn't get earnings dates: %s", ex)
                self.earnings.update(error=str(ex), fetched=datetime.now(timezone.utc).isoformat())
        self.apply_earnings()

    def apply_earnings(self):
        auto = {}
        if self.settings.get("auto_earnings"):
            today = date.today()
            for sym, info in self.earnings["by_symbol"].items():
                d = date.fromisoformat(info["date"])
                if 0 <= (d - today).days <= C.EARNINGS_SKIP_DAYS:
                    auto[sym] = f"{d:%b} {d.day}"
        C.EARNINGS_AUTO = auto

    # ---- selling ----------------------------------------------------------------
    def sell_preview(self, symbol: str) -> dict:
        pos = next((p for p in self.broker.positions() if p["symbol"] == symbol), None)
        if not pos:
            raise ValueError(f"You don't own {symbol}.")
        clock = self.broker.clock()
        try:
            price = self.broker.latest_prices([symbol]).get(symbol) or pos["price"]
        except Exception:
            price = pos["price"]
        qty = pos["qty"]
        return {"symbol": symbol, "qty": qty, "price": round(price, 2), "entry": round(pos["avg_entry"], 2),
                "value": round(qty * price, 2), "pl": round((price - pos["avg_entry"]) * qty, 2),
                "pl_pct": round((price / pos["avg_entry"] - 1) * 100, 2) if pos["avg_entry"] else 0,
                "market_open": clock["is_open"], "next_open": clock["next_open"].isoformat()}

    def sell_now(self, symbol: str) -> dict:
        plan = self.sell_preview(symbol)
        b = self.broker
        # the safety stop and target are holding the shares; cancel them first
        open_orders = [o for o in b.orders("open") if o.symbol == symbol]
        stop = next((o.stop_price for o in open_orders if o.side == "sell" and o.stop_price), None)
        target = next((o.limit_price for o in open_orders if o.side == "sell" and o.limit_price and not o.stop_price), None)
        for o in sorted(open_orders, key=lambda o: o.status == "held"):
            if o.symbol == symbol:
                try:
                    b.cancel(o.id)
                except Exception:
                    pass   # e.g. the other half of the pair was cancelled with it
        for _ in range(12):
            if not [o for o in b.orders("open") if o.symbol == symbol]:
                break
            time.sleep(0.7)
        try:
            order = b.close_position(symbol)
        except BrokerError:
            time.sleep(1.5)
            order = b.close_position(symbol)
        if not isinstance(b, DemoBroker):
            legs = " and ".join(x for x in (f"safety stop ${stop:,.2f}" if stop else "", f"target ${target:,.2f}" if target else "") if x)
            bot.write_trade_log({"time_central": datetime.now(bot.TZ).strftime("%Y-%m-%d %H:%M"), "action": "SELL now (you)",
                                 "symbol": symbol, "shares": int(plan["qty"]), "entry_limit": f"{plan['price']:.2f}",
                                 "stop": f"{stop:.2f}" if stop else "", "target": f"{target:.2f}" if target else "",
                                 "order_id": order.id, "reason": "you pressed Sell now in the dashboard"
                                 + (f"; its {legs} were cancelled first so the shares could be sold" if legs else "")})
        when = "now" if plan["market_open"] else "when the market opens"
        self.add("sell-win" if plan["pl"] >= 0 else "sell-loss", f"You sold {symbol}",
                 f"Selling all {plan['qty']:.0f} shares at the market price {when} "
                 f"(about ${plan['value']:,.0f}, {'+' if plan['pl'] >= 0 else '-'}${abs(plan['pl']):,.0f} vs what you paid). "
                 "Its safety stop and target were cancelled as part of the sale, so your broker's order list shows them as "
                 "\"canceled\" next to the sell.", symbol)
        self.invalidate()
        return plan

    def sell_all_preview(self) -> dict:
        ps = self.broker.positions()
        if self.is_real:
            mine = self.managed()
            ps = [p for p in ps if p["symbol"] in mine]
        clock = self.broker.clock()
        return {"count": len(ps), "symbols": [p["symbol"] for p in ps],
                "value": round(sum(p["market_value"] for p in ps), 2),
                "pl": round(sum(p["unrealized_pl"] for p in ps), 2),
                "market_open": clock["is_open"], "next_open": clock["next_open"].isoformat(), "running": self.running}

    def sell_all(self) -> dict:
        plan = self.sell_all_preview()
        if self.running:
            self.stop()   # so it doesn't buy right back
        self.approvals.clear()
        if self.is_real:   # only the bot's own stocks and orders; the rest of the account is left alone
            mine = set(plan["symbols"])
            for o in self.broker.orders("open"):
                if o.symbol in mine or bot.is_bot_order(o):
                    try:
                        self.broker.cancel(o.id)
                    except BrokerError:
                        pass
            time.sleep(1.5)
            for sym in plan["symbols"]:
                try:
                    self.broker.close_position(sym)
                except BrokerError as ex:
                    self.add("warn", f"Couldn't sell {sym}", f"{self.bname} said: {ex}", sym)
        else:
            self.broker.close_all()
        if not isinstance(self.broker, DemoBroker):
            bot.write_trade_log({"time_central": datetime.now(bot.TZ).strftime("%Y-%m-%d %H:%M"), "action": "SELL EVERYTHING (you)",
                                 "symbol": ", ".join(plan["symbols"]), "reason": "you pressed Sell everything in the dashboard"})
        self.add("warn", "You sold everything", f"Cancelled all orders and selling {plan['count']} stock(s) at the market price"
                 f"{'' if plan['market_open'] else ' when the market opens'}. The bot is stopped.")
        self.invalidate()
        return plan

    # ---- health ---------------------------------------------------------------------
    def health(self, out) -> dict:
        items = []

        def add(level, text, key=None):
            items.append({"level": level, "text": text, "key": key or text})
        if not self.broker:
            add("warn", "Not connected to a broker yet.")
        else:
            label = "real-money" if self.is_real else "practice"
            if out.get("error"):
                add("bad", f"{out['error']}. Check the internet connection.", "alpaca")
            else:
                add("ok", f"Connected to your {self.bname} {label} account.")
            if self.is_real and not self.settings.get("real_money_on"):
                add("warn", "This is a real-money account, but real money is turned off, so the bot won't trade. Turn it on in Settings.", "real_off")
            days = getattr(self.broker, "login_days_left", None)
            if days:
                try:
                    left = days()
                    if left <= 1.5:
                        add("bad" if left <= 0.2 else "warn",
                            f"Your {self.bname} sign-in ends in {max(left * 24, 0):.0f} hours. Sign in again from the Connect screen.", "relogin")
                except Exception:
                    pass
            if self.approvals:
                add("warn", f"{len(self.approvals)} buy{'s' if len(self.approvals) != 1 else ''} waiting for your OK.", "approvals")
            if out.get("other_bot"):
                add("bad", "Another bot is running on this computer, so this one can't trade.")
            unp = (out.get("risk") or {}).get("unprotected") or []
            if unp:
                add("bad", f"{', '.join(unp)} {'has' if len(unp) == 1 else 'have'} no safety stop. Use the red Add safety stop button.", "unprotected")
            elif out.get("positions"):
                add("ok", "Every stock you own has a safety stop.")
            if self.running:
                if (out.get("clock") or {}).get("is_open") and self.last_check:
                    age = (datetime.now(timezone.utc) - self.last_check).total_seconds() / 60
                    if age > C.RUN_EVERY_MIN * 2 + 5:
                        add("warn", f"It hasn't checked the market for {age:.0f} minutes.", "stale")
                    else:
                        add("ok", f"Checked the market {age:.0f} min ago.")
            else:
                add("info", "The bot is stopped. Press Start to let it watch the market.")
            recent = [g for g in self.sleep_gaps if time.time() - g[1] < 24 * 3600]
            if recent:
                a, z = recent[-1]
                f = lambda t: datetime.fromtimestamp(t, bot.TZ).strftime("%I:%M %p").lstrip("0")
                add("warn", f"The computer was asleep from {f(a)} to {f(z)}, so the bot couldn't check the market then.", f"sleep:{int(a)}")
            soon = []
            for p in out.get("positions") or []:
                info = self.earnings["by_symbol"].get(p["symbol"])
                if info and 0 <= (date.fromisoformat(info["date"]) - date.today()).days <= 7:
                    d = date.fromisoformat(info["date"])
                    soon.append(f"{p['symbol']} ({d:%a} {d:%b} {d.day})")
            if soon:
                add("warn", f"Earnings coming up for stocks you own: {', '.join(soon)}. The price can jump past the safety stop.", "earnings")
            if self.earnings.get("error") and self.settings.get("auto_earnings"):
                add("info", "Couldn't get earnings dates from Nasdaq, so only your own skip list is used.")
            if self.keep_awake.error:
                add("warn", "Couldn't keep the computer awake: " + self.keep_awake.error)
        level = "bad" if any(i["level"] == "bad" for i in items) else "warn" if any(i["level"] == "warn" for i in items) else "ok"
        order = {"bad": 0, "warn": 1, "info": 2, "ok": 3}
        return {"level": level, "items": sorted(items, key=lambda i: order[i["level"]]), "earlier": self._track_notices(items)}

    def _track_notices(self, items):
        """Remembers warnings for a day, so one that cleared up by itself can still be read."""
        now = time.time()
        live = {i["key"] for i in items if i["level"] in ("bad", "warn")}
        for i in items:
            if i["key"] in live:
                n = self.notices.setdefault(i["key"], {"first": now})
                n.update(level=i["level"], text=i["text"], last=now)
        self.notices = {k: v for k, v in self.notices.items() if now - v["last"] < 24 * 3600}
        if len(self.notices) > 30:
            self.notices = dict(sorted(self.notices.items(), key=lambda kv: kv[1]["last"])[-30:])
        dump = json.dumps(self.notices, sort_keys=True)
        if dump != self._notices_saved and (now - getattr(self, "_notices_t", 0) > 60 or len(dump) != len(self._notices_saved)):
            try:
                NOTICES_FILE.write_text(dump, encoding="utf-8")
                self._notices_saved, self._notices_t = dump, now
            except OSError:
                pass
        gone = [dict(v, key=k) for k, v in self.notices.items() if k not in live]
        return sorted(gone, key=lambda v: -v["last"])

    # ---- calendar, weather, expectations, journal -----------------------------
    def refresh_calendar(self):
        today = datetime.now(bot.TZ).date()
        try:
            rows = self.broker.calendar(today, today + timedelta(days=14))
            self.events_cal = F.market_events(rows, today, 10)
        except Exception as ex:
            log.warning("Couldn't read the market calendar: %s", ex)
            return
        C.EARLY_CLOSE_CUTOFF = {date.fromisoformat(e["date"]): e["cutoff_ct"] for e in self.events_cal if e["kind"] == "early"}

    def refresh_weather(self):
        def load():
            end = datetime.now(timezone.utc) - timedelta(minutes=16)
            bars = self.broker.daily_bars([C.MARKET_FILTER_SYMBOL], end - timedelta(days=420), end).get(C.MARKET_FILTER_SYMBOL) or []
            return F.market_weather(bars, S.profile()["kind"])
        try:
            self.weather = self._cached("weather:" + S.active, 1800, load)
        except Exception as ex:
            log.warning("Market weather: %s", ex)

    def compute_backtest(self, key, years):
        end = datetime.now(timezone.utc) - timedelta(minutes=20)
        trade_from = (end - timedelta(days=int(365.25 * years))).date()
        start = end - timedelta(days=int(365.25 * years) + 420)
        syms = sorted(set(S.universe(key)) | {C.MARKET_FILTER_SYMBOL})
        data = self.broker.daily_bars(syms, start, end)
        if C.MARKET_FILTER_SYMBOL not in data:
            raise RuntimeError("couldn't download S&P 500 prices")
        trades, curve = BT.run_backtest(data, 100_000.0, key, trade_from)
        res = BT.summarize(trades, curve, data[C.MARKET_FILTER_SYMBOL])
        if "error" in res:
            raise RuntimeError(res["error"])
        return res

    def refresh_expectation(self):
        """Once a day, a 3-year test of the active style, for the report card."""
        e = self.expectation or {}
        today = date.today().isoformat()
        if e.get("style") == S.active and e.get("day") == today and e.get("max_per_sector") == C.MAX_PER_SECTOR:
            return
        if time.time() - getattr(self, "_expect_tried", 0) < 3600:   # after a failure, wait an hour
            return
        self._expect_tried = time.time()
        try:
            r = self.compute_backtest(S.active, 3)
        except Exception as ex:
            log.warning("Report card expectation: %s", ex)
            return
        keep = ("per_year_pct", "win_rate", "trades_per_year", "worst_drop_pct", "spy_total_pct", "total_pct", "years")
        self.expectation = {"style": S.active, "day": today, "max_per_sector": C.MAX_PER_SECTOR, **{k: r.get(k) for k in keep}}
        try:
            EXPECT_FILE.write_text(json.dumps(self.expectation), encoding="utf-8")
        except OSError:
            pass

    def save_notes(self):
        JOURNAL_FILE.write_text(json.dumps(self.notes, indent=1), encoding="utf-8")

    def set_note(self, key, text):
        if not re.fullmatch(r"(trade:[\w-]+|open:[A-Z][A-Z.]{0,9})", key or ""):
            raise ValueError("Unknown note.")
        text = (text or "").strip()[:1000]
        if text:
            self.notes[key] = text
        else:
            self.notes.pop(key, None)
        self.save_notes()

    def report_card(self, out, td) -> dict | None:
        hist = [h for h in (out.get("history") or []) if h.get("equity")]
        if not hist:
            return None
        acct = out["account"]
        start_day = datetime.fromtimestamp(hist[0]["t"], bot.NY).date()
        days = (date.today() - start_day).days
        start_eq, now_eq = hist[0]["equity"], acct["equity"]
        ret = (now_eq / start_eq - 1) * 100
        spy = out.get("spy") or {}
        closes = spy.get("closes") or {}
        base = [v for k, v in sorted(closes.items()) if k <= start_day.isoformat()] or [v for k, v in sorted(closes.items())][:1]
        spy_ret = (spy["now"] / base[-1] - 1) * 100 if (base and spy.get("now")) else None
        trades = [t for t in td["finished"] if datetime.fromisoformat(t["closed"]).date() >= start_day]
        n = len(trades)
        wins = sum(1 for t in trades if t["pl"] > 0)
        win_rate = round(wins / n * 100) if n else None
        exp = self.expectation if (self.expectation or {}).get("style") == S.active else None
        card = {"days": days, "start": start_day.isoformat(), "return_pct": round(ret, 2), "spy_pct": None if spy_ret is None else round(spy_ret, 2),
                "trades": n, "wins": wins, "win_rate": win_rate, "expect": exp,
                "expected_trades": round(exp["trades_per_year"] * days / 365, 1) if exp and exp.get("trades_per_year") else None}
        if days < 30 or n < 5:
            card["verdict"], card["tone"] = "Too early to tell", "info"
            card["why"] = (f"It's been {days} day{'s' if days != 1 else ''} and {n} finished trade{'s' if n != 1 else ''}. "
                           "A fair verdict needs about a month and at least 5 finished trades. Until then, ups and downs are mostly luck.")
        else:
            behind = spy_ret is not None and ret < spy_ret - 6
            ahead = spy_ret is not None and ret > spy_ret + 3
            low_wins = exp and exp.get("win_rate") is not None and win_rate < exp["win_rate"] - 15
            good_wins = not exp or exp.get("win_rate") is None or win_rate >= exp["win_rate"] - 10
            if ahead and good_wins:
                card["verdict"], card["tone"] = "Doing better than expected", "good"
            elif behind or low_wins:
                card["verdict"], card["tone"] = "Doing worse than expected", "bad"
            elif good_wins:
                card["verdict"], card["tone"] = "On track", "good"
            else:
                card["verdict"], card["tone"] = "Mixed results", "info"
            bits = [f"The account is {ret:+.1f}% since {start_day:%b} {start_day.day}"]
            if spy_ret is not None:
                bits.append(f"the S&P 500 is {spy_ret:+.1f}%")
            if exp and exp.get("win_rate") is not None:
                bits.append(f"it won {win_rate}% of {n} trades vs about {exp['win_rate']}% in the 3-year test")
            card["why"] = "; ".join(bits) + "."
        return card

    # ---- your own watchlist ---------------------------------------------------
    def check_ticker(self, sym: str) -> dict:
        if not re.fullmatch(r"[A-Z][A-Z.]{0,9}", sym or ""):
            raise ValueError("Type a stock ticker, like NKE.")
        if sym in C.WATCHLIST:
            raise ValueError(f"{sym} is already on the list.")
        out = {"symbol": sym, "name": sym, "blocks": [], "warnings": [], "description": DESCRIPTIONS.get(sym),
               "sector": sector(sym)}
        try:
            a = self.broker.asset(sym)
            out["name"] = a["name"]
        except Exception:
            out["blocks"].append(f"{self.bname} doesn't recognize {sym}. Check the spelling.")
            out["ok"] = False
            return out
        if not a.get("tradable", True) or a.get("status", "active") != "active":
            out["blocks"].append(f"{self.bname} can't trade this ticker.")
        if a.get("exchange") == "OTC":
            out["blocks"].append("It's an over-the-counter stock: usually a tiny, thinly traded company. Too risky for the bot.")
        if a.get("class") not in (None, "", "us_equity"):
            out["blocks"].append("The bot only trades US stocks and funds.")
        now = datetime.now(timezone.utc)
        try:
            bars = self.broker.daily_bars([sym], now - timedelta(days=60), now - timedelta(minutes=16)).get(sym) or []
        except Exception:
            bars = []
        if len(bars) < 15:
            out["blocks"].append("Not enough recent price history.")
        else:
            price = bars[-1]["close"]
            dollar_vol = sum(b["close"] * b["volume"] for b in bars[-20:]) / len(bars[-20:])
            atr = S.add_indicators(bars)[-1]["atr"] or 0
            out.update(price=round(price, 2), dollar_volume=round(dollar_vol), atr_pct=round(atr / price * 100, 1))
            if price < 5:
                out["blocks"].append(f"It costs ${price:,.2f} a share: penny-stock territory, where prices jump wildly.")
            if dollar_vol < 20_000_000:
                out["blocks"].append(f"Only about ${dollar_vol / 1e6:,.1f} million trades a day. That's not much, so prices can jump and orders may fill at bad prices.")
            if out["atr_pct"] > 4:
                out["warnings"].append(f"Very jumpy: it moves about {out['atr_pct']}% on a normal day (big funds move about 1%). "
                                       "The bot will buy fewer shares, and safety stops will be hit more often.")
        if not out["sector"]:
            out["warnings"].append("Its industry isn't known to the bot, so the 'stocks per industry' limit won't apply to it.")
        out["ok"] = not out["blocks"]
        return out

    def watchlist_action(self, action: str, sym: str = "") -> dict:
        s = dict(self.settings)
        adds, removes = list(s.get("watchlist_add") or []), list(s.get("watchlist_remove") or [])
        if action == "add":
            info = self.check_ticker(sym)
            if not info["ok"]:
                raise ValueError(" ".join(info["blocks"]))
            if sym in removes:
                removes.remove(sym)
            elif sym not in DEFAULT_WATCHLIST:
                adds.append(sym)
            msg = f"Added {sym} to the watchlist"
        elif action == "remove":
            if sym in adds:
                adds.remove(sym)
            elif sym in DEFAULT_WATCHLIST and sym not in removes:
                removes.append(sym)
            msg = f"Removed {sym} from the watchlist"
        elif action == "reset":
            adds, removes, msg = [], [], "Watchlist reset to the original list"
        else:
            raise ValueError("Unknown action.")
        s["watchlist_add"], s["watchlist_remove"] = adds, removes
        self.settings = apply_settings(s)
        save_settings(self.settings)
        self.add("settings", msg, "Stocks you already own aren't affected." if action == "remove" else "")
        return {"ok": True, "watchlist": C.WATCHLIST}

    def trades_data(self, force=False):
        def load():
            now = datetime.now(timezone.utc)
            since = min(now - timedelta(days=90), datetime(now.year, 1, 1, tzinfo=timezone.utc) - timedelta(days=1))
            orders = self.broker.orders("all", after=since)
            finished = F.finished_trades(orders)   # whole year, for the "This year" summary
            cut = now - timedelta(days=90)
            recent = [t for t in finished if datetime.fromisoformat(t["closed"]) >= cut]
            today = datetime.now(bot.TZ).replace(hour=0, minute=0, second=0, microsecond=0)
            todays = [o for o in orders if o.submitted_at and o.submitted_at >= today]
            return {"finished": recent, "finished_year": finished, "score": F.scorecard(recent), "todays": todays, "orders": orders}
        if force:
            with self._cache_lock:
                self._cache.pop("trades", None)
        return self._cached("trades", 60, load)

    # ---- testing a style on past prices ------------------------------------
    def start_backtest(self, key: str, years: int) -> dict:
        if key not in S.PROFILES:
            raise ValueError("Unknown trading style.")
        if years not in (1, 3, 5):
            raise ValueError("Pick 1, 3 or 5 years.")
        if self.bt.get("status") == "running":
            raise ValueError("A test is already running. It usually takes under a minute.")
        hit = self._bt_cache.get((key, years))
        if hit and time.time() - hit[0] < 6 * 3600:
            self.bt = hit[1]
            return {"ok": True}
        self.bt = {"status": "running", "strategy": key, "years": years,
                   "started": datetime.now(timezone.utc).isoformat()}
        threading.Thread(target=self._run_backtest, args=(key, years), daemon=True).start()
        return {"ok": True}

    def _run_backtest(self, key, years):
        try:
            end = datetime.now(timezone.utc) - timedelta(minutes=20)
            trade_from = (end - timedelta(days=int(365.25 * years))).date()
            start = end - timedelta(days=int(365.25 * years) + 420)  # extra history to warm up the averages
            syms = sorted(set(S.universe(key)) | {C.MARKET_FILTER_SYMBOL})
            data = self.broker.daily_bars(syms, start, end)
            if C.MARKET_FILTER_SYMBOL not in data:
                raise RuntimeError("couldn't download S&P 500 prices")
            trades, curve = BT.run_backtest(data, 100_000.0, key, trade_from)
            res = BT.summarize(trades, curve, data[C.MARKET_FILTER_SYMBOL])
            if "error" in res:
                raise RuntimeError(res["error"])
            self.bt = {"status": "done", "strategy": key, "years": years, "result": res,
                       "finished": datetime.now(timezone.utc).isoformat()}
            self._bt_cache[(key, years)] = (time.time(), self.bt)
        except Exception as ex:
            log.error("Backtest failed: %s\n%s", ex, traceback.format_exc())
            self.bt = {"status": "error", "strategy": key, "years": years, "error": str(ex)}

    def spy_compare(self, history):
        """S&P 500 (SPY) prices over the account's life, for the comparison line."""
        if not history:
            return None
        start = datetime.fromtimestamp(history[0]["t"], timezone.utc) - timedelta(days=5)
        end = datetime.now(timezone.utc) - timedelta(minutes=16)
        bars = self.broker.daily_bars([C.MARKET_FILTER_SYMBOL], start, end).get(C.MARKET_FILTER_SYMBOL) or []
        closes = {x["t"].astimezone(bot.NY).date().isoformat(): x["close"] for x in bars}
        try:
            now = self.broker.latest_prices([C.MARKET_FILTER_SYMBOL]).get(C.MARKET_FILTER_SYMBOL)
        except Exception:
            now = None
        return {"closes": closes, "now": now}

    # ---- details about one stock ------------------------------------------
    def stock_info(self, symbol: str) -> dict:
        if not re.fullmatch(r"[A-Z][A-Z.]{0,9}", symbol or ""):
            raise ValueError("That doesn't look like a stock ticker.")
        return self._cached("stock:" + symbol, 120, lambda: self._stock_info(symbol))

    def _stock_info(self, symbol):
        b = self.broker
        info = {"symbol": symbol, "description": DESCRIPTIONS.get(symbol), "name": symbol, "sector": sector(symbol),
                "links": {"Yahoo Finance": f"https://finance.yahoo.com/quote/{symbol}",
                          "More news": f"https://finance.yahoo.com/quote/{symbol}/news"}}
        try:
            info["name"] = b.asset(symbol)["name"]
        except Exception:
            pass
        now = datetime.now(timezone.utc)
        try:
            bars = b.daily_bars([symbol], now - timedelta(days=100), now - timedelta(minutes=16)).get(symbol) or []
        except Exception:
            bars = []
        info["chart"] = [{"t": x["t"].isoformat(), "c": x["close"]} for x in bars[-63:]]
        try:
            price = b.latest_prices([symbol]).get(symbol)
        except Exception:
            price = None
        today = now.astimezone(bot.NY).date()
        done = [x for x in bars if x["t"].astimezone(bot.NY).date() < today]
        info["price"] = price or (bars[-1]["close"] if bars else None)
        info["prev_close"] = done[-1]["close"] if done else None
        try:
            info["news"] = b.news(symbol, 6)
        except Exception:
            info["news"] = []
        live = self._cached("live", 15, self.live_data)
        info["position"] = next((p for p in live["positions"] if p["symbol"] == symbol), None)
        info["waiting"] = next((w for w in live["waiting"] if w["symbol"] == symbol), None)
        buys = [r for r in read_trade_log(500) if r.get("symbol") == symbol and r.get("action", "").startswith("BUY")]
        info["why"] = buys[0]["reason"] if buys else None
        info["history"] = [t for t in self.trades_data()["finished"] if t["symbol"] == symbol][:10]
        return info

    # ---- fixing a position that has no safety stop ------------------------
    def protection_plan(self, symbol: str) -> dict:
        """Works out a safety stop (your ATR rule) and a profit target for shares
        that have no stop. Nothing is ordered here; the page shows this first."""
        b = self.broker
        pos = next((p for p in b.positions() if p["symbol"] == symbol), None)
        if not pos:
            raise ValueError(f"You don't own {symbol} any more.")
        if pos["qty"] <= 0:
            raise ValueError(f"{symbol} is a short position. Please fix it on {self.bname}'s website.")
        sells = [o for o in b.orders("open") if o.symbol == symbol and o.side == "sell"]
        if any(o.stop_price for o in sells):
            raise ValueError(f"{symbol} already has a safety stop. Nothing to fix.")
        now = datetime.now(timezone.utc).astimezone(bot.NY)
        end = now.replace(hour=0, minute=0, second=0, microsecond=0)
        bars = b.daily_bars([symbol], end - timedelta(days=60), end).get(symbol) or []
        ind = S.add_indicators(bars)
        atr = ind[-1]["atr"] if ind and ind[-1]["atr"] else None
        if not atr:
            raise ValueError(f"Couldn't get enough price history for {symbol}.")
        try:
            price = b.latest_prices([symbol]).get(symbol) or pos["price"]
        except Exception:
            price = pos["price"]
        entry = pos["avg_entry"]
        stop = math.floor((min(entry, price) - C.STOP_ATR_MULTIPLE * atr) * 100) / 100
        targets = [o.limit_price for o in sells if o.limit_price]
        target = min(targets) if targets else math.ceil((entry + C.REWARD_MULTIPLE * (entry - stop)) * 100) / 100
        if target <= price:
            target = math.ceil((price + C.REWARD_MULTIPLE * (price - stop)) * 100) / 100
        qty = int(pos["qty"])
        return {
            "symbol": symbol, "qty": qty, "price": round(price, 2), "entry": round(entry, 2),
            "atr": round(atr, 2), "stop": stop, "target": target,
            "stop_pct": (stop / price - 1) * 100, "target_pct": (target / price - 1) * 100,
            "loss_from_now": (price - stop) * qty, "loss_from_entry": (entry - stop) * qty,
            "replaces": [o.id for o in sells],
        }

    def protect(self, symbol: str) -> dict:
        plan = self.protection_plan(symbol)
        for oid in plan["replaces"]:  # an old take-profit order is holding the shares; swap it for stop + target
            self.broker.cancel(oid)
        if plan["replaces"]:
            time.sleep(1.5)
        order = self.broker.submit_protection(symbol, plan["qty"], plan["stop"], plan["target"])
        if not isinstance(self.broker, DemoBroker):
          bot.write_trade_log({
            "time_central": datetime.now(timezone.utc).astimezone(bot.TZ).strftime("%Y-%m-%d %H:%M"),
            "action": "ADD safety stop + target", "symbol": symbol, "shares": plan["qty"],
            "stop": f"{plan['stop']:.2f}", "target": f"{plan['target']:.2f}", "atr": f"{plan['atr']:.2f}",
            "order_id": order.id, "reason": "position had no safety stop; added from the dashboard",
        })
        self.add("start", f"{symbol} is protected again",
                 f"Safety stop ${plan['stop']:,.2f} and profit target ${plan['target']:,.2f} are now at {self.bname} for all {plan['qty']} shares.")
        self.invalidate()
        return plan

    # ---- data for the page ----------------------------------------------
    def invalidate(self):
        with self._cache_lock:
            self._cache.pop("live", None)

    def _cached(self, key, ttl, fn):
        with self._cache_lock:
            hit = self._cache.get(key)
            if hit and time.time() - hit[0] < ttl:
                return hit[1]
        val = fn()
        with self._cache_lock:
            self._cache[key] = (time.time(), val)
        return val

    def live_data(self):
        b = self.broker
        acct = b.account()
        clock = b.clock()
        positions = b.positions()
        orders = b.orders("open")
        stops, targets = {}, {}
        for o in orders:
            if o.side == "sell" and o.stop_price:
                stops[o.symbol] = max(stops.get(o.symbol, 0), o.stop_price)
            elif o.side == "sell" and o.limit_price:
                targets[o.symbol] = min(targets.get(o.symbol, 1e12), o.limit_price)
        mine = self.managed(orders) if self.is_real else None
        counted = [p for p in positions if mine is None or p["symbol"] in mine]
        risk, exposure, unprotected, _, _ = bot.portfolio_risk(counted, orders, acct["equity"])
        selling = {o.symbol for o in orders if o.side == "sell" and o.type == "market"}
        for p in positions:
            p["yours"] = mine is not None and p["symbol"] not in mine   # real money: yours, not the bot's
            p["selling"] = p["symbol"] in selling
            p["stop"] = stops.get(p["symbol"])
            p["target"] = targets.get(p["symbol"])
            p["pl_pct"] = (p["price"] / p["avg_entry"] - 1) * 100 if p["avg_entry"] else 0
        waiting = [
            {"symbol": o.symbol, "qty": o.qty, "limit": o.limit_price, "stop": stops.get(o.symbol),
             "target": targets.get(o.symbol), "submitted": o.submitted_at.isoformat() if o.submitted_at else None,
             "mine": bot.is_bot_order(o)}
            for o in orders if o.side == "buy"
        ]
        return {
            "account": acct,
            "clock": {k: v.isoformat() if hasattr(v, "isoformat") else v for k, v in clock.items()},
            "positions": positions,
            "waiting": waiting,
            "risk": {"dollars": risk, "pct": risk / acct["equity"] * 100 if acct["equity"] else 0,
                     "cap_pct": C.MAX_TOTAL_RISK_PCT, "exposure_pct": exposure / acct["equity"] * 100 if acct["equity"] else 0,
                     "unprotected": unprotected},
            "real": {"cap": C.REAL_MONEY_CAP, "used": round(exposure, 2), "daily_loss": C.REAL_DAILY_LOSS_DOLLARS,
                     "ask": C.ASK_BEFORE_BUY, "on": bool(self.settings.get("real_money_on"))} if self.is_real else None,
        }

    def state(self):
        out = {
            "connected": self.broker is not None,
            "oauth_available": oauth_available(),
            "broker": broker_info(self.broker),
            "brokers": BROKERS,
            "real_unlocked": real_money_unlocked(),
            "approvals": sorted(self.approvals.values(), key=lambda p: p["asked"]),
            "connecting": PENDING.get("public"),
            "other_bot": not isinstance(self.broker, DemoBroker) and not bot.has_trading_lock(),
            "demo": isinstance(self.broker, DemoBroker) if self.broker else False,
            "app_name": APP_NAME,
            "boot": BOOT_ID,
            "running": self.running,
            "checking": self.checking,
            "check_step": self.check_step,
            "last_scan": self.last_scan,
            "scan_list": S.universe(),
            "next_check": self.next_check.isoformat() if self.next_check else None,
            "last_check": self.last_check.isoformat() if self.last_check else None,
            "settings": self.settings,
            "limits": {k: {"min": v[1], "max": v[2]} for k, v in EDITABLE.items()},
            "rules": {"stop_atr": C.STOP_ATR_MULTIPLE, "reward": C.REWARD_MULTIPLE,
                      "entry_from": C.NO_ENTRY_BEFORE, "entry_until": C.NO_ENTRY_AFTER,
                      "max_total_risk": C.MAX_TOTAL_RISK_PCT, "watchlist_size": len(C.WATCHLIST)},
            "activity": list(self.activity)[:40],
            "profiles": {k: {kk: v[kk] for kk in ("name", "short", "steps", "universe")} for k, v in S.PROFILES.items()},
            "backtest_status": self.bt.get("status"),
            "trades": read_trade_log(),
            "error": None,
        }
        out["phone"] = {"on": self.settings.get("phone_on"), "topic": self.settings.get("phone_topic"),
                        "link": NOTIFY.subscribe_link(self.settings["phone_topic"]) if self.settings.get("phone_topic") else None,
                        "app_link": NOTIFY.app_link(self.settings["phone_topic"]) if self.settings.get("phone_topic") else None,
                        "kinds": self.settings.get("phone_kinds", []), "error": self.phone_error}
        out["ai"] = self.ai_state()
        out["computer"] = {
            "windows": F.IS_WINDOWS,
            "keep_awake_active": self.keep_awake.active,
            "keep_awake_error": self.keep_awake.error,
            "startup": startup_shortcut_exists(),
            "desktop": desktop_shortcut_exists(),
        }
        out["events"] = list(self.events)[-20:]
        if self.broker:
            try:
                out.update(self._cached("live", 15, self.live_data))
                out["history"] = self._cached("history", 600, lambda: self.broker.portfolio_history("1A"))
                try:
                    out["spy"] = self._cached("spy", 600, lambda: self.spy_compare(out["history"]))
                except Exception:
                    out["spy"] = None
                td = self.trades_data()
                out["finished"] = td["finished"][:40]
                out["score"] = td["score"]
                out["summary"] = F.daily_summary(out["account"], td["todays"], td["finished"], bot.TZ)
                out["periods"] = self.period_summary(out, td)
            except Exception as e:
                out["error"] = f"Could not reach {self.bname}: {e}"
        out["earnings"] = {s: {**i, "skip": s in C.EARNINGS_AUTO} for s, i in self.earnings["by_symbol"].items()}
        out["market_events"] = self.events_cal
        out["weather"] = self.weather
        out["notes"] = self.notes
        out["watchlist"] = {"list": [{"symbol": t, "sector": sector(t), "added": t in self.settings.get("watchlist_add", []),
                                      "name": DESCRIPTIONS.get(t, "")[:80]} for t in C.WATCHLIST],
                            "removed": self.settings.get("watchlist_remove", []), "default_count": len(DEFAULT_WATCHLIST)}
        out["sectors"] = {p["symbol"]: sector(p["symbol"]) for p in out.get("positions") or []}
        if self.broker and out.get("account") and "periods" in out:
            try:
                out["report"] = self.report_card(out, self.trades_data())
            except Exception as ex:
                log.warning("Report card: %s", ex)
        out["earnings_error"] = self.earnings.get("error")
        out["health"] = self.health(out)
        out["version"] = APP_VERSION
        out["boot"] = BOOT_ID
        return out


SCAN_REASONS = [  # (text in the bot's reason, short label, group)
    ("setup found", "Worth buying", "buy"),
    ("already held", "You own it", "own"),
    ("cooldown", "Sold recently", "wait"),
    ("blackout", "On your skip list", "wait"),
    ("earnings", "Earnings soon", "wait"),
    ("moved", "Moved too much today", "skip"),
    ("not in an uptrend", "Not rising lately", "skip"),
    ("no breakout", "No new high yet", "skip"),
    ("ran too far", "Already ran too far", "skip"),
    ("below the 50-day", "Fell too far", "skip"),
    ("no real dip", "No dip yet", "skip"),
    ("drop too large", "Falling hard", "skip"),
]


def scan_results(summary, when) -> dict:
    """One check, stock by stock, in plain English (for the live scan panel)."""
    rows = []
    for sym, why in (summary.get("skipped") or {}).items():
        label, group = "Not enough data", "skip"
        for key, lab, grp in SCAN_REASONS:
            if key in why:
                label, group = lab, grp
                break
        if sym in summary.get("placed", []):
            label, group = ("Would buy" if summary.get("dry_run") else "Bought"), "buy"
        rows.append({"symbol": sym, "label": label, "group": group})
    first = describe(summary)
    return {"time": when.isoformat(), "rows": rows, "halt": bool(summary.get("halt")),
            "headline": first[0][1] if first else "", "detail": first[0][2] if first else "", "placed": list(summary.get("placed", []))}


def describe(summary) -> list[tuple[str, str, str]]:
    """Turns one check into plain-English activity entries (newest first)."""
    items = []
    watch = summary.get("dry_run")
    for sym in summary.get("cancelled", []):
        items.append(("cancel", f"Cancelled the unfilled buy for {sym}",
                      f"It didn't fill within {C.CANCEL_UNFILLED_AFTER_MIN} minutes, so the price had moved away. That's normal; it won't chase.", sym))
    for r in summary.get("orders", []):
        verb = "Would buy" if watch else "Bought"
        items.append(("buy", f"{verb} {r['shares']} {r['symbol']} at ${float(r['entry_limit']):,.2f}",
                      f"Safety stop ${float(r['stop']):,.2f}, profit target ${float(r['target']):,.2f}. "
                      f"Most it can lose: ${float(r['dollars_at_risk']):,.0f} ({r['risk_pct_of_account']}% of the account). "
                      f"Why: {r['reason']}." + (" Watch-only mode, so nothing was actually ordered." if watch else ""), r["symbol"]))
    halt = summary.get("halt")
    if halt:
        h = halt.lower()
        if "market closed" in h:
            items.append(("idle", "Market is closed. The bot is resting", halt.replace("market closed, ", "").capitalize() + "."))
        elif "entry window" in h:
            items.append(("idle", "Outside buying hours. Watching only",
                          f"New buys happen between {C.NO_ENTRY_BEFORE} and {C.NO_ENTRY_AFTER} Central. Stops and targets stay active all day."))
        elif "daily loss" in h:
            items.append(("warn", "Paused new buys for the rest of today", "The account dropped past your daily loss limit. It starts fresh tomorrow."))
        elif "kill switch" in h:
            items.append(("warn", "Stopped by the kill switch", "Delete the STOP file, or press Start, to resume."))
        elif "market filter" in h:
            items.append(("idle", "The overall market is falling, so no new buys",
                          "The S&P 500 (the 500 biggest US companies) is lower than its average over the past 200 days. "
                          "Buying dips is riskier when the whole market is sliding, so the bot waits for calmer days. "
                          "It keeps watching the stocks you own."))
        elif "limit reached" in h:
            m = re.search(r"entries left today (-?\d+), open slots (-?\d+)", h)
            left, slots = (int(m.group(1)), int(m.group(2))) if m else (1, 0)
            if left <= 0:
                items.append(("idle", "Done buying for today",
                              f"It already made {C.MAX_NEW_ENTRIES_PER_DAY} purchases today, the most your settings allow. "
                              "It will look for new buys tomorrow, and keeps watching the stocks you own in the meantime. "
                              "You can change this number in ⚙ Settings."))
            else:
                items.append(("idle", "You own as many stocks as allowed",
                              f"You own (or are waiting to buy) {C.MAX_OPEN_POSITIONS} stocks, the most your settings allow. "
                              "When one of them is sold, the bot can buy another. You can change this number in ⚙ Settings."))
        elif "open risk" in h:
            items.append(("idle", "Not buying more right now, to stay safe",
                          f"If every safety stop were hit at the same time, you'd lose about {C.MAX_TOTAL_RISK_PCT:g}% of the account. "
                          "That's the most the bot allows at once. It will buy again after one of your stocks is sold."))
        else:
            items.append(("idle", "No new buys this time", halt))
    elif not summary.get("orders"):
        setups = summary.get("setups") or []
        n = len(summary.get("skipped") or {})
        skips = summary.get("sector_skips") or []
        if skips:
            sym, sec = skips[0]
            items.append(("idle", f"Found {sym}, but didn't buy it, to spread the risk",
                          f"You already own {C.MAX_PER_SECTOR} {sec} stocks, the most the bot buys from one industry. "
                          "If that industry has a bad day, they'd all fall together. You can change this limit in ⚙ Settings."))
        elif setups:
            items.append(("idle", f"Found {len(setups)} good-looking stock{'s' if len(setups) != 1 else ''}, but didn't buy",
                          f"{', '.join(setups)} looked good, but buying more would have put more money at risk than "
                          "your settings allow. It will try again at the next check."))
        else:
            items.append(("idle", f"Checked {n} stocks. Nothing worth buying right now",
                          S.profile()["nothing"] + " Waiting is often the smart move."))
    return [i if len(i) == 4 else (*i, None) for i in items]


def read_trade_log(limit=60):
    try:
        with bot.TRADE_LOG.open(encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
    except FileNotFoundError:
        return []
    return rows[-limit:][::-1]


def launcher() -> Path:
    found = sorted(HERE.glob("Start*.bat"))
    return found[0] if found else HERE / f"Start {APP_NAME}.bat"


def _shortcut(folder):
    return folder / f"{APP_NAME}.lnk" if folder else None


def startup_shortcut_exists():
    p = _shortcut(F.startup_folder())
    return bool(p and p.exists())


def desktop_shortcut_exists():
    p = _shortcut(F.desktop_folder())
    return bool(p and p.exists())


def make_shortcut(folder, args=""):
    if not F.IS_WINDOWS or not folder:
        raise ValueError("Shortcuts only work on Windows.")
    path = _shortcut(folder)
    if path.exists():
        path.unlink()  # replace an older (possibly broken) shortcut
    how = F.create_shortcut(path, target=str(launcher()), args=args, workdir=str(HERE),
                            icon=str(HERE / "icon.ico"), description=f"Open {APP_NAME}", show=7)
    log.info("Shortcut %s made via %s", path, how)
    return path


def set_startup(enabled: bool):
    folder = F.startup_folder()
    if enabled:
        make_shortcut(folder, args="--no-browser")
    else:
        p = _shortcut(folder)
        if p and p.exists():
            p.unlink()


# ---------------------------------------------------------------------------
# Demo broker (made-up data, for trying the page without Alpaca)
# ---------------------------------------------------------------------------
class DemoBroker:
    key, name, is_real, beta = "demo", "Demo", False, False

    def __init__(self, alarm=False):
        self.alarm = alarm
        from broker import Order
        import random
        self.Order = Order
        now = datetime.now(timezone.utc)
        self._orders = [
            Order("d1", "atrbot-MSFT-1", "MSFT", "sell", "stop", "new", 40, 0, None, 471.20, now - timedelta(days=2), None),
            Order("d2", "atrbot-MSFT-1", "MSFT", "sell", "limit", "new", 40, 0, 515.90, None, now - timedelta(days=2), None),
            Order("d3", "atrbot-XLV-1", "XLV", "sell", "stop", "new", 120, 0, None, 179.35, now - timedelta(days=1), None),
            Order("d4", "atrbot-XLV-1", "XLV", "sell", "limit", "new", 120, 0, 190.65, None, now - timedelta(days=1), None),
            Order("d5", "atrbot-COST-1", "COST", "buy", "limit", "new", 12, 0, 912.40, None, now - timedelta(minutes=20), None),
            Order("d6", "atrbot-COST-1", "COST", "sell", "stop", "held", 12, 0, None, 884.10, now - timedelta(minutes=20), None),
            Order("d7", "atrbot-COST-1", "COST", "sell", "limit", "held", 12, 0, 969.00, None, now - timedelta(minutes=20), None),
        ]
        def fill(i, sym, side, typ, qty, px, days_ago):
            t = now - timedelta(days=days_ago)
            return Order(i, "atrbot-demo", sym, side, typ, "filled", qty, qty, None, None, t, t, px)
        self._fills = [
            fill("f1", "AAPL", "buy", "limit", 60, 318.40, 30), fill("f2", "AAPL", "sell", "limit", 60, 333.10, 22),
            fill("f3", "NVDA", "buy", "limit", 100, 204.30, 29), fill("f4", "NVDA", "sell", "stop", 100, 194.62, 28),
            fill("f5", "JPM", "buy", "limit", 50, 342.88, 28), fill("f6", "JPM", "sell", "stop", 50, 334.51, 27),
            fill("f7", "XLF", "buy", "limit", 300, 55.10, 15), fill("f8", "XLF", "sell", "limit", 300, 57.62, 6),
            fill("f9", "KO", "buy", "limit", 250, 71.20, 9), fill("f10", "KO", "sell", "limit", 250, 73.95, 0.02),
            fill("f11", "MSFT", "buy", "limit", 40, 486.45, 2), fill("f12", "XLV", "buy", "limit", 120, 185.00, 1),
        ]
        rng = random.Random(4)
        e, self._hist = 98_613.0, []
        for i in range(63):
            e *= 1 + rng.gauss(0.0006, 0.004)
            self._hist.append({"t": int((now - timedelta(days=63 - i)).timestamp()), "equity": round(e, 2)})

    def clock(self):
        now = datetime.now(timezone.utc)
        return {"is_open": True, "now": now, "next_open": now + timedelta(hours=20), "next_close": now + timedelta(hours=4)}

    def account(self):
        return {"equity": 99_412.55, "last_equity": 99_180.10, "buying_power": 141_220.0, "cash": 57_604.55, "blocked": False, "number": "DEMO"}

    def positions(self):
        ps = [
            {"symbol": "MSFT", "qty": 40, "avg_entry": 486.45, "price": 494.10, "market_value": 19_764.0, "unrealized_pl": 306.0},
            {"symbol": "XLV", "qty": 120, "avg_entry": 185.00, "price": 183.70, "market_value": 22_044.0, "unrealized_pl": -156.0},
        ]
        if self.alarm:
            ps.append({"symbol": "WMT", "qty": 156, "avg_entry": 125.69, "price": 125.93, "market_value": 19_645.0, "unrealized_pl": 37.0})
        return ps

    def orders(self, status, after=None):
        if status == "open":
            return [o for o in self._orders if o.status in ("new", "held")]
        return self._fills + (self._orders if status == "all" else [])

    def calendar(self, start, end):
        rows, d = [], start
        while d <= end:
            if d.weekday() < 5 and not (d.month == 12 and d.day == 25):
                rows.append({"date": d.isoformat(), "open": "09:30", "close": "13:00" if (d.month == 12 and d.day == 24) else "16:00"})
            d += timedelta(days=1)
        if not any(r["date"].endswith("-12-24") for r in rows):   # outside December, show a sample half day
            for r in rows[3:4]:
                r["close"] = "13:00"
        return rows

    def asset(self, symbol):
        from companies import DESCRIPTIONS
        names = {"MSFT": "Microsoft Corporation Common Stock", "XLV": "Health Care Select Sector SPDR Fund",
                 "COST": "Costco Wholesale Corporation Common Stock", "WMT": "Walmart Inc. Common Stock"}
        return {"symbol": symbol, "name": names.get(symbol, symbol + " (demo)"), "exchange": "NASDAQ",
                "tradable": True, "status": "active", "class": "us_equity"}

    def news(self, symbol, limit=6):
        now = datetime.now(timezone.utc)
        return [{"headline": f"Demo headline {i + 1} about {symbol}", "summary": "Made-up news for demo mode.",
                 "url": f"https://finance.yahoo.com/quote/{symbol}/news", "source": "demo",
                 "time": (now - timedelta(hours=5 * i + 1)).isoformat()} for i in range(4)]

    def portfolio_history(self, period="3M"):
        return self._hist

    def daily_bars(self, symbols, start, end):
        if len(symbols) == 1 and symbols[0] in ("MSFT", "XLV", "COST", "WMT", "AAPL", "KO", "SPY") and not (self.alarm and symbols[0] == "WMT"):
            import random
            sym = symbols[0]
            base = {"MSFT": 470, "XLV": 180, "COST": 900, "WMT": 120, "AAPL": 320, "KO": 72, "SPY": 700}[sym]
            rng, c, bars = random.Random(sym), base, []
            n = 280 if sym == "SPY" else 66   # the market weather needs about a year of S&P 500 prices
            for i in range(n):
                c *= 1 + rng.gauss(0.0012, 0.011)
                bars.append({"t": end - timedelta(days=n - i), "open": c, "high": c * 1.01, "low": c * 0.99, "close": c, "volume": 1})
            last = {"MSFT": 494.10, "XLV": 183.70, "COST": 912.40, "WMT": 125.93, "AAPL": 330, "KO": 74, "SPY": 733.5}[sym]
            k = last / bars[-1]["close"]
            for x in bars:
                x["close"] *= k
            return {sym: bars}
        if len(symbols) > 1 and (end - start).days > 400:   # a backtest in demo mode: made-up prices
            import random
            out = {}
            for k, sym in enumerate(symbols):
                rng, c, rows, t = random.Random(sym), 50.0 + 7 * k, [], start
                while t < end:
                    if t.weekday() < 5:
                        o = c
                        c *= 1 + rng.gauss(0.0005 if sym != "SPY" else 0.0006, 0.012)
                        rows.append({"t": t, "open": o, "high": max(o, c) * 1.007, "low": min(o, c) * 0.993, "close": c, "volume": 1})
                    t += timedelta(days=1)
                out[sym] = rows
            return out
        if "WMT" in symbols and self.alarm:
            t0 = end - timedelta(days=40)
            return {"WMT": [{"t": t0 + timedelta(days=i), "open": 125.0, "high": 127.0, "low": 124.1, "close": 125.8, "volume": 1} for i in range(30)]}
        return {}

    def chart_bars(self, symbol, tf):
        """Made-up but realistic candles for the big chart in demo mode."""
        import random
        rng = random.Random(symbol + tf)
        last = {"MSFT": 494.10, "XLV": 183.70, "COST": 912.40, "WMT": 125.93, "AAPL": 330, "KO": 74, "SPY": 733.5}.get(symbol, 100.0)
        n, step = {"1D": 420, "1H": 210, "5M": 234}[tf], {"1D": timedelta(days=1), "1H": timedelta(hours=1), "5M": timedelta(minutes=5)}[tf]
        vol = {"1D": 0.012, "1H": 0.004, "5M": 0.0015}[tf]
        c, rows, t = 1.0, [], datetime.now(timezone.utc) - step * (n - 1)
        for _ in range(n):
            if tf == "1D" and t.weekday() >= 5:   # no trading on weekends
                t += step
                continue
            o = c * (1 + rng.gauss(0, vol / 4))
            c = o * (1 + rng.gauss(0.0004 if tf == "1D" else 0.0, vol))
            h, l = max(o, c) * (1 + abs(rng.gauss(0, vol / 2))), min(o, c) * (1 - abs(rng.gauss(0, vol / 2)))
            rows.append({"t": t, "open": o, "high": h, "low": l, "close": c, "volume": int(rng.uniform(2e5, 1e6))})
            t += step
        k = last / rows[-1]["close"]
        for r in rows:
            for f in ("open", "high", "low", "close"):
                r[f] *= k
        return rows

    def latest_prices(self, symbols):
        return {}

    def submit_bracket(self, *a):
        raise RuntimeError("demo mode")

    def close_position(self, symbol):
        now = datetime.now(timezone.utc)
        o = self.Order("sell-" + symbol, "x", symbol, "sell", "market", "new", 1, 0, None, None, now, None)
        self._orders.append(o)
        return o

    def close_all(self):
        syms = [p["symbol"] for p in self.positions()]
        self._orders = []
        for s in syms:
            self.close_position(s)
        return []

    def replace_stop(self, order_id, new_stop):
        for o in self._orders:
            if o.id == order_id:
                o.stop_price = new_stop
                return o
        raise RuntimeError("no such order")

    def submit_protection(self, symbol, qty, stop, target):
        now = datetime.now(timezone.utc)
        self._orders += [self.Order("ps", "atrbot-protect", symbol, "sell", "stop", "held", qty, 0, None, stop, now, None),
                         self.Order("pt", "atrbot-protect", symbol, "sell", "limit", "new", qty, 0, target, None, now, None)]
        return self._orders[-1]

    def cancel(self, oid):
        self._orders = [o for o in self._orders if o.id != oid]


# ---------------------------------------------------------------------------
# Web server
# ---------------------------------------------------------------------------
ENGINE: Engine | None = None
SERVER = None


# ---------------------------------------------------------------------------
# "Connect with Alpaca" (OAuth): sign in on Alpaca's site instead of copying keys
# ---------------------------------------------------------------------------
OAUTH_AUTHORIZE = "https://app.alpaca.markets/oauth/authorize"
OAUTH_TOKEN_URL = "https://api.alpaca.markets/oauth/token"
OAUTH_REDIRECT = f"http://localhost:{PORT}/oauth/callback"
_oauth_states: dict[str, float] = {}


def oauth_available() -> bool:
    return bool(getattr(C, "ALPACA_OAUTH_CLIENT_ID", "") and getattr(C, "ALPACA_OAUTH_CLIENT_SECRET", ""))


def oauth_start_url(env: str = "paper") -> str:
    state = secrets.token_urlsafe(24)
    now = time.time()
    for k in [k for k, t in _oauth_states.items() if now - t[0] > 900]:
        _oauth_states.pop(k, None)
    _oauth_states[state] = (now, env)
    return OAUTH_AUTHORIZE + "?" + urllib.parse.urlencode({
        "response_type": "code", "client_id": C.ALPACA_OAUTH_CLIENT_ID, "redirect_uri": OAUTH_REDIRECT,
        "state": state, "scope": "account:write trading data", "env": "live" if env == "live" else "paper"})


# ---------------------------------------------------------------------------
# Connecting a broker. Details go in .env, only on this computer.
# ---------------------------------------------------------------------------
REAL_CONFIRM = "REAL MONEY"
PENDING: dict = {}   # a sign-in that takes more than one step (Schwab, Webull, IBKR)


def broker_info(b) -> dict | None:
    if not b:
        return None
    if isinstance(b, DemoBroker):
        return {"key": "demo", "name": "Demo", "real": False, "beta": False, "number": "DEMO"}
    info = {"key": getattr(b, "key", "alpaca"), "name": getattr(b, "name", "Alpaca"), "real": bool(getattr(b, "is_real", False)),
            "beta": bool(getattr(b, "beta", False))}
    days = getattr(b, "login_days_left", None)
    if days:
        try:
            info["login_days_left"] = days()
        except Exception:
            pass
    return info


def build_broker(key: str, real: bool):
    """Creates a broker connection from what's in the environment right now."""
    if key == "alpaca":
        return AlpacaBroker(real=True) if real else AlpacaBroker()
    return make_broker(key, real)


def write_env(updates: dict, remove=()):
    """Changes a few lines of .env and keeps the rest (other brokers' details stay for switching back)."""
    keep = []
    if ENV_FILE.exists():
        try:
            import shutil
            shutil.copy2(ENV_FILE, ENV_FILE.with_name(".env.backup"))   # the previous details, just in case
        except OSError:
            pass
        for line in ENV_FILE.read_text(encoding="utf-8-sig").splitlines():
            k = line.split("=", 1)[0].strip()
            if "=" in line and (k in updates or k in remove):
                continue
            if line.strip():
                keep.append(line)
    keep += [f"{k}={v}" for k, v in updates.items() if v not in (None, "")]
    ENV_FILE.write_text("\n".join(keep) + "\n", encoding="utf-8")
    for k in remove:
        os.environ.pop(k, None)
    for k, v in updates.items():
        if v in (None, ""):
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


def check_real(mode: str, confirm: str | None):
    if mode != "real":
        return False
    if not real_money_unlocked():
        raise ValueError("Real-money trading isn't available in this copy of the app.")
    if (confirm or "").strip().upper() != REAL_CONFIRM:
        raise ValueError(f"To use real money, type {REAL_CONFIRM} in the box first.")
    return True


def activate(e, key: str, real: bool, updates: dict, remove=()) -> dict:
    """Proves the connection works, then saves it and switches the app over to it."""
    for k, v in updates.items():
        os.environ[k] = v
    for k in remove:
        os.environ.pop(k, None)
    b = build_broker(key, real)
    acct = b.account()            # proves it works before anything is saved
    if e.running and e.broker is not None and getattr(e.broker, "storage_key", lambda: None)() != getattr(b, "storage_key", lambda: None)():
        e.stop()
    write_env(dict(updates, BROKER=key, BROKER_MODE="real" if real else "practice"), remove)
    e.broker = b
    e.approvals.clear()
    with e._cache_lock:
        e._cache.clear()
    e._seen_sales, e._alarmed, e._managed = None, set(), (0.0, set())
    name = getattr(b, "name", "Alpaca")
    if real:
        e.settings["real_money_on"] = True
        e.settings["watch_only"] = True    # start carefully: watch first, then turn on trading yourself
        save_settings(e.settings)
        e.add("warn", f"Connected to your REAL-MONEY {name} account",
              f"Account value ${float(acct['equity']):,.0f}. The bot starts in Watch only. It may use at most "
              f"${C.REAL_MONEY_CAP:,.0f}, and it only ever touches stocks it buys itself.")
    else:
        e.add("start", f"Connected to your {name} practice account", "You're ready. Press Start when you'd like the bot to begin.")
    PENDING.clear()
    return acct


def save_credentials(e, token: str | None = None, key: str | None = None, secret: str | None = None, real: bool = False):
    """Alpaca: saves either a Connect-with-Alpaca token or a key pair, and uses it right away."""
    p = "ALPACA_LIVE_" if real else "ALPACA_"
    if token:
        updates, remove = {p + "OAUTH_TOKEN": token}, (p + "API_KEY", p + "SECRET_KEY")
    else:
        updates, remove = {p + "API_KEY": key, p + "SECRET_KEY": secret}, (p + "OAUTH_TOKEN",)
    return activate(e, "alpaca", real, updates, remove)


def connect_start(e, body: dict) -> dict:
    """Step one of connecting any broker. Returns {"ok": True} when done, or the next step."""
    key = str(body.get("broker", "alpaca")).lower()
    if key not in BROKERS:
        raise ValueError("Pick a broker from the list.")
    mode = "real" if body.get("mode") == "real" or key == "schwab" else "practice"
    real = check_real(mode, body.get("confirm"))
    f = lambda k: str(body.get(k) or "").strip()  # noqa: E731
    name = BROKERS[key]["name"]
    try:
        if key == "alpaca":
            k, sec = f("key"), f("secret")
            if not real and not k.startswith("PK"):
                raise ValueError("That isn't a paper key. Paper keys start with PK. Make sure Alpaca says 'Paper' at the top left.")
            if real and not k.startswith("AK"):
                raise ValueError("That isn't a real-money key. Real-money keys start with AK (practice keys start with PK).")
            if not sec:
                raise ValueError("Paste the secret key too.")
            acct = save_credentials(e, key=k, secret=sec, real=real)
            return {"ok": True, "equity": acct["equity"]}
        if key == "tradier":
            if not f("token"):
                raise ValueError("Paste your Tradier access token.")
            acct = activate(e, "tradier", real, {"TRADIER_TOKEN": f("token"), "TRADIER_ACCOUNT": f("account")})
            return {"ok": True, "equity": acct["equity"]}
        if key == "schwab":
            import broker_schwab as SW
            if not f("app_key") or not f("app_secret"):
                raise ValueError("Paste your Schwab app key and secret (from developer.schwab.com, Dashboard > Apps).")
            os.environ["SCHWAB_APP_KEY"], os.environ["SCHWAB_APP_SECRET"] = f("app_key"), f("app_secret")
            PENDING.clear()
            PENDING.update(broker="schwab", real=True, updates={"SCHWAB_APP_KEY": f("app_key"), "SCHWAB_APP_SECRET": f("app_secret"),
                                                                "SCHWAB_ACCOUNT": f("account")})
            PENDING["public"] = {"broker": "schwab", "step": "paste_url", "url": SW.login_url(f("app_key")),
                                 "callback": SW.callback_url()}
            return {"ok": False, **PENDING["public"]}
        if key == "webull":
            import broker_webull as WB
            if not f("app_key") or not f("app_secret"):
                raise ValueError("Paste your Webull App Key and App Secret.")
            os.environ["WEBULL_APP_KEY"], os.environ["WEBULL_APP_SECRET"] = f("app_key"), f("app_secret")
            WB.WebullClient(real, f("app_key"), f("app_secret")).create_token()
            PENDING.clear()
            PENDING.update(broker="webull", real=real, updates={"WEBULL_APP_KEY": f("app_key"), "WEBULL_APP_SECRET": f("app_secret"),
                                                                "WEBULL_ACCOUNT": f("account")})
            PENDING["public"] = {"broker": "webull", "step": "approve_in_app" if real else "check", "started": time.time()}
            if not real:   # sandbox tokens work right away
                return connect_check(e)
            return {"ok": False, **PENDING["public"]}
        if key == "ibkr":
            gw = f("gateway") or "https://localhost:5000"
            PENDING.clear()
            PENDING.update(broker="ibkr", real=real, updates={"IBKR_GATEWAY": gw, "IBKR_ACCOUNT": f("account")})
            PENDING["public"] = {"broker": "ibkr", "step": "gateway", "url": gw}
            return connect_check(e)
    except SetupError as ex:
        raise ValueError(str(ex)) from None
    except BrokerError as ex:
        raise ValueError(f"{name} didn't accept that ({str(ex).split(': ', 1)[-1]}).") from None
    raise ValueError("unknown broker")


def connect_finish(e, body: dict) -> dict:
    """Schwab: the address the person landed on after signing in."""
    if PENDING.get("broker") != "schwab":
        raise ValueError("Start again: choose Schwab and paste your app key and secret.")
    import broker_schwab as SW
    u = PENDING["updates"]
    try:
        SW.finish_login(u["SCHWAB_APP_KEY"], u["SCHWAB_APP_SECRET"], str(body.get("url", "")))
        acct = activate(e, "schwab", True, u)
    except (SetupError, ValueError) as ex:
        raise ValueError(str(ex)) from None
    except BrokerError as ex:
        raise ValueError(f"Schwab didn't finish the sign-in ({str(ex).split(': ', 1)[-1]}). Sign in again; the code only works for a minute or so.") from None
    return {"ok": True, "equity": acct["equity"]}


def connect_check(e) -> dict:
    """Webull and IBKR: has the person finished the step outside the app yet?"""
    key = PENDING.get("broker")
    if key not in ("webull", "ibkr"):
        raise ValueError("Nothing is waiting to connect.")
    real = PENDING["real"]
    if key == "ibkr":
        from broker_ibkr import IBKRBroker
        for k, v in PENDING["updates"].items():
            os.environ[k] = v
        st = IBKRBroker(real=real).status()
        if not st["running"]:
            return {"ok": False, **PENDING["public"], "status": "not_running"}
        if not st["authenticated"]:
            return {"ok": False, **PENDING["public"], "status": "sign_in"}
    try:
        acct = activate(e, key, real, PENDING["updates"])
    except SetupError as ex:
        if key == "webull" and time.time() - PENDING["public"].get("started", 0) > 330:
            PENDING.clear()
            raise ValueError("The Webull approval expired (it lasts 5 minutes). Start again.") from None
        return {"ok": False, **(PENDING.get("public") or {}), "status": "waiting", "detail": str(ex)}
    except BrokerError as ex:
        if key == "webull" and ex.status in (401, 403):
            return {"ok": False, **(PENDING.get("public") or {}), "status": "waiting"}
        raise ValueError(f"{BROKERS[key]['name']} said: {str(ex).split(': ', 1)[-1]}") from None
    return {"ok": True, "equity": acct["equity"]}


def set_real_money(e, body: dict) -> dict:
    """Turns real money on (after typing REAL MONEY) or off."""
    on = bool(body.get("on"))
    if on:
        check_real("real", body.get("confirm"))
    elif e.running and e.is_real:
        e.stop()
    e.settings["real_money_on"] = on
    save_settings(e.settings)
    e.approvals.clear()
    e.add("warn" if on else "settings", "Real money turned " + ("ON" if on else "off"),
          (f"The bot may use up to ${C.REAL_MONEY_CAP:,.0f}" + (", and asks you before each buy." if C.ASK_BEFORE_BUY else ".")) if on
          else "The bot won't trade a real-money account until you turn this back on.")
    return {"ok": True}


def oauth_finish(e, query: dict) -> tuple[bool, str]:
    """Handles Alpaca sending the person back after they click Allow (or Cancel)."""
    if query.get("error"):
        return False, "You didn't allow the connection on Alpaca's page. Nothing was changed. You can try again any time."
    state, code = query.get("state", ""), query.get("code", "")
    hit = _oauth_states.pop(state, None) if state else None
    if not hit or not code:
        return False, "This sign-in link has expired. Go back to the app and click Connect with Alpaca again."
    env = hit[1] if isinstance(hit, tuple) else "paper"
    body = urllib.parse.urlencode({"grant_type": "authorization_code", "code": code, "client_id": C.ALPACA_OAUTH_CLIENT_ID,
                                   "client_secret": C.ALPACA_OAUTH_CLIENT_SECRET, "redirect_uri": OAUTH_REDIRECT}).encode()
    try:
        req = urllib.request.Request(OAUTH_TOKEN_URL, data=body, method="POST",
                                     headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            token = json.loads(r.read()).get("access_token", "")
        if not token:
            raise ValueError("no access token came back")
    except Exception as ex:
        log.warning("Connect with Alpaca failed: %s", ex)
        return False, f"Alpaca didn't finish the connection ({ex}). Please try again."
    real = env == "live"
    try:
        acct = save_credentials(e, token=token, real=real)
    except Exception as ex:
        kind = "REAL-MONEY (live)" if real else "PAPER (practice)"
        return False, (f"Connected, but that account couldn't be reached as a {kind} account. "
                       f"On Alpaca's page, make sure you choose the right account. ({ex})")
    if real:
        return True, f"Your Alpaca REAL-MONEY account (${float(acct['equity']):,.0f}) is connected. The bot starts in Watch only."
    return True, f"Your Alpaca practice account (${float(acct['equity']):,.0f}) is connected."


def oauth_page(ok: bool, msg: str) -> bytes:
    home = f"http://127.0.0.1:{PORT}/"
    color, title = ("#17845a", "Connected!") if ok else ("#c23b2a", "Not connected")
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>{APP_NAME}</title>
<meta name="viewport" content="width=device-width,initial-scale=1">{'<meta http-equiv="refresh" content="3;url=' + home + '">' if ok else ''}
<style>body{{font:16px/1.6 "Segoe UI",system-ui,sans-serif;background:#f4f2ee;color:#1c2230;display:grid;place-items:center;min-height:90vh;margin:0}}
.c{{background:#fff;border-radius:16px;padding:32px 36px;max-width:440px;text-align:center;box-shadow:0 4px 16px rgba(28,34,48,.08)}}
h1{{color:{color};font-size:24px;margin:0 0 8px}}a{{display:inline-block;margin-top:16px;background:#17845a;color:#fff;padding:10px 18px;border-radius:10px;text-decoration:none;font-weight:600}}</style>
</head><body><div class="c"><h1>{title}</h1><p>{msg}</p>{'<p style="color:#6b7280;font-size:14px">Taking you back to the app…</p>' if ok else ''}<a href="{home}">Back to {APP_NAME}</a></div></body></html>""".encode()


def connect_broker():
    load_env(ENV_FILE)
    key, real = configured_broker()
    try:
        b = build_broker(key, real)
    except SetupError as e:
        return None, str(e)
    try:
        b.account()
    except SetupError as e:      # e.g. a Schwab sign-in that ran out: keep the broker so the page can say so
        return None, str(e)
    except Exception as e:
        return None, f"Could not connect to {getattr(b, 'name', 'the broker')}: {e}"
    return b, None


class QuietServer(ThreadingHTTPServer):
    daemon_threads = True


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # keep the console quiet
        pass

    def _host_ok(self):
        return self.headers.get("Host", "") in (f"127.0.0.1:{PORT}", f"localhost:{PORT}")

    def _send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, {"error": "forbidden"})
        if self.path in ("/", "/index.html"):
            html = (WEB / "index.html").read_text(encoding="utf-8").replace("__TOKEN__", TOKEN).replace("__APP_NAME__", APP_NAME)
            return self._send(200, html.encode(), "text/html; charset=utf-8")
        if self.path == "/qrcode.js":
            return self._send(200, (WEB / "qrcode.js").read_bytes(), "text/javascript; charset=utf-8")
        if self.path.split("#")[0] in ("/help", "/help.html"):
            return self._send(200, (WEB / "help.html").read_bytes(), "text/html; charset=utf-8")
        if self.path == "/api/state":
            return self._send(200, ENGINE.state())
        if self.path.split("?")[0] == "/oauth/start":
            if not oauth_available():
                return self._send(404, oauth_page(False, "Connect with Alpaca isn't set up in this copy. Paste your API keys instead."), "text/html; charset=utf-8")
            q = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).items()}
            env = "paper"
            if q.get("env") == "live":
                try:
                    check_real("real", q.get("confirm"))
                except ValueError as ex:
                    return self._send(400, oauth_page(False, str(ex)), "text/html; charset=utf-8")
                env = "live"
            self.send_response(302)
            self.send_header("Location", oauth_start_url(env))
            self.end_headers()
            return
        if self.path.startswith("/oauth/callback"):
            q = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).items()}
            ok, msg = oauth_finish(ENGINE, q)
            return self._send(200 if ok else 400, oauth_page(ok, msg), "text/html; charset=utf-8")
        if self.path.split("?")[0] in ("/chart", "/chart.html"):
            html = (WEB / "chart.html").read_text(encoding="utf-8").replace("__APP_NAME__", APP_NAME)
            return self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")
        if self.path.startswith("/api/chart?"):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            try:
                return self._send(200, ENGINE.chart_data((q.get("symbol") or [""])[0], (q.get("tf") or ["1D"])[0]))
            except Exception as e:
                return self._send(400, {"error": str(e)})
        if self.path.startswith("/api/stock?"):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            try:
                return self._send(200, ENGINE.stock_info((q.get("symbol") or [""])[0].upper()))
            except Exception as e:
                return self._send(400, {"error": str(e)})
        if self.path == "/api/backtest":
            return self._send(200, ENGINE.bt)
        if self.path in ("/api/export/finished.csv", "/api/export/orders.csv"):
            if self.path.endswith("finished.csv"):
                rows = [dict(t, note=ENGINE.notes.get(f"trade:{t['id']}", "")) for t in ENGINE.trades_data()["finished"]] if ENGINE.broker else []
                cols = ["closed", "symbol", "shares", "entry", "exit", "pl", "pl_pct", "reason", "days_held", "opened", "note"]
                name = "finished_trades.csv"
            else:
                rows = read_trade_log(100000)
                cols = bot.TRADE_FIELDS
                name = "orders_placed.csv"
            buf = io.StringIO()
            w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
            w.writeheader()
            w.writerows(rows)
            data = buf.getvalue().encode("utf-8-sig")   # the BOM makes Excel open it correctly
            self.send_response(200)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Disposition", f'attachment; filename="{name}"')
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if self.path == "/icon.ico":
            return self._send(200, (HERE / "icon.ico").read_bytes(), "image/x-icon")
        self._send(404, {"error": "not found"})

    def do_POST(self):
        if not self._host_ok() or self.headers.get("X-Token") != TOKEN:
            return self._send(403, {"error": "forbidden"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return self._send(400, {"error": "bad request"})
        try:
            result = self.route(self.path, body)
            ENGINE.invalidate()
            return self._send(200, result or {"ok": True})
        except Exception as e:
            return self._send(400, {"error": str(e)})

    def route(self, path, body):
        e = ENGINE
        if path == "/api/start":
            e.start()
        elif path == "/api/stop":
            e.stop()
        elif path == "/api/check":
            e.check_now()
        elif path == "/api/protect/preview":
            return e.protection_plan(str(body.get("symbol", "")).upper())
        elif path == "/api/protect":
            return e.protect(str(body.get("symbol", "")).upper())
        elif path == "/api/settings":
            s = dict(e.settings)
            for k in list(EDITABLE) + ["watch_only", "earnings_blackout", "keep_awake", "start_with_windows", "tour_done", "strategy", "auto_earnings", "lock_gains", "ai_mode",
                                       "real_cap", "real_daily_loss", "real_risk_pct", "ask_before_buy"]:
                if k in body:
                    s[k] = body[k]
            old = dict(e.settings)
            old_watch = e.settings["watch_only"]
            if s.get("start_with_windows") != old.get("start_with_windows"):
                set_startup(bool(s.get("start_with_windows")))
            e.settings = apply_settings(s)
            save_settings(e.settings)
            if e.settings["check_every_min"] != old.get("check_every_min") and e.running and e.next_check:
                e.next_check = min(e.next_check, datetime.now(timezone.utc) + timedelta(minutes=e.settings["check_every_min"]))
                e.wake_at = e.next_check
            if e.settings["keep_awake"] != old.get("keep_awake"):
                (e.keep_awake.on if (e.settings["keep_awake"] and e.running) else e.keep_awake.off)()
            if "auto_earnings" in body:
                e.apply_earnings()
            if "lock_gains" in body and e.settings["lock_gains"] != old.get("lock_gains"):
                e.add("settings", "Lock in gains turned " + ("on" if e.settings["lock_gains"] else "off"),
                      "Once a stock is up by as much as it risked, its safety stop moves up to the price you paid, "
                      "so a winner can't turn into a loser." if e.settings["lock_gains"] else "Safety stops stay where they were set.")
                return {"ok": True}
            if set(body) <= {"tour_done", "keep_awake", "start_with_windows", "auto_earnings"}:
                return {"ok": True}
            if old.get("strategy") != e.settings["strategy"]:
                prof = S.profile()
                e.add("settings", f"Trading style changed to {prof['name']}",
                      prof["short"] + " Stocks you already own keep their safety stops and targets.")
                return {"ok": True}
            if old_watch != e.settings["watch_only"]:
                trading = "Real-money trading" if e.is_real else "Practice trading"
                e.add("settings", "Switched to " + ("Watch only" if e.settings["watch_only"] else trading),
                      "Shows what it would buy, without buying." if e.settings["watch_only"] else
                      (f"It will now place REAL orders at {e.bname}" + (", after asking you." if C.ASK_BEFORE_BUY else ".") if e.is_real
                       else "It will now place paper orders on its own."))
            else:
                e.add("settings", "Settings saved", "")
        elif path == "/api/shortcut":
            p = make_shortcut(F.desktop_folder())
            e.add("settings", "Desktop shortcut added", f"Look for \"{APP_NAME}\" on your desktop.")
            return {"ok": True, "path": str(p)}
        elif path == "/api/note":
            e.set_note(str(body.get("key", "")), str(body.get("text", "")))
            return {"ok": True}
        elif path == "/api/watchlist/check":
            return e.check_ticker(str(body.get("symbol", "")).strip().upper())
        elif path == "/api/watchlist":
            return e.watchlist_action(str(body.get("action", "")), str(body.get("symbol", "")).strip().upper())
        elif path == "/api/sell/preview":
            return e.sell_preview(str(body.get("symbol", "")).upper())
        elif path == "/api/sell":
            return e.sell_now(str(body.get("symbol", "")).upper())
        elif path == "/api/sellall/preview":
            return e.sell_all_preview()
        elif path == "/api/sellall":
            return e.sell_all()
        elif path == "/api/quit":
            def shut():
                e.keep_awake.off()
                log.info("Shut down from the dashboard")
                SERVER.shutdown()
                os._exit(0)
            threading.Timer(0.5, shut).start()
            return {"ok": True}
        elif path == "/api/restart":
            restart_app(e)
            return {"ok": True}
        elif path == "/api/backtest":
            return e.start_backtest(str(body.get("strategy", "")), int(body.get("years", 3)))
        elif path == "/api/reset":
            return start_over(e, body)
        elif path == "/api/keys":     # Alpaca practice keys (older pages)
            return connect_start(e, {"broker": "alpaca", "mode": "practice", "key": body.get("key"), "secret": body.get("secret")})
        elif path == "/api/connect":
            return connect_start(e, body)
        elif path == "/api/connect/finish":
            return connect_finish(e, body)
        elif path == "/api/connect/check":
            return connect_check(e)
        elif path == "/api/connect/cancel":
            PENDING.clear()
        elif path == "/api/realmoney":
            return set_real_money(e, body)
        elif path == "/api/phone/setup":
            if not e.settings.get("phone_topic"):
                e.settings["phone_topic"] = NOTIFY.new_topic()
            if "on" in body:
                e.settings["phone_on"] = bool(body["on"])
            if isinstance(body.get("kinds"), list):
                e.settings["phone_kinds"] = [k for k in body["kinds"] if k in NOTIFY.PRIORITY]
            if body.get("new_topic"):
                e.settings["phone_topic"] = NOTIFY.new_topic()
            if "topic" in body:
                e.settings["phone_topic"] = NOTIFY.clean_topic(body["topic"])
            save_settings(e.settings)
        elif path == "/api/phone/test":
            if not e.settings.get("phone_topic"):
                raise ValueError("Set up phone notifications first.")
            e.notify("Test from Auto Stock Bot", "If you can read this on your phone, notifications work.", kind="daily", force=True)
        elif path == "/api/ai/key":
            k = str(body.get("key", "")).strip()
            if not k.startswith("sk-ant-"):
                raise ValueError("That doesn't look like an Anthropic API key (they start with sk-ant-).")
            try:
                AI.check_key(k)
            except Exception as ex:
                raise ValueError(f"Anthropic didn't accept that key ({str(ex).split(': ', 1)[-1]}).") from None
            write_env({"ANTHROPIC_API_KEY": k})
            e.ai_error = None
            if e.settings.get("ai_mode", "off") == "off":
                e.settings["ai_mode"] = "advise"
                save_settings(e.settings)
            e.add("settings", "AI reviewer connected", "It will give its opinion on each buy (advice only). You can let it stop buys in Settings.")
        elif path == "/api/ai/ask":
            return self._send(200, e.ask_ai(body.get("question"), body.get("about"), body.get("history")))
        elif path == "/api/ai/forget":
            write_env({}, ("ANTHROPIC_API_KEY",))
            e.settings["ai_mode"] = "off"
            save_settings(e.settings)
        elif path == "/api/approve":
            return e.answer_approval(str(body.get("symbol", "")).upper(), bool(body.get("ok")))
        else:
            raise ValueError("unknown action")


def start_over(e: Engine, body: dict) -> dict:
    """After the user resets their paper account on Alpaca's website: connect the
    new account's keys, file away the old trade log and clear the dashboard."""
    key, secret = str(body.get("key", "")).strip(), str(body.get("secret", "")).strip()
    if e.broker is not None and (getattr(e.broker, "key", "alpaca") != "alpaca" or getattr(e.broker, "is_real", False)):
        raise ValueError("Start over is for Alpaca practice accounts. Use the Connect screen to switch accounts.")
    if not key.startswith("PK"):
        raise ValueError("That isn't a paper key. Paper keys start with PK.")
    if not secret:
        raise ValueError("Paste the secret key too.")
    old_number = None
    if e.broker and not isinstance(e.broker, DemoBroker):
        try:
            old_number = e.broker.account()["number"]
        except Exception:
            pass
    old_env = (os.environ.get("ALPACA_API_KEY"), os.environ.get("ALPACA_SECRET_KEY"))
    old_token = os.environ.pop("ALPACA_OAUTH_TOKEN", None)   # keys win over a Connect-with-Alpaca sign-in here

    def restore():
        os.environ["ALPACA_API_KEY"], os.environ["ALPACA_SECRET_KEY"] = old_env[0] or "", old_env[1] or ""
        if old_token:
            os.environ["ALPACA_OAUTH_TOKEN"] = old_token
    os.environ["ALPACA_API_KEY"], os.environ["ALPACA_SECRET_KEY"] = key, secret
    try:
        b = AlpacaBroker()
        acct = b.account()
    except Exception as ex:
        restore()
        raise ValueError(f"Alpaca didn't accept those keys ({ex}).")
    if old_number and acct["number"] == old_number:
        restore()
        raise ValueError(f"Those keys still open your old account ({old_number}). After resetting on Alpaca's website, "
                         "generate new keys there and paste the new ones.")
    if e.running:
        e.stop()
    archived = None
    if bot.TRADE_LOG.exists():
        archived = bot.TRADE_LOG.with_name(f"trade_log_before_reset_{datetime.now():%Y-%m-%d_%H%M}.csv")
        bot.TRADE_LOG.rename(archived)
    write_env({"ALPACA_API_KEY": key, "ALPACA_SECRET_KEY": secret, "BROKER": "alpaca", "BROKER_MODE": "practice"},
              ("ALPACA_OAUTH_TOKEN",))
    e.broker = b
    e.activity.clear()
    e._seen_sales, e._alarmed = None, set()
    with e._cache_lock:
        e._cache.clear()
    e.settings["was_running"] = False
    save_settings(e.settings)
    e.add("start", "Fresh start: new practice account connected",
          f"Starting balance ${acct['equity']:,.0f}. The bot is stopped. Press Start when you're ready."
          + (f" Your old order list was saved as {archived.name}." if archived else ""))
    return {"ok": True, "equity": acct["equity"], "number": acct["number"]}


def restart_app(e):
    """Starts a fresh copy of the app (which waits for this one to close), then closes this one."""
    import subprocess
    exe = Path(sys.executable)
    if exe.name.lower() == "python.exe" and (exe.parent / "pythonw.exe").exists():
        exe = exe.parent / "pythonw.exe"  # the new copy runs without a black window
    cmd = [str(exe), str(HERE / "app.py"), "--restarted"] + (["--demo"] if isinstance(e.broker, DemoBroker) else [])
    kw = {"cwd": str(HERE), "stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "close_fds": True}
    if F.IS_WINDOWS:
        kw["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    subprocess.Popen(cmd, **kw)
    log.info("Restarting from the dashboard")

    def shut():
        e.keep_awake.off()
        SERVER.shutdown()
        os._exit(0)
    threading.Timer(0.5, shut).start()


def main():
    global ENGINE, SERVER
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", action="store_true", help="made-up data, no Alpaca connection")
    ap.add_argument("--demo-alarm", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--restarted", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args()
    if args.restarted:  # started by the Restart button: wait for the old copy to finish closing
        args.no_browser = True
        for _ in range(60):
            if bot.claim_port_lock(bot.APP_LOCK_PORT):
                break
            time.sleep(0.5)

    url = f"http://{HOST}:{PORT}/"
    # only one Auto Stock Bot at a time: if another copy holds the lock, just show it
    if not bot.claim_port_lock(bot.APP_LOCK_PORT):
        print("The dashboard is already running. Opening it in your browser...")
        webbrowser.open(url)
        return
    server = None
    for attempt in range(40 if args.restarted else 1):
        try:
            server = SERVER = QuietServer((HOST, PORT), Handler)
            break
        except OSError:
            time.sleep(0.5)
    if server is None:
        print(f"Something else on this computer is using port {PORT}. Close it, or restart the computer, then try again.")
        (HERE / "logs").mkdir(exist_ok=True)
        (HERE / "logs" / "crash.log").write_text(f"Port {PORT} is in use by another program.\n", encoding="utf-8")
        return

    bot.setup_logging()
    settings = load_settings()
    if args.demo:
        broker, err = DemoBroker(alarm=args.demo_alarm), None
    else:
        broker, err = connect_broker()
    ENGINE = Engine(broker, settings)
    if not args.demo and not bot.claim_trading_lock():
        ENGINE.add("error", "Another bot is already running",
                   "The text-window bot (in the atr_bot folder) seems to be running. Only one bot may trade at a time. "
                   "Close its window, then press Start here.")
    if F.IS_WINDOWS:  # quietly re-make shortcuts, replacing any made by an older version
        for folder, link_args, wanted in ((F.desktop_folder(), "", desktop_shortcut_exists()),
                                          (F.startup_folder(), "--no-browser", settings.get("start_with_windows"))):
            if wanted:
                try:
                    make_shortcut(folder, link_args)
                except Exception as ex:
                    log.warning("Couldn't refresh shortcut: %s", ex)
    if args.demo:
        ENGINE.add("buy", "Would buy 12 COST at $912.40", "Demo data. Safety stop $884.10, profit target $969.00. Most it can lose: $340 (0.34% of the account).")
        ENGINE.add("idle", "Checked 49 stocks. Nothing else worth buying right now", "Demo data.")
    elif err and ENV_FILE.exists():
        ENGINE.add("error", f"Couldn't connect to {BROKERS[configured_broker()[0]]['name']}", err)
    elif broker and settings.get("was_running") and bot.claim_trading_lock():
        ENGINE.start()  # it was running when the app was last closed

    print("=" * 60)
    print(f" {APP_NAME} is open in your browser:")
    print(f"   {url}")
    print(" To stop it: Settings > Shut down, or close this window.")
    print("=" * 60)
    if not args.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    try:
        main()
    except Exception:
        # without a window nobody would see the error, so keep it in a file too
        (HERE / "logs").mkdir(exist_ok=True)
        (HERE / "logs" / "crash.log").write_text(f"{datetime.now():%Y-%m-%d %H:%M:%S}\n{traceback.format_exc()}", encoding="utf-8")
        raise
