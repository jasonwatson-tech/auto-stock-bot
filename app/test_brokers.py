"""Offline tests for the broker connections and the real-money rules.
Nothing here touches the internet: every web request is answered by a fake."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

import pytest

import bot
import brokers_common as BC
import config as C
from test_bot import CT, _market
from broker import Order


# ---------------------------------------------------------------- market calendar
def test_holidays_and_half_days_2026():
    hs = BC.market_holidays(2026)
    for d in ("2026-01-01", "2026-01-19", "2026-02-16", "2026-04-03", "2026-05-25", "2026-06-19",
              "2026-07-03", "2026-09-07", "2026-11-26", "2026-12-25"):
        assert date.fromisoformat(d) in hs, d
    assert len(hs) == 10
    assert BC.early_closes(2026) == {date(2026, 11, 27), date(2026, 12, 24)}
    assert date(2027, 12, 24) in BC.market_holidays(2027)          # Christmas on a Saturday: closed Friday
    assert date(2027, 12, 31) not in BC.market_holidays(2027)      # ...but not New Year's Eve
    rows = BC.local_calendar(date(2026, 12, 21), date(2026, 12, 28))
    assert [r["date"] for r in rows] == ["2026-12-21", "2026-12-22", "2026-12-23", "2026-12-24", "2026-12-28"]
    assert rows[3]["close"] == "13:00"


def test_local_clock():
    open_ = BC.local_clock(datetime(2026, 12, 9, 15, 0, tzinfo=timezone.utc))      # Wed 10:00 New York
    assert open_["is_open"] and open_["next_close"].astimezone(BC.NY).hour == 16
    shut = BC.local_clock(datetime(2026, 12, 25, 15, 0, tzinfo=timezone.utc))      # Christmas
    assert not shut["is_open"] and shut["next_open"].astimezone(BC.NY).date() == date(2026, 12, 28)
    half = BC.local_clock(datetime(2026, 12, 24, 18, 30, tzinfo=timezone.utc))     # 1:30 PM on a half day
    assert not half["is_open"]


def test_parse_iso_variants():
    a = BC.parse_iso("2026-12-03T15:00:00.123456789Z")
    b = BC.parse_iso("2026-12-03T15:00:00+0000")
    c = BC.parse_iso(1796310000000)
    assert a.tzinfo and b == a.replace(microsecond=0) and c.year == 2026


# ---------------------------------------------------------------- fake web
class Web:
    """Answers http() calls from a table of (method, url-part) -> response."""

    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def __call__(self, method, url, **kw):
        self.calls.append((method, url, kw))
        for (m, part), resp in self.routes.items():
            if m == method and part in url:
                r = resp(kw) if callable(resp) else resp
                if kw.get("want_headers"):
                    return r if isinstance(r, tuple) else (r, {})
                return r[0] if isinstance(r, tuple) else r
        raise AssertionError(f"unexpected {method} {url}")


# ---------------------------------------------------------------- Tradier
def test_tradier(monkeypatch, tmp_path):
    import broker_tradier as T
    monkeypatch.setattr(BC, "HERE", tmp_path)
    monkeypatch.setenv("TRADIER_TOKEN", "tok")
    orders = {"orders": {"order": [
        {"id": 10, "class": "otoco", "tag": "atrbot-WMT-20261209100000", "status": "open", "leg": [
            {"id": 11, "type": "limit", "symbol": "WMT", "side": "buy", "quantity": 6, "status": "filled", "price": 125.69,
             "exec_quantity": 6, "avg_fill_price": 125.5, "create_date": "2026-12-09T15:00:00.000Z", "transaction_date": "2026-12-09T15:01:00.000Z"},
            {"id": 12, "type": "limit", "symbol": "WMT", "side": "sell", "quantity": 6, "status": "pending", "price": 134.41},
            {"id": 13, "type": "stop", "symbol": "WMT", "side": "sell", "quantity": 6, "status": "open", "stop_price": 121.33}]},
        {"id": 20, "class": "equity", "type": "market", "symbol": "KO", "side": "sell", "quantity": 5, "status": "filled",
         "exec_quantity": 5, "avg_fill_price": 70.1, "create_date": "2026-12-01T15:00:00.000Z", "transaction_date": "2026-12-01T15:00:05.000Z"}]}}
    web = Web({
        ("GET", "/user/profile"): {"profile": {"account": {"account_number": "VA123", "status": "active"}}},
        ("GET", "/balances"): {"balances": {"total_equity": 10500.0, "total_cash": 9750.0, "margin": {"stock_buying_power": 20000}}},
        ("GET", "/positions"): {"positions": {"position": {"symbol": "WMT", "quantity": 6, "cost_basis": 753.0}}},
        ("POST", "/markets/quotes"): {"quotes": {"quote": {"symbol": "WMT", "last": 126.0}}},
        ("GET", "/orders"): orders,
        ("POST", "/orders"): {"order": {"id": 99, "status": "ok"}},
        ("DELETE", "/orders/"): None,
        ("GET", "/markets/history"): {"history": {"day": [{"date": "2026-12-07", "open": 1, "high": 2, "low": 0.5, "close": 1.5, "volume": 9},
                                                          {"date": "2026-12-08", "open": 1.5, "high": 2, "low": 1, "close": 1.8, "volume": 9}]}},
    })
    monkeypatch.setattr(T, "http", web)
    b = T.TradierBroker(real=False)
    assert b.base == T.SANDBOX and not b.is_real
    a = b.account()
    assert a["equity"] == 10500 and a["number"] == "VA123" and a["buying_power"] == 20000
    p = b.positions()[0]
    assert p["avg_entry"] == 125.5 and p["price"] == 126.0 and round(p["unrealized_pl"], 2) == 3.0
    op = b.orders("open")
    assert {(o.type, o.status) for o in op} == {("limit", "held"), ("stop", "new")}
    assert all(bot.is_bot_order(o) for o in op)                      # the tag carries over to the legs
    closed = b.orders("closed")
    assert {o.symbol for o in closed if o.status == "filled"} == {"WMT", "KO"}
    o = b.submit_bracket("WMT", 6, 125.69, 121.33, 134.41, "atrbot-WMT-20261209100000")
    form = web.calls[-1][2]["form"]
    assert form["class"] == "otoco" and form["type[2]"] == "stop" and form["stop[2]"] == "121.33" and o.id == "99"
    b.cancel("13")                                                    # a leg: the whole linked order is cancelled
    assert web.calls[-1][1].endswith("/orders/10")
    bars = b.daily_bars(["SPY"], datetime(2026, 12, 1, tzinfo=timezone.utc), datetime(2026, 12, 9, tzinfo=timezone.utc))
    assert len(bars["SPY"]) == 2 and bars["SPY"][-1]["t"].astimezone(BC.NY).date() == date(2026, 12, 8)
    assert T.tag_for("atrbot-BRK.B-1") == "atrbot-BRK-B-1"


# ---------------------------------------------------------------- Schwab
def test_schwab(monkeypatch, tmp_path):
    import broker_schwab as SW
    monkeypatch.setattr(BC, "HERE", tmp_path)
    monkeypatch.setattr(SW, "TOKENS", tmp_path / "schwab_tokens.json")
    monkeypatch.setenv("SCHWAB_APP_KEY", "k")
    monkeypatch.setenv("SCHWAB_APP_SECRET", "s")
    assert SW.code_from_pasted("https://127.0.0.1:8182/?code=C0.abc%40&session=x") == "C0.abc@"
    with pytest.raises(Exception):
        SW.SchwabBroker()                                             # not signed in yet
    web = Web({("POST", "/oauth/token"): {"access_token": "AT", "refresh_token": "RT", "expires_in": 1800}})
    monkeypatch.setattr(SW, "http", web)
    SW.finish_login("k", "s", "https://127.0.0.1:8182/?code=C0.abc%40")
    form = web.calls[-1][2]["form"]
    assert form["grant_type"] == "authorization_code" and form["code"] == "C0.abc@"
    assert web.calls[-1][2]["headers"]["Authorization"].startswith("Basic ")
    st = SW.login_status()
    assert st["signed_in"] and 6.9 < st["days_left"] <= 7

    tree = [{"orderId": 1, "status": "FILLED", "orderType": "LIMIT", "price": 125.69, "quantity": 6, "filledQuantity": 6,
             "enteredTime": "2026-12-09T15:00:00+0000", "closeTime": "2026-12-09T15:01:00+0000", "orderStrategyType": "TRIGGER",
             "orderLegCollection": [{"instruction": "BUY", "instrument": {"symbol": "WMT"}}],
             "orderActivityCollection": [{"executionLegs": [{"price": 125.5, "quantity": 6}]}],
             "childOrderStrategies": [{"orderStrategyType": "OCO", "childOrderStrategies": [
                 {"orderId": 2, "status": "WORKING", "orderType": "LIMIT", "price": 134.41, "quantity": 6, "filledQuantity": 0,
                  "orderLegCollection": [{"instruction": "SELL", "instrument": {"symbol": "WMT"}}]},
                 {"orderId": 3, "status": "WORKING", "orderType": "STOP", "stopPrice": 121.33, "quantity": 6, "filledQuantity": 0,
                  "orderLegCollection": [{"instruction": "SELL", "instrument": {"symbol": "WMT"}}]}]}]}]
    web = Web({
        ("GET", "/accountNumbers"): [{"accountNumber": "12344821", "hashValue": "HASH"}],
        ("GET", "/accounts/HASH/orders"): tree,
        ("POST", "/accounts/HASH/orders"): (None, {"Location": "https://api.schwabapi.com/trader/v1/accounts/HASH/orders/777"}),
        ("GET", "/accounts/HASH"): {"securitiesAccount": {
            "currentBalances": {"liquidationValue": 10100, "cashBalance": 9000, "buyingPower": 9000},
            "initialBalances": {"liquidationValue": 10000},
            "positions": [{"longQuantity": 6, "shortQuantity": 0, "averagePrice": 125.5, "marketValue": 756,
                           "longOpenProfitLoss": 3, "instrument": {"symbol": "WMT", "assetType": "EQUITY"}}]}},
    })
    monkeypatch.setattr(SW, "http", web)
    b = SW.SchwabBroker()
    assert b.is_real
    a = b.account()
    assert a["equity"] == 10100 and a["last_equity"] == 10000 and a["number"].endswith("4821")
    o = b.submit_bracket("WMT", 6, 125.69, 121.33, 134.41, "atrbot-WMT-1")
    spec = web.calls[-1][2]["body"]
    assert o.id == "777" and spec["orderStrategyType"] == "TRIGGER"
    assert spec["childOrderStrategies"][0]["childOrderStrategies"][1]["stopPrice"] == "121.33"
    b.tags.put("1", "atrbot-WMT-1")
    op = b.orders("open")
    assert {(x.type, x.status) for x in op} == {("limit", "new"), ("stop", "new")}
    assert all(bot.is_bot_order(x) for x in op)                       # children inherit the bot's label
    filled = [x for x in b.orders("all") if x.status == "filled"][0]
    assert filled.filled_avg_price == 125.5 and filled.side == "buy"


# ---------------------------------------------------------------- Webull
def test_webull_signature_matches_webulls_example():
    from broker_webull import sign
    body = json.dumps({"k1": 123, "k2": "this is the api request body", "k3": True, "k4": {"foo": [1, 2]}}, separators=(",", ":"))
    got = sign("/trade/place_order", {"a1": "webull", "a2": "123", "a3": "xxx", "q1": "yyy"}, body,
               "776da210ab4a452795d74e726ebd74b6", "0f50a2e853334a9aae1a783bee120c1f", "api.webull.com",
               "2022-01-04T03:55:31Z", "48ef5afed43d4d91ae514aaeafbc29ba")
    assert got == "WmKFpDtQMSUhCYjmgA66EX5dQo+pS4qOwu3Kl0tb6KU="


def test_webull(monkeypatch, tmp_path):
    import broker_webull as WB
    monkeypatch.setattr(BC, "HERE", tmp_path)
    monkeypatch.setattr(WB, "TOKEN_FILE", tmp_path / "webull_token.json")
    monkeypatch.setenv("WEBULL_APP_KEY", "k")
    monkeypatch.setenv("WEBULL_APP_SECRET", "s")
    with pytest.raises(Exception):
        WB.WebullBroker(real=False)                                  # no sign-in token yet
    sent = []

    def fake_http(method, url, **kw):
        sent.append((method, url, kw))
        assert kw["headers"]["x-signature"] and "x-app-secret" not in kw["headers"]
        if "/auth/tokens/create" in url:
            return {"token": "T" * 32, "status": "NORMAL", "expires_at": 0}
        if "/accounts/list" in url:
            return [{"account_id": "ACC1", "account_number": "5550001", "account_type": "CASH", "account_class": "INDIVIDUAL_CASH"}]
        if "/balances/get" in url:
            return {"total_net_liquidation_value": "10200", "total_cash_balance": "9000", "total_day_profit_loss": "200",
                    "account_currency_assets": [{"currency": "USD", "buying_power": "9000"}]}
        if "/open-orders/list" in url:
            return {"data": [{"combo_type": "MASTER", "orders": [
                {"client_order_id": "atrbot-WMT-1-S", "symbol": "WMT", "side": "SELL", "status": "PENDING", "order_type": "STOP_LOSS",
                 "combo_type": "STOP_LOSS", "total_quantity": "6", "filled_quantity": "0", "stop_price": "121.33"}]}]}
        if "/orders/place" in url:
            return {"client_combo_order_id": "x"}
        raise AssertionError(url)
    monkeypatch.setattr(WB, "http", fake_http)
    WB.WebullClient(False, "k", "s").create_token()
    b = WB.WebullBroker(real=False)
    assert "sandbox" in b.client.host
    a = b.account()
    assert a["equity"] == 10200 and a["last_equity"] == 10000
    o = b.orders("open")[0]
    assert o.type == "stop" and o.status == "held" and o.stop_price == 121.33 and bot.is_bot_order(o)
    b.submit_bracket("WMT", 6, 125.69, 121.33, 134.41, "atrbot-WMT-20261209100000")
    legs = sent[-1][2]["body"]
    legs = json.loads(legs)["new_orders"]
    assert [l["combo_type"] for l in legs] == ["MASTER", "STOP_PROFIT", "STOP_LOSS"]
    assert all(len(l["client_order_id"]) <= 32 for l in legs) and legs[2]["stop_price"] == "121.33"
    with pytest.raises(Exception):
        WB.WebullBroker(real=True)                                   # a practice token isn't used for real money


# ---------------------------------------------------------------- IBKR
def test_ibkr(monkeypatch, tmp_path):
    import broker_ibkr as IB
    monkeypatch.setattr(BC, "HERE", tmp_path)
    monkeypatch.setattr(IB, "CONIDS", tmp_path / "c.json")
    monkeypatch.setattr(IB, "HISTORY", tmp_path / "h.json")
    replies = []

    def fake_http(method, url, **kw):
        assert kw.get("ssl_context") is not None                     # the gateway's own certificate is accepted on localhost
        if url.endswith("/iserver/auth/status"):
            return {"authenticated": True, "connected": True}
        if url.endswith("/tickle"):
            return {}
        if url.endswith("/iserver/accounts"):
            return {"accounts": ["DU111", "U222"]}
        if "/trsrv/stocks" in url:
            return {"WMT": [{"contracts": [{"conid": 13824, "isUS": True}]}]}
        if url.endswith("/orders") and method == "POST":
            return [{"id": "reply-1", "message": ["Price exceeds constraint. Are you sure?"]}]
        if "/iserver/reply/" in url:
            replies.append(url)
            return [{"order_id": "555", "order_status": "PreSubmitted"}]
        raise AssertionError(url)
    monkeypatch.setattr(IB, "http", fake_http)
    paper = IB.IBKRBroker(real=False)
    assert paper._acct() == "DU111"
    real = IB.IBKRBroker(real=True)
    assert real._acct() == "U222"
    o = paper.submit_bracket("WMT", 6, 125.69, 121.33, 134.41, "atrbot-WMT-1")
    assert o.id == "555" and replies                                  # the "are you sure?" question was answered
    monkeypatch.setenv("IBKR_ACCOUNT", "DU111")
    with pytest.raises(Exception):
        IB.IBKRBroker(real=True)._acct()                              # a paper account can't be used as real money


# ---------------------------------------------------------------- picking a broker
def test_make_broker_gates_real_money(monkeypatch, tmp_path):
    import broker
    monkeypatch.setattr(broker, "real_money_unlocked", lambda: False)
    with pytest.raises(broker.LiveKeyError, match="isn't turned on"):
        broker.make_broker("tradier", True)
    monkeypatch.setenv("BROKER", "nonsense")
    assert broker.configured_broker() == ("alpaca", False)
    monkeypatch.setattr(broker, "real_money_unlocked", lambda: True)
    with pytest.raises(broker.LiveKeyError, match="no practice"):
        broker.make_broker("schwab", False)
    monkeypatch.setenv("ALPACA_LIVE_API_KEY", "PKpaper")
    monkeypatch.setenv("ALPACA_LIVE_SECRET_KEY", "x")
    with pytest.raises(broker.LiveKeyError, match="practice"):
        broker.AlpacaBroker(real=True)                                # a paper key can't be used as real money
    monkeypatch.setenv("ALPACA_LIVE_API_KEY", "AKlive")
    b = broker.AlpacaBroker(real=True)
    assert b.is_real and b.trading_url == broker.LIVE_URL


# ---------------------------------------------------------------- real-money rules in the bot
class RealBroker:
    is_real, name = True, "Test broker"


def _real_market(tmp_path, monkeypatch, now, **kw):
    b = _market(tmp_path, monkeypatch, now, **kw)
    b.is_real, b.name = True, "Test broker"
    monkeypatch.setattr(C, "REAL_MONEY_CAP", 2000.0)
    monkeypatch.setattr(C, "REAL_DAILY_LOSS_DOLLARS", 50.0)
    monkeypatch.setattr(C, "REAL_RISK_PCT", 0.5)
    monkeypatch.setattr(C, "ASK_BEFORE_BUY", False)
    return b


def test_real_money_cap_limits_what_the_bot_spends(tmp_path, monkeypatch):
    now = datetime(2026, 12, 3, 10, 0, tzinfo=CT)
    b = _real_market(tmp_path, monkeypatch, now)
    s = bot.run_once(b)
    assert s["real"] and s["placed"]
    spent = sum(q * px for _, q, px, *_ in b.submitted)
    assert spent <= 2000.0
    monkeypatch.setattr(C, "REAL_MONEY_CAP", 0.0)
    b2 = _real_market(tmp_path, monkeypatch, now)
    monkeypatch.setattr(C, "REAL_MONEY_CAP", 0.0)
    assert "set the most" in bot.run_once(b2)["halt"]


def test_real_money_leaves_your_own_stocks_alone(tmp_path, monkeypatch):
    now = datetime(2026, 12, 3, 10, 0, tzinfo=CT)
    mine = {"symbol": "AAA", "qty": 1000, "avg_entry": 10, "price": 50, "market_value": 50_000, "unrealized_pl": 40_000}
    b = _real_market(tmp_path, monkeypatch, now, positions=[mine])
    s = bot.run_once(b)
    # a big holding with no stop of yours doesn't use up the bot's limit or get "protected", and isn't bought more of
    assert "AAA" not in [x[0] for x in b.submitted] and "leaves your own" in s["skipped"]["AAA"]
    assert s["placed"]


def test_real_money_daily_loss_in_dollars(tmp_path, monkeypatch):
    now = datetime(2026, 12, 3, 10, 0, tzinfo=CT)
    b = _real_market(tmp_path, monkeypatch, now, equity=99_940, last_equity=100_000)
    assert "stop-for-the-day" in bot.run_once(b)["halt"]


def test_real_money_asks_before_buying(tmp_path, monkeypatch):
    now = datetime(2026, 12, 3, 10, 0, tzinfo=CT)
    b = _real_market(tmp_path, monkeypatch, now)
    monkeypatch.setattr(C, "ASK_BEFORE_BUY", True)
    asked = []
    s = bot.run_once(b, approve=asked.append)
    assert asked and not b.submitted and s["queued"] == [p["symbol"] for p in asked]
    assert all(p["value"] <= 2000 for p in asked)
    # already waiting: not asked again
    asked2 = []
    bot.run_once(b, approve=asked2.append, waiting_approval={p["symbol"] for p in asked})
    assert not {p["symbol"] for p in asked} & {p["symbol"] for p in asked2}


# ---------------------------------------------------------------- the app's connect and approve steps
def _engine(app, tmp_path, monkeypatch, broker=None):
    monkeypatch.setattr(app, "ENV_FILE", tmp_path / ".env")
    monkeypatch.setattr(app, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(app.Engine, "_monitor", lambda self: None)
    for k in ("BROKER", "BROKER_MODE", "TRADIER_TOKEN", "TRADIER_ACCOUNT"):
        monkeypatch.delenv(k, raising=False)
    return app.Engine(broker, app.load_settings())


def test_connect_requires_typed_confirmation_for_real_money(tmp_path, monkeypatch):
    import app
    e = _engine(app, tmp_path, monkeypatch)
    monkeypatch.setattr(app, "real_money_unlocked", lambda: False)
    with pytest.raises(ValueError, match="isn't available"):
        app.connect_start(e, {"broker": "tradier", "mode": "real", "token": "t", "confirm": "REAL MONEY"})
    monkeypatch.setattr(app, "real_money_unlocked", lambda: True)
    with pytest.raises(ValueError, match="type REAL MONEY"):
        app.connect_start(e, {"broker": "tradier", "mode": "real", "token": "t", "confirm": "yes"})

    class FakeTradier:
        key, name, is_real = "tradier", "Tradier", True

        def storage_key(self):
            return "tradier_real"

        def account(self):
            return {"equity": 5000.0}
    monkeypatch.setattr(app, "make_broker", lambda key, real: FakeTradier())
    (tmp_path / ".env").write_text("ALPACA_API_KEY=PKOLD\nALPACA_SECRET_KEY=old\n")
    r = app.connect_start(e, {"broker": "tradier", "mode": "real", "token": "t", "confirm": "real money"})
    assert r["ok"] and e.broker.is_real and e.settings["real_money_on"] and e.settings["watch_only"]
    env = (tmp_path / ".env").read_text()
    assert "ALPACA_API_KEY=PKOLD" in env and "TRADIER_TOKEN=t" in env and "BROKER=tradier" in env and "BROKER_MODE=real" in env
    assert (tmp_path / ".env.backup").exists()
    with pytest.raises(ValueError, match="real-money key"):
        app.connect_start(e, {"broker": "alpaca", "mode": "real", "key": "PKx", "secret": "s", "confirm": "REAL MONEY"})


def test_start_refuses_real_money_until_turned_on(tmp_path, monkeypatch):
    import app
    real = type("B", (), {"is_real": True, "name": "Tradier", "key": "tradier"})()
    e = _engine(app, tmp_path, monkeypatch, real)
    monkeypatch.setattr(app.bot, "claim_trading_lock", lambda: True)
    with pytest.raises(RuntimeError, match="REAL MONEY"):
        e.start()


def test_answer_approval(tmp_path, monkeypatch):
    import app
    placed = []

    class B:
        is_real, name, key = True, "Tradier", "tradier"

        def clock(self):
            return {"is_open": True, "now": datetime(2026, 12, 3, 10, 0, tzinfo=CT)}

        def submit_bracket(self, *a):
            placed.append(a)
            return Order("o1", a[-1], a[0], "buy", "limit", "new", a[1], 0, a[2], None, None, None)
    e = _engine(app, tmp_path, monkeypatch, B())
    monkeypatch.setattr(app.bot, "TRADE_LOG", tmp_path / "trade_log.csv")
    e.settings.update(real_money_on=True, watch_only=False)
    plan = {"symbol": "WMT", "shares": 6, "entry": 125.69, "stop": 121.33, "target": 134.41, "risk": 26.2, "value": 754.1,
            "coid": "atrbot-WMT-1", "row": {"symbol": "WMT", "reason": "dip"}, "reason": "dip"}
    e._ask_approval(plan)
    assert "WMT" in e.approvals and e.events[-1]["kind"] == "approve"
    r = e.answer_approval("WMT", True)
    assert r["placed"] and placed[0][0] == "WMT" and "approved by you" in (tmp_path / "trade_log.csv").read_text()
    e._ask_approval(plan)
    assert e.answer_approval("WMT", False)["placed"] is False and len(placed) == 1
    e._ask_approval(plan)
    e.approvals["WMT"]["expires"] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    with pytest.raises(ValueError, match="expired"):
        e.answer_approval("WMT", True)


def test_check_now_only_looks_when_real_money_is_off(tmp_path, monkeypatch):
    import app
    real = type("B", (), {"is_real": True, "name": "Tradier", "key": "tradier"})()
    e = _engine(app, tmp_path, monkeypatch, real)
    e.settings.update(watch_only=False, real_money_on=False)
    seen = {}

    def fake_run(broker, dry_run=False, **kw):
        seen["dry"] = dry_run
        return {"placed": [], "orders": [], "cancelled": [], "skipped": {}, "setups": [], "halt": "x", "dry_run": dry_run, "queued": []}
    monkeypatch.setattr(app.bot, "run_once", fake_run)
    monkeypatch.setattr(app, "describe", lambda s: [])
    monkeypatch.setattr(app, "scan_results", lambda s, w: None)
    e._check()
    assert seen["dry"] is True
    e.settings["real_money_on"] = True
    e._check()
    assert seen["dry"] is False


def test_times_with_long_fractions_keep_their_time_zone():
    """Alpaca's clock sends New York time with nanoseconds and an offset. Losing the offset made the bot
    think it was 5 hours earlier and skip the morning (Dec 10, 2026)."""
    from brokers_common import parse_iso
    from datetime import timezone
    t = parse_iso("2026-12-11T09:02:28.933591234-05:00")
    assert t.astimezone(timezone.utc).hour == 14 and t.microsecond == 933591
    assert parse_iso("2026-12-03T15:00:00.123456789Z").utcoffset().total_seconds() == 0
    assert parse_iso("2026-12-03T15:00:00.5+0000").microsecond == 500000
