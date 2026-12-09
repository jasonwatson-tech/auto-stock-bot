"""Offline tests for the dashboard features. Run: python -m pytest -q"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

import pytest

import features as F
from broker import Order
from tzutil import get_zone

CT = get_zone("America/Chicago")
NOW = datetime.now(timezone.utc)


def fill(i, sym, side, typ, qty, px, hours_ago):
    t = NOW - timedelta(hours=hours_ago)
    return Order(i, "x", sym, side, typ, "filled", qty, qty, None, None, t, t, px)


def test_finished_trades_matches_and_labels():
    orders = [
        fill("b1", "WMT", "buy", "limit", 156, 125.69, 50),
        fill("s1", "WMT", "sell", "limit", 156, 134.41, 2),     # target
        fill("b2", "NVDA", "buy", "limit", 100, 204.30, 40),
        fill("s2", "NVDA", "sell", "stop", 100, 194.62, 30),    # stop, gapped
        fill("b3", "LLY", "buy", "limit", 14, 1377.10, 1),      # still open: not finished
        Order("x1", "x", "ABBV", "sell", "stop", "held", 69, 0, None, 273.95, NOW, None),  # unfilled
    ]
    t = F.finished_trades(orders)
    assert [x["symbol"] for x in t] == ["WMT", "NVDA"]          # newest first
    wmt, nvda = t
    assert wmt["reason"] == "Hit the profit target" and wmt["pl"] == round((134.41 - 125.69) * 156, 2)
    assert nvda["reason"] == "Hit the safety stop" and nvda["pl"] == round((194.62 - 204.30) * 100, 2)
    sc = F.scorecard(t)
    assert sc["wins"] == 1 and sc["losses"] == 1 and sc["count"] == 2
    assert sc["total"] == round(wmt["pl"] + nvda["pl"], 2)


def test_partial_sells_fifo():
    orders = [
        fill("b1", "KO", "buy", "limit", 100, 70.0, 10),
        fill("b2", "KO", "buy", "limit", 100, 72.0, 9),
        fill("s1", "KO", "sell", "limit", 150, 74.0, 1),
    ]
    (t,) = F.finished_trades(orders)
    assert t["shares"] == 150 and t["entry"] == round((100 * 70 + 50 * 72) / 150, 2)


def test_sale_without_known_buy_is_ignored():
    assert F.finished_trades([fill("s", "X", "sell", "market", 5, 10.0, 1)]) == []


def test_daily_summary():
    acct = {"equity": 98_763.98, "last_equity": 98_613.02}
    todays = [fill("b", "ABBV", "buy", "limit", 69, 284.66, 0.2)]
    trades = F.finished_trades([fill("b1", "KO", "buy", "limit", 10, 70, 30), fill("s1", "KO", "sell", "limit", 10, 72, 0.1)])
    sm = F.daily_summary(acct, todays, trades, CT)
    assert sm["bought"] == ["ABBV"] and sm["sold"][0]["symbol"] == "KO" and sm["realized"] == 20.0
    assert sm["day_change"] == round(98_763.98 - 98_613.02, 2)


def test_shortcut_file_is_valid():
    pylnk3 = pytest.importorskip("pylnk3")
    import tempfile
    data = F.make_lnk(r"C:\Bots\Start Auto Stock Bot.bat", args="--no-browser", workdir=r"C:\Bots",
                      icon=r"C:\Bots\icon.ico", description="Open Auto Stock Bot", show=7)
    with tempfile.NamedTemporaryFile(suffix=".lnk", delete=False) as f:
        f.write(data)
    lnk = pylnk3.parse(f.name)
    os.unlink(f.name)
    assert lnk.path == r"C:\Bots\Start Auto Stock Bot.bat"
    assert lnk.arguments == "--no-browser" and lnk.work_dir == r"C:\Bots"
    assert lnk.icon == r"C:\Bots\icon.ico" and lnk.window_mode == "Minimized"


def test_keep_awake_is_harmless_off_windows():
    k = F.KeepAwake()
    k.on(); k.off()
    assert k.error is None


# ------------------------------------------------------------- reset flow
class FakeAcctBroker:
    def __init__(self, number, equity=100_000.0):
        self.number, self.eq = number, equity

    def account(self):
        return {"equity": self.eq, "last_equity": self.eq, "buying_power": self.eq, "blocked": False, "number": self.number}


def test_start_over(tmp_path, monkeypatch):
    import app, bot
    monkeypatch.setattr(app, "ENV_FILE", tmp_path / ".env")
    monkeypatch.setattr(app, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(bot, "TRADE_LOG", tmp_path / "trade_log.csv")
    (tmp_path / "trade_log.csv").write_text("old")
    monkeypatch.setattr(app.Engine, "_monitor", lambda self: None)
    e = app.Engine(FakeAcctBroker("PA-OLD"), app.load_settings())

    # same account's keys are refused
    monkeypatch.setattr(app, "AlpacaBroker", lambda: FakeAcctBroker("PA-OLD"))
    with pytest.raises(ValueError, match="old account"):
        app.start_over(e, {"key": "PKNEW", "secret": "s"})
    with pytest.raises(ValueError, match="paper key"):
        app.start_over(e, {"key": "AKLIVE", "secret": "s"})

    # new account's keys work: log archived, keys saved, dashboard cleared
    monkeypatch.setattr(app, "AlpacaBroker", lambda: FakeAcctBroker("PA-NEW", 50_000))
    e.add("idle", "old entry")
    r = app.start_over(e, {"key": "PKNEW", "secret": "sec"})
    assert r["number"] == "PA-NEW" and r["equity"] == 50_000
    assert not (tmp_path / "trade_log.csv").exists()
    assert list(tmp_path.glob("trade_log_before_reset_*.csv"))
    assert "ALPACA_API_KEY=PKNEW" in (tmp_path / ".env").read_text()
    assert len(e.activity) == 1 and "Fresh start" in e.activity[0]["title"]
    assert e.settings["was_running"] is False


def test_check_interval_setting(tmp_path, monkeypatch):
    import app, config as C
    monkeypatch.setattr(app, "SETTINGS_FILE", tmp_path / "settings.json")
    s = app.load_settings()
    assert s["check_every_min"] == 30 and C.RUN_EVERY_MIN == 30          # new default
    for given, expected in ((15, 15), (60, 60), (45, 30), (5, 15), (999, 60), ("x", 30)):
        assert app.apply_settings(dict(s, check_every_min=given))["check_every_min"] == expected
    app.apply_settings(dict(s, check_every_min=60))
    assert C.RUN_EVERY_MIN == 60


def test_repeated_idle_messages_are_combined(tmp_path, monkeypatch):
    import app
    monkeypatch.setattr(app, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(app.Engine, "_monitor", lambda self: None)
    e = app.Engine(None, app.load_settings())
    for _ in range(4):
        e.add("idle", "Checked 48 stocks. Nothing worth buying right now", "x")
    assert len(e.activity) == 1 and e.activity[0]["count"] == 4
    e.add("buy", "Bought 10 KO at $71.00", "y", "KO")                    # something real happens
    e.add("idle", "Checked 48 stocks. Nothing worth buying right now", "x")
    assert [a["kind"] for a in e.activity] == ["idle", "buy", "idle"]  # new line after the buy
    e.add("idle", "Done buying for today", "z")                           # different message: new line
    assert len(e.activity) == 4


def test_trading_styles():
    import strategy as S, test_bot as T
    assert set(S.PROFILES) == {"dip", "trend", "funds"}
    assert S.universe("funds") == S.FUNDS and len(S.universe("dip")) > len(S.FUNDS)
    assert S.stop_and_target(100, 2, "dip") == (97.0, 106.0)      # 1.5 ATR stop, 2x target
    assert S.stop_and_target(100, 2, "trend") == (96.0, 112.0)    # 2 ATR stop, 3x target
    up = T.make_bars(seed=1)
    hi20 = max(b["high"] for b in up[-20:])
    st, why = S.evaluate("X", up, hi20 * 1.003, "trend")
    assert st is not None, why
    st, why = S.evaluate("X", up, hi20 * 0.99, "trend")
    assert st is None and "breakout" in why


def test_backtest_summary_for_each_style():
    import config as C, strategy as S, backtest as B, test_bot as T
    old = C.WATCHLIST
    try:
        C.WATCHLIST = [f"S{i}" for i in range(8)] + S.FUNDS
        data = {s: T.make_bars(n=900, seed=i, drift=0.0005, start=40 + 10 * i) for i, s in enumerate(C.WATCHLIST)}
        data["SPY"] = T.make_bars(n=900, seed=99, drift=0.0006)
        cut = data["SPY"][-504]["t"].date()
        for k in S.PROFILES:
            trades, curve = B.run_backtest(data, 100_000.0, k, cut)
            r = B.summarize(trades, curve, data["SPY"])
            assert r["start"] >= cut.isoformat() and r["trades"] > 0, k
            assert r["curve"][0]["spy"] == 100_000.0 and len(r["curve"]) <= 270
            if k == "funds":
                assert all(t["symbol"] in S.FUNDS for t in trades)
    finally:
        C.WATCHLIST = old


def test_only_one_bot_can_trade(tmp_path, monkeypatch):
    import socket, app, bot
    monkeypatch.setattr(app, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(app.Engine, "_monitor", lambda self: None)
    port = 18766
    monkeypatch.setattr(bot, "TRADING_LOCK_PORT", port)
    monkeypatch.setattr(bot, "_lock_sockets", {})
    other = socket.socket(); other.bind(("127.0.0.1", port))      # "another bot" holds the lock
    try:
        e = app.Engine(FakeAcctBroker("PA-1"), app.load_settings())
        with pytest.raises(RuntimeError, match="Only one bot may trade"):
            e.start()
        assert not e.running and e.state()["other_bot"] is True
    finally:
        other.close()
    e.start()                                                     # the other bot closed: now it may start
    assert e.running and bot.has_trading_lock()
    e.stop()
    bot._lock_sockets[port].close()


def _demo_engine(tmp_path, monkeypatch, **settings):
    import app
    monkeypatch.setattr(app, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(app.Engine, "_monitor", lambda self: None)
    s = app.load_settings(); s.update(settings); s = app.apply_settings(s)
    return app.Engine(app.DemoBroker(), s)


def test_lock_in_gains_moves_stop_to_purchase_price(tmp_path, monkeypatch):
    e = _demo_engine(tmp_path, monkeypatch, lock_gains=True)
    e.running = True
    b = e.broker
    stop = next(o for o in b._orders if o.symbol == "MSFT" and o.stop_price)
    live = e.live_data()
    # MSFT bought at 486.45 with a stop at 471.20 (risk 15.25): not up enough yet at 494.10
    e._lock_gains(live)
    assert stop.stop_price == 471.20
    for p in live["positions"]:
        if p["symbol"] == "MSFT":
            p["price"] = 502.00                       # now up 15.55, more than it risked
    e._lock_gains(live)
    assert stop.stop_price == 486.45                  # moved up to the purchase price
    assert e.activity[0]["title"].startswith("Locked in MSFT")
    e._lock_gains(live)                               # never moves twice or downward
    assert stop.stop_price == 486.45


def test_sell_now_and_sell_everything(tmp_path, monkeypatch):
    e = _demo_engine(tmp_path, monkeypatch)
    p = e.sell_preview("XLV")
    assert p["qty"] == 120 and p["pl"] == round((183.70 - 185.0) * 120, 2)
    e.sell_now("XLV")
    assert e.activity[0]["title"] == "You sold XLV"
    with pytest.raises(ValueError):
        e.sell_preview("ZZZ")
    e.running = True
    r = e.sell_all()
    assert r["count"] >= 2 and not e.running and "sold everything" in e.activity[0]["title"].lower()


def test_earnings_skip_list(tmp_path, monkeypatch):
    import config as C
    from datetime import date, timedelta
    e = _demo_engine(tmp_path, monkeypatch)
    d = date.today()
    e.earnings = {"by_symbol": {"AAPL": {"date": (d + timedelta(days=3)).isoformat(), "when": ""},
                                "KO": {"date": (d + timedelta(days=12)).isoformat(), "when": ""}}, "error": None}
    e.apply_earnings()
    assert set(C.EARNINGS_AUTO) == {"AAPL"}             # within 5 days only
    e.settings["auto_earnings"] = False
    e.apply_earnings()
    assert C.EARNINGS_AUTO == {}


def test_health_and_summaries(tmp_path, monkeypatch):
    e = _demo_engine(tmp_path, monkeypatch)
    e.refresh_earnings()
    st = e.state()
    h = st["health"]
    texts = " ".join(i["text"] for i in h["items"])
    assert "MSFT" in texts and "Earnings" in texts and h["level"] == "warn"
    assert "stopped" in texts
    assert set(st["periods"]) == {"today", "week", "month", "year"} and "change" in st["periods"]["year"]
    e.sleep_gaps.append((time_now() - 3600, time_now() - 600))
    assert "asleep" in " ".join(i["text"] for i in e.health(st)["items"])


def time_now():
    import time
    return time.time()


def test_stock_being_sold_is_not_flagged_unprotected(tmp_path, monkeypatch):
    e = _demo_engine(tmp_path, monkeypatch)
    e.sell_now("XLV")
    live = e.live_data()
    xlv = next(p for p in live["positions"] if p["symbol"] == "XLV")
    assert xlv["selling"] and "XLV" not in live["risk"]["unprotected"]


def test_industry_limit(tmp_path, monkeypatch):
    import bot, config as C
    from test_bot import _market, CT
    from datetime import datetime
    from broker import Order
    now = datetime(2026, 12, 3, 10, 0, tzinfo=CT)
    b = _market(tmp_path, monkeypatch, now)
    monkeypatch.setattr(C, "WATCHLIST", ["LLY", "ABBV", "MRK", "KO"])
    # rename the made-up stocks to real healthcare tickers, keeping their prices
    for new, old in zip(["LLY", "ABBV", "MRK", "KO"], ["AAA", "BBB", "CCC", "DDD"]):
        b.bars[new], b.prices[new] = b.bars.pop(old), b.prices.pop(old)
    monkeypatch.setattr(C, "MAX_PER_SECTOR", 1)
    monkeypatch.setattr(C, "MAX_NEW_ENTRIES_PER_RUN", 4)
    monkeypatch.setattr(C, "MAX_NEW_ENTRIES_PER_DAY", 4)
    s = bot.run_once(b)
    bought = [x[0] for x in b.submitted]
    health = [x for x in bought if x in ("LLY", "ABBV", "MRK")]
    assert len(health) <= 1, bought                     # only one healthcare stock
    assert any(sym in ("LLY", "ABBV", "MRK") for sym, _ in s["sector_skips"]) or len(health) < 1


def test_early_close_cutoff(monkeypatch):
    import bot, config as C
    from datetime import datetime, date
    from test_bot import CT
    monkeypatch.setattr(C, "EARLY_CLOSE_CUTOFF", {date(2026, 12, 24): "11:00"}, raising=False)
    assert bot.in_entry_window(datetime(2026, 12, 24, 10, 30, tzinfo=CT))
    assert not bot.in_entry_window(datetime(2026, 12, 24, 11, 30, tzinfo=CT))      # half day: stop at 11
    assert bot.in_entry_window(datetime(2026, 12, 23, 11, 30, tzinfo=CT))          # normal day


def test_watchlist_journal_report(tmp_path, monkeypatch):
    import app, config as C
    monkeypatch.setattr(app, "JOURNAL_FILE", tmp_path / "journal.json")
    monkeypatch.setattr(app, "EXPECT_FILE", tmp_path / "exp.json")
    e = _demo_engine(tmp_path, monkeypatch)
    # watchlist: remove, add (demo knows AAPL... add a demo-priced ticker), reset
    e.watchlist_action("remove", "NFLX")
    assert "NFLX" not in C.WATCHLIST
    with pytest.raises(ValueError):
        e.check_ticker("1BAD")
    info = e.check_ticker("ZZZ")                      # no price data in demo -> blocked
    assert not info["ok"] and info["blocks"]
    e.watchlist_action("reset")
    assert "NFLX" in C.WATCHLIST and C.WATCHLIST == app.DEFAULT_WATCHLIST
    # journal
    e.set_note("open:MSFT", "Bought after a dip")
    assert e.notes["open:MSFT"] == "Bought after a dip" and (tmp_path / "journal.json").exists()
    e.set_note("open:MSFT", "")
    assert "open:MSFT" not in e.notes
    with pytest.raises(ValueError):
        e.set_note("../evil", "x")
    # report card
    st = e.state()
    r = st["report"]
    assert r["verdict"] in ("Too early to tell", "On track", "Doing better than expected", "Doing worse than expected", "Mixed results")
    assert "days" in r and "return_pct" in r


def test_scan_results_plain_labels():
    import app
    from datetime import datetime, timezone
    s = {"skipped": {"NVDA": "setup found", "LLY": "already held or pending", "KO": "reports earnings soon (Dec 9)",
                     "XOM": "no real dip (0.4 x ATR below the 10-day high)", "ZZZ": "something new"},
         "placed": ["NVDA"], "dry_run": True, "halt": None, "orders": [], "cancelled": []}
    r = app.scan_results(s, datetime(2026, 12, 7, tzinfo=timezone.utc))
    by = {x["symbol"]: (x["group"], x["label"]) for x in r["rows"]}
    assert by["NVDA"] == ("buy", "Would buy") and by["LLY"][0] == "own" and by["KO"] == ("wait", "Earnings soon")
    assert by["XOM"] == ("skip", "No dip yet") and by["ZZZ"] == ("skip", "Not enough data") and not r["halt"]


def test_run_once_reports_steps(monkeypatch):
    import bot
    steps = []
    monkeypatch.setattr(bot, "STOP_FILE", bot.Path("does-not-exist-STOP"), raising=False)

    class B:
        def clock(self):
            from datetime import datetime, timezone
            return {"now": datetime.now(timezone.utc), "is_open": False, "next_open": datetime.now(timezone.utc)}
    bot.run_once(B(), progress=steps.append)
    assert steps == ["account"]


def test_notices_remembered_after_they_clear(tmp_path, monkeypatch):
    import app
    monkeypatch.setattr(app, "NOTICES_FILE", tmp_path / "notices.json")
    e = app.Engine.__new__(app.Engine)
    e.notices, e._notices_saved = {}, "{}"
    assert e._track_notices([{"level": "bad", "text": "Can't reach Alpaca", "key": "alpaca"}]) == []
    gone = e._track_notices([{"level": "ok", "text": "Connected", "key": "Connected"}])
    assert [g["key"] for g in gone] == ["alpaca"] and gone[0]["text"] == "Can't reach Alpaca"
    assert "alpaca" in (tmp_path / "notices.json").read_text()


def test_version_compare_and_update_check(monkeypatch):
    import app, io, json as _j
    assert app.version_tuple("1.10.0") > app.version_tuple("1.9.9") > app.version_tuple("1.7.0") > app.version_tuple("bad")
    e = app.Engine.__new__(app.Engine)
    e.broker, e.settings, e.update = object(), {"check_updates": True}, None
    rel = {"tag_name": "v9.0.0", "html_url": "https://github.com/x/y/releases/tag/v9.0.0", "body": "New stuff",
           "assets": [{"name": "AutoStockBot-Setup-9.0.0.zip", "browser_download_url": "https://github.com/x/y/a.zip"}]}

    class R(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *a): pass
    monkeypatch.setattr(app.urllib.request, "urlopen", lambda req, timeout=0: R(_j.dumps(rel).encode()))
    e.check_update()
    assert e.update["version"] == "9.0.0" and e.update["download"].endswith("a.zip")
    rel["tag_name"] = "v1.0.0"
    e.check_update()
    assert e.update is None


def test_installer_asks_for_keys(tmp_path, monkeypatch):
    import install_helper as ih, broker, builtins
    monkeypatch.setattr(ih, "HERE", tmp_path)
    answers = iter(["AKLIVE123", "PKGOOD123", "", "PKGOOD123", "secret999"])
    monkeypatch.setattr(builtins, "input", lambda prompt="": next(answers))

    class FakeBroker:
        def account(self):
            return {"equity": 100000.0}
    monkeypatch.setattr(broker, "AlpacaBroker", FakeBroker)
    ih.ask_keys()   # live key refused, then a missing secret, then good keys
    assert (tmp_path / ".env").read_text() == "ALPACA_API_KEY=PKGOOD123\nALPACA_SECRET_KEY=secret999\n"
    ih.ask_keys()   # already saved: asks nothing
    skip = iter([""])
    monkeypatch.setattr(builtins, "input", lambda prompt="": next(skip))
    (tmp_path / ".env").unlink()
    ih.ask_keys()   # Enter skips
    assert not (tmp_path / ".env").exists()


def test_connect_with_alpaca(tmp_path, monkeypatch):
    import app, io, json as _j, urllib.parse as up
    monkeypatch.setattr(app, "ENV_FILE", tmp_path / ".env")
    monkeypatch.setattr(app.C, "ALPACA_OAUTH_CLIENT_ID", "cid", raising=False)
    monkeypatch.setattr(app.C, "ALPACA_OAUTH_CLIENT_SECRET", "csecret", raising=False)
    assert app.oauth_available()
    url = app.oauth_start_url()
    q = dict(up.parse_qsl(up.urlparse(url).query))
    assert q["env"] == "paper" and q["client_id"] == "cid" and q["redirect_uri"].startswith("http://localhost:")

    class R(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *a): pass
    sent = {}
    def fake_urlopen(req, timeout=0):
        sent["body"] = req.data.decode()
        return R(_j.dumps({"access_token": "tok123", "token_type": "bearer"}).encode())
    monkeypatch.setattr(app.urllib.request, "urlopen", fake_urlopen)

    class FakeBroker:
        def __init__(self):
            assert app.os.environ.get("ALPACA_OAUTH_TOKEN") == "tok123"
        def account(self):
            return {"equity": 100000.0}
    monkeypatch.setattr(app, "AlpacaBroker", FakeBroker)
    e = app.Engine.__new__(app.Engine)
    e.add = lambda *a, **k: None
    assert app.oauth_finish(e, {"state": "forged", "code": "x"})[0] is False      # unknown state refused
    ok, msg = app.oauth_finish(e, {"state": q["state"], "code": "abc"})
    assert ok and "100,000" in msg and "client_secret=csecret" in sent["body"]
    assert (tmp_path / ".env").read_text() == "ALPACA_OAUTH_TOKEN=tok123\n"
    assert app.oauth_finish(e, {"state": q["state"], "code": "abc"})[0] is False  # a link works only once
    assert app.oauth_finish(e, {"error": "access_denied"})[0] is False
    monkeypatch.delenv("ALPACA_OAUTH_TOKEN", raising=False)


def test_broker_uses_oauth_token(monkeypatch):
    import broker
    monkeypatch.setenv("ALPACA_OAUTH_TOKEN", "tok9")
    b = broker.AlpacaBroker()
    assert b.headers["Authorization"] == "Bearer tok9" and "APCA-API-KEY-ID" not in b.headers
    monkeypatch.delenv("ALPACA_OAUTH_TOKEN")
