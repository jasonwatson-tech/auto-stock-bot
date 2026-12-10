"""
Connections to brokers, using only Python's built-in tools (no add-on packages).

Alpaca lives in this file. The other brokers live in broker_tradier.py,
broker_schwab.py, broker_webull.py and broker_ibkr.py. make_broker() picks the
one named in the .env file, so the rest of the app never needs to know which
broker it's talking to.

Real money is OFF unless a file named ALLOW_REAL_MONEY sits next to this file
(the public download doesn't include it), and even then the person has to turn
it on in the app by typing a confirmation.
"""
from __future__ import annotations

import os
import urllib.parse
from datetime import datetime, timedelta, timezone

import config as C
from brokers_common import (ACTIVE, BaseBroker, BrokerError, Order, SetupError, http, num as _num,
                            parse_iso, price_str as _price)

HERE = os.path.dirname(os.path.abspath(__file__))

PAPER_URL = "https://paper-api.alpaca.markets/v2"
LIVE_URL = "https://api.alpaca.markets/v2"
TRADING_URL = PAPER_URL   # kept for older code and tests
DATA_URL = "https://data.alpaca.markets/v2"
NEWS_URL = "https://data.alpaca.markets/v1beta1/news"


class LiveKeyError(SetupError):
    """Missing keys, or keys for an account the app isn't allowed to use."""


class AlpacaError(BrokerError):
    def __init__(self, status, message):
        super().__init__(status, message, "Alpaca")


def parse_time(s):
    return parse_iso(s)


def real_money_unlocked() -> bool:
    """Real-money trading is possible only in a copy that has the ALLOW_REAL_MONEY file."""
    return os.path.exists(os.path.join(HERE, "ALLOW_REAL_MONEY"))


def _order(o: dict) -> Order:
    return Order(
        id=o["id"],
        client_order_id=o.get("client_order_id") or "",
        symbol=o["symbol"],
        side=o["side"],
        type=o.get("order_type") or o.get("type") or "",
        status=o["status"],
        qty=_num(o.get("qty")) or 0.0,
        filled_qty=_num(o.get("filled_qty")) or 0.0,
        limit_price=_num(o.get("limit_price")),
        stop_price=_num(o.get("stop_price")),
        submitted_at=parse_time(o.get("submitted_at")),
        filled_at=parse_time(o.get("filled_at")),
        filled_avg_price=_num(o.get("filled_avg_price")),
    )


