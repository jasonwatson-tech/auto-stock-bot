"""
Talks to Alpaca's web API using only Python's built-in tools (no add-on
packages). This is the only file that talks to Alpaca, and it can only
reach the PAPER (practice) account.
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import config as C

TRADING_URL = "https://paper-api.alpaca.markets/v2"  # paper only, hard-coded
DATA_URL = "https://data.alpaca.markets/v2"
NEWS_URL = "https://data.alpaca.markets/v1beta1/news"


class LiveKeyError(RuntimeError):
    pass


class AlpacaError(RuntimeError):
    def __init__(self, status, message):
        super().__init__(f"Alpaca error {status}: {message}")
        self.status = status


@dataclass
class Order:
    id: str
    client_order_id: str
    symbol: str
    side: str          # "buy" / "sell"
    type: str          # "limit", "stop", ...
    status: str
    qty: float
    filled_qty: float
    limit_price: float | None
    stop_price: float | None
    submitted_at: datetime | None
    filled_at: datetime | None
    filled_avg_price: float | None = None


def parse_time(s):
    """Alpaca times look like 2026-12-03T15:00:00.123456789Z."""
    if not s:
        return None
    s = s.replace("Z", "+00:00")
    m = re.match(r"^(.*\.\d{6})\d*(.*)$", s)  # Python wants at most 6 decimal places
    if m:
        s = m.group(1) + m.group(2)
    return datetime.fromisoformat(s)


def _num(x):
    return None if x in (None, "") else float(x)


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


def _price(x: float) -> str:
    return f"{x:.2f}"


class AlpacaBroker:
    def __init__(self):
        token = os.getenv("ALPACA_OAUTH_TOKEN", "").strip()
        if token:  # connected with "Connect with Alpaca"; every request still goes to the PAPER address
            self.headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
            return
        key = os.getenv("ALPACA_API_KEY", "").strip()
        secret = os.getenv("ALPACA_SECRET_KEY", "").strip()
        if not key or not secret:
            raise LiveKeyError("ALPACA_API_KEY / ALPACA_SECRET_KEY are missing from the .env file.")
        # Alpaca paper keys start with "PK"; live (real-money) keys start with "AK".
        if not key.startswith("PK"):
            raise LiveKeyError(
                "This key does not look like a PAPER key (paper keys start with 'PK'). "
                "The bot only runs on the paper account and will not start."
            )
        self.headers = {"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret, "Accept": "application/json"}

    # ---- web requests ----------------------------------------------------
    def _request(self, method, url, params=None, body=None):
        if params:
            params = {k: v for k, v in params.items() if v is not None}
            url += "?" + urllib.parse.urlencode(params)
        data = None
        headers = dict(self.headers)
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            text = e.read().decode(errors="replace")
            try:
                text = json.loads(text).get("message", text)
            except ValueError:
                pass
            if e.code in (401, 403) and "data.alpaca" not in url:
                text += " (check the keys in your .env file are your PAPER keys)"
            raise AlpacaError(e.code, text) from None
        return json.loads(raw) if raw else None

    def _trading(self, method, path, params=None, body=None):
        return self._request(method, TRADING_URL + path, params, body)

    def _data(self, path, params):
        return self._request("GET", DATA_URL + path, params)

    # ---- account -------------------------------------------------------
    def clock(self):
        c = self._trading("GET", "/clock")
        return {"is_open": c["is_open"], "now": parse_time(c["timestamp"]),
                "next_open": parse_time(c["next_open"]), "next_close": parse_time(c["next_close"])}

    def account(self):
        a = self._trading("GET", "/account")
        return {
            "equity": float(a["equity"]),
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
    # Statuses of orders that are still working at Alpaca
    ACTIVE = {"new", "held", "accepted", "partially_filled", "pending_new",
              "accepted_for_bidding", "pending_replace", "calculated"}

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

    def _bars(self, symbols, start, end, feed):
        out: dict[str, list[dict]] = {}
        token = None
        while True:
            res = self._data("/stocks/bars", {
                "symbols": ",".join(symbols), "timeframe": "1Day",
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