class AlpacaBroker(BaseBroker):
    key = "alpaca"
    name = "Alpaca"
    beta = False
    supports_news = True

    def __init__(self, real: bool = False):
        self.is_real = bool(real)
        if self.is_real and not real_money_unlocked():
            raise LiveKeyError("Real-money trading isn't turned on in this copy of the app.")
        prefix = "ALPACA_LIVE_" if self.is_real else "ALPACA_"
        self.trading_url = LIVE_URL if self.is_real else PAPER_URL
        token = os.getenv(prefix + "OAUTH_TOKEN", "").strip()
        super().__init__()
        if token:  # connected with "Connect with Alpaca"
            self.headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
            return
        key = os.getenv(prefix + "API_KEY", "").strip()
        secret = os.getenv(prefix + "SECRET_KEY", "").strip()
        if not key or not secret:
            raise LiveKeyError(f"{prefix}API_KEY / {prefix}SECRET_KEY are missing from the .env file.")
        # Alpaca paper keys start with "PK"; live (real-money) keys start with "AK".
        if not self.is_real and not key.startswith("PK"):
            raise LiveKeyError(
                "This key does not look like a PAPER key (paper keys start with 'PK'). "
                "The bot only runs on the paper account and will not start."
            )
        if self.is_real and key.startswith("PK"):
            raise LiveKeyError("That's a practice (paper) key. Real-money keys start with AK.")
        self.headers = {"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret, "Accept": "application/json"}

    # ---- web requests ----------------------------------------------------
    def _request(self, method, url, params=None, body=None):
        try:
            return http(method, url, headers=self.headers, params=params, body=body, broker="Alpaca")
        except BrokerError as e:
            msg = str(e).split(": ", 1)[-1]
            if e.status in (401, 403) and "data.alpaca" not in url:
                msg += " (check that you connected the right Alpaca account)"
            raise AlpacaError(e.status, msg) from None

    def _trading(self, method, path, params=None, body=None):
        return self._request(method, self.trading_url + path, params, body)

    def _data(self, path, params):
        return self._request("GET", DATA_URL + path, params)

    # ---- account -------------------------------------------------------
    def clock(self):
        c = self._trading("GET", "/clock")
        return {"is_open": c["is_open"], "now": parse_time(c["timestamp"]),
                "next_open": parse_time(c["next_open"]), "next_close": parse_time(c["next_close"])}

    def account(self):
        a = self._trading("GET", "/account")
        equity = float(a["equity"])
        self.equity_log.record(equity)
        return {
            "equity": equity,
            "last_equity": float(a["last_equity"]),
            "buying_power": float(a["buying_power"]),
            "cash": float(a.get("cash") or 0),
            "blocked": bool(a.get("trading_blocked") or a.get("account_blocked")),
            "number": a.get("account_number", ""),
        }

    def positions(self):
        return [
            {
                "symbol": p["symbol"],
                "qty": float(p["qty"]),
                "avg_entry": float(p["avg_entry_price"]),
                "price": float(p["current_price"]),
                "market_value": float(p["market_value"]),
                "unrealized_pl": float(p["unrealized_pl"]),
            }
            for p in self._trading("GET", "/positions")
        ]

    def portfolio_history(self, period="3M"):
        """Daily account value, for the chart."""
        h = self._trading("GET", "/account/portfolio/history", {"period": period, "timeframe": "1D"})
        return [{"t": t, "equity": e} for t, e in zip(h.get("timestamp") or [], h.get("equity") or []) if e]

    # ---- orders --------------------------------------------------------
    ACTIVE = ACTIVE

    def orders(self, status: str, after: datetime | None = None) -> list[Order]:
        if status != "open":
            raw, until = [], None
            for _ in range(10):  # pages of 500, newest first
                page = self._trading("GET", "/orders", {"status": status, "limit": 500, "nested": "true", "direction": "desc",
                                                        "after": after.isoformat() if after else None, "until": until})
                raw += page
                if len(page) < 500:
                    break
                until = page[-1]["submitted_at"]
            return self._flatten(raw, None)
        # Alpaca's open-orders list leaves out a bracket order's stop-loss while it is
        # "held" (waiting, paired with the profit target). Those stops only show up as
        # legs of the original buy order, so recent orders are read too.
        raw = self._trading("GET", "/orders", {"status": "open", "limit": 500, "nested": "false"})
        since = datetime.now(timezone.utc) - timedelta(days=100)  # GTC orders expire after about 90 days
        raw += self._trading("GET", "/orders", {"status": "all", "limit": 500, "nested": "true",
                                                "direction": "desc", "after": since.isoformat()})
        return self._flatten(raw, self.ACTIVE)

    @staticmethod
    def _flatten(raw, keep):
        out, seen = [], set()
        for o in raw:
            for x in [o] + list(o.get("legs") or []):
                if x["id"] in seen:
                    continue
                seen.add(x["id"])
                if keep is None or x["status"] in keep:
                    out.append(_order(x))
        return out

    def submit_bracket(self, symbol, qty, limit, stop, target, client_order_id) -> Order:
        body = {
            "symbol": symbol,
            "qty": str(int(qty)),
            "side": "buy",
            "type": "limit",
            "time_in_force": "gtc",  # so the stop and target stay in place overnight
            "limit_price": _price(limit),
            "order_class": "bracket",
            "take_profit": {"limit_price": _price(target)},
            "stop_loss": {"stop_price": _price(stop)},
            "client_order_id": client_order_id,
        }
        return _order(self._trading("POST", "/orders", body=body))

    def submit_protection(self, symbol, qty, stop, target) -> Order:
        """For shares already owned: a safety stop and a profit target linked
        together (an OCO order: when one fills, Alpaca cancels the other)."""
        body = {
            "symbol": symbol,
            "qty": str(int(qty)),
            "side": "sell",
            "type": "limit",
            "time_in_force": "gtc",
            "order_class": "oco",
            "take_profit": {"limit_price": _price(target)},
            "stop_loss": {"stop_price": _price(stop)},
            "client_order_id": f"{C.ORDER_TAG}-protect-{symbol}-{int(datetime.now().timestamp())}",
        }
        return _order(self._trading("POST", "/orders", body=body))

    def cancel(self, order_id: str):
        self._trading("DELETE", f"/orders/{order_id}")

    def replace_stop(self, order_id: str, new_stop: float) -> Order:
        """Moves an existing stop order (used only to raise a stop, never to lower it)."""
        return _order(self._trading("PATCH", f"/orders/{order_id}", body={"stop_price": _price(new_stop)}))

    def close_position(self, symbol: str) -> Order:
        """Sells all shares of one stock at the market price (queued for the next open if the market is closed)."""
        return _order(self._trading("DELETE", f"/positions/{urllib.parse.quote(symbol)}"))

    def close_all(self):
        """Cancels every open order and sells every stock at the market price."""
        return self._trading("DELETE", "/positions", {"cancel_orders": "true"})

    # ---- market data ---------------------------------------------------
    def daily_bars(self, symbols, start: datetime, end: datetime) -> dict[str, list[dict]]:
        """Completed daily bars, oldest first. Tries the full-market (SIP) feed,
        which free accounts may use for data older than 15 minutes, then IEX."""
        last_err = None
        for feed in ("sip", "iex"):
            try:
                return self._bars(symbols, start, end, feed)
            except AlpacaError as e:
                last_err = e
        raise last_err

    def intraday_bars(self, symbol, timeframe, start: datetime, end: datetime) -> list[dict]:
        """5-minute or 1-hour candles for the big chart. IEX first (live for free accounts), then SIP."""
        last_err = None
        for feed in ("iex", "sip"):
            try:
                rows = self._bars([symbol], start, end, feed, timeframe).get(symbol) or []
                if rows:
                    return rows
            except AlpacaError as e:
                last_err = e
        if last_err:
            raise last_err
        return []

    def _bars(self, symbols, start, end, feed, timeframe="1Day"):
        out: dict[str, list[dict]] = {}
        token = None
        while True:
            res = self._data("/stocks/bars", {
                "symbols": ",".join(symbols), "timeframe": timeframe,
                "start": start.isoformat(), "end": end.isoformat(),
                "adjustment": "all", "feed": feed, "limit": 10000, "page_token": token,
            })
            for sym, rows in (res.get("bars") or {}).items():
                out.setdefault(sym, []).extend(
                    {"t": parse_time(b["t"]), "open": b["o"], "high": b["h"], "low": b["l"],
                     "close": b["c"], "volume": b["v"]}
                    for b in rows
                )
            token = res.get("next_page_token")
            if not token:
                break
        for rows in out.values():
            rows.sort(key=lambda b: b["t"])
        return out

    def asset(self, symbol) -> dict:
        a = self._trading("GET", f"/assets/{urllib.parse.quote(symbol)}")
        return {"symbol": a["symbol"], "name": a.get("name") or symbol, "exchange": a.get("exchange", ""),
                "tradable": bool(a.get("tradable")), "status": a.get("status", ""), "class": a.get("class", "")}

    def calendar(self, start, end) -> list[dict]:
        """Trading days between two dates, with open/close times (Eastern). Missing weekdays are holidays."""
        rows = self._trading("GET", "/calendar", {"start": start.isoformat(), "end": end.isoformat()})
        return [{"date": r["date"], "open": r["open"], "close": r["close"]} for r in rows or []]

    def news(self, symbol, limit=6) -> list[dict]:
        res = self._request("GET", NEWS_URL, {"symbols": symbol, "limit": limit, "sort": "desc"})
        return [{"headline": n.get("headline", ""), "summary": n.get("summary", ""), "url": n.get("url", ""),
                 "source": n.get("source", ""), "time": n.get("created_at", "")} for n in (res.get("news") or [])]

    def latest_prices(self, symbols) -> dict[str, float]:
        res = self._data("/stocks/trades/latest", {"symbols": ",".join(symbols), "feed": C.DATA_FEED})
        return {s: float(t["p"]) for s, t in (res.get("trades") or {}).items()}


# ---------------------------------------------------------------------------
# Which brokers exist, and picking the one in .env
# ---------------------------------------------------------------------------
BROKERS = {
    "alpaca": {"name": "Alpaca", "practice": True, "real": True, "beta": False,
               "how": "One click, or paste API keys."},
    "schwab": {"name": "Charles Schwab", "practice": False, "real": True, "beta": True,
               "how": "Your own free Schwab developer app key. Sign in again every 7 days."},
    "webull": {"name": "Webull", "practice": True, "real": True, "beta": False,
               "how": "App Key and Secret from Webull's Developer Console. Practice keys come in minutes."},
    "tradier": {"name": "Tradier", "practice": True, "real": True, "beta": True,
                "how": "One access token from your Tradier account."},
    "ibkr": {"name": "Interactive Brokers", "practice": True, "real": True, "beta": True, "advanced": True,
             "how": "Needs IBKR's Client Portal Gateway (a Java program) running on this computer."},
}


def configured_broker() -> tuple[str, bool]:
    """(broker key, real money?) from the .env settings."""
    key = (os.getenv("BROKER") or "alpaca").strip().lower()
    if key not in BROKERS:
        key = "alpaca"
    real = (os.getenv("BROKER_MODE") or "practice").strip().lower() == "real"
    return key, real


def make_broker(key: str | None = None, real: bool | None = None):
    """Creates the broker connection named in .env (or the one given)."""
    k0, r0 = configured_broker()
    key = key or k0
    real = r0 if real is None else real
    if real and not real_money_unlocked():
        raise LiveKeyError("Real-money trading isn't turned on in this copy of the app.")
    if key == "alpaca":
        return AlpacaBroker(real=real)
    if key == "tradier":
        from broker_tradier import TradierBroker
        return TradierBroker(real=real)
    if key == "schwab":
        from broker_schwab import SchwabBroker
        if not real:
            raise LiveKeyError("Schwab has no practice accounts through its API. Use real money, or pick another broker.")
        return SchwabBroker()
    if key == "webull":
        from broker_webull import WebullBroker
        return WebullBroker(real=real)
    if key == "ibkr":
        from broker_ibkr import IBKRBroker
        return IBKRBroker(real=real)
    raise LiveKeyError(f"Unknown broker {key!r}.")


def load_env(path):
    """Reads KEY=value lines from the .env file into the environment."""
    try:
        with open(path, encoding="utf-8-sig") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    except FileNotFoundError:
        pass
