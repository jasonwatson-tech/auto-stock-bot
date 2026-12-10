"""
Webull connection (built from Webull's OpenAPI documentation; tested on a paperTrade account Dec 10 2026).

Each user applies for Trading API access on Webull's website (not the app) and
gets an App Key and App Secret. Auto Stock Bot then asks Webull for a sign-in
token, which the person approves in the Webull phone app within 5 minutes
(Menu > Messages > OpenAPI Notifications). The token lasts until it goes unused
for 15 days. Practice uses Webull's sandbox (tokens there need no approval).

Every request is signed with the App Secret (HMAC-SHA256); the secret itself is
never sent.

.env:  BROKER=webull  BROKER_MODE=practice|real  WEBULL_APP_KEY=...  WEBULL_APP_SECRET=...  WEBULL_ACCOUNT=(optional)
The sign-in token is kept in webull_token.json next to the app (never uploaded).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
import urllib.parse
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import logging

from brokers_common import BaseBroker, BrokerError, Order, SetupError, http, num, parse_iso, price_str

HERE = Path(__file__).resolve().parent
TOKEN_FILE = HERE / "webull_token.json"
HOSTS = {True: "api.webull.com", False: "api.sandbox.webull.com"}
log = logging.getLogger("atrbot")

STATUS = {"PENDING": "new", "SUBMITTED": "new", "PARTIAL_FILLED": "partially_filled", "FILLED": "filled",
          "CANCELLED": "canceled", "CANCELED": "canceled", "FAILED": "rejected", "EXPIRED": "expired"}
TYPES = {"LIMIT": "limit", "MARKET": "market", "STOP_LOSS": "stop", "STOP_LOSS_LIMIT": "stop", "TRAILING_STOP_LOSS": "stop"}


def sign(path: str, query: dict, body: str | None, app_key: str, app_secret: str, host: str,
         timestamp: str, nonce: str, algorithm: str = "HMAC-SHA256") -> str:
    """Webull's request signature (see their Signature page; checked against their worked example)."""
    parts = dict(query or {})
    parts.update({"x-app-key": app_key, "x-signature-algorithm": algorithm, "x-signature-version": "1.0",
                  "x-signature-nonce": nonce, "x-timestamp": timestamp, "host": host})
    str1 = "&".join(f"{k}={parts[k]}" for k in sorted(parts))
    str3 = f"{path}&{str1}"
    if body:
        if algorithm == "HMAC-SHA256":
            str3 += "&" + hashlib.sha256(body.encode()).hexdigest().upper()
        else:
            str3 += "&" + hashlib.md5(body.encode()).hexdigest().upper()
    encoded = urllib.parse.quote(str3, safe="")
    digest = hashlib.sha256 if algorithm == "HMAC-SHA256" else hashlib.sha1
    mac = hmac.new((app_secret + "&").encode(), encoded.encode(), digest).digest()
    return base64.b64encode(mac).decode()


def load_token() -> dict:
    try:
        return json.loads(TOKEN_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}


def save_token(data: dict):
    TOKEN_FILE.write_text(json.dumps(data), encoding="utf-8")


class WebullClient:
    """Just the signed requests, so the sign-in step can use them before a broker exists."""

    def __init__(self, real: bool, app_key: str, app_secret: str):
        self.real, self.app_key, self.app_secret = real, app_key, app_secret
        self.host = HOSTS[bool(real)]

    def request(self, method, path, query=None, body=None, token=None):
        query = {k: str(v) for k, v in (query or {}).items() if v is not None}
        raw = json.dumps(body, separators=(",", ":")) if body is not None else None
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        nonce = uuid.uuid4().hex
        headers = {"x-app-key": self.app_key, "x-timestamp": ts, "x-signature-version": "1.0",
                   "x-signature-algorithm": "HMAC-SHA256", "x-signature-nonce": nonce, "x-version": "v2",
                   "x-signature": sign(path, query, raw, self.app_key, self.app_secret, self.host, ts, nonce)}
        if token:
            headers["x-access-token"] = token
        url = f"https://{self.host}{path}"
        return http(method, url, headers=headers, params=query, body=raw, broker="Webull")

    def create_token(self) -> dict:
        res = self.request("POST", "/auth/tokens/create") or {}
        data = {"token": res.get("token", ""), "status": res.get("status", "PENDING"),
                "expires_at": res.get("expires_at"), "created": time.time(), "real": self.real}
        if not data["token"]:
            raise BrokerError(0, "Webull didn't return a sign-in token", "Webull")
        save_token(data)
        return data


class WebullBroker(BaseBroker):
    key = "webull"
    name = "Webull"
    beta = False      # tested on a Webull paperTrade account, Dec 10 2026

    def __init__(self, real: bool = False):
        self.is_real = bool(real)
        super().__init__()
        key, secret = os.getenv("WEBULL_APP_KEY", "").strip(), os.getenv("WEBULL_APP_SECRET", "").strip()
        if not key or not secret:
            raise SetupError("WEBULL_APP_KEY / WEBULL_APP_SECRET are missing from the .env file.")
        self.client = WebullClient(self.is_real, key, secret)
        tok = load_token()
        if not tok.get("token") or bool(tok.get("real")) != self.is_real:
            raise SetupError("Sign in to Webull first.")
        self.token = tok["token"]
        self.account_id = os.getenv("WEBULL_ACCOUNT", "").strip() or None
        self._backup = None

    def _req(self, method, path, query=None, body=None):
        try:
            return self.client.request(method, path, query, body, token=self.token)
        except BrokerError as e:
            if e.status == 401 and "permission" not in str(e).lower():
                raise SetupError("Webull needs you to sign in again (approve the request in the Webull app).") from None
            raise

    def _acct(self):
        if not self.account_id:
            rows = self._req("GET", "/trading/accounts/list") or []
            rows = rows if isinstance(rows, list) else rows.get("data") or []
            pick = next((r for r in rows if str(r.get("account_class", "")).startswith("INDIVIDUAL")), rows[0] if rows else None)
            if not pick:
                raise BrokerError(404, "no stock account found", self.name)
            self.account_id = str(pick["account_id"])
            self._number = str(pick.get("account_number") or "")
        return self.account_id

    # ---- account ----------------------------------------------------------
    def account(self):
        b = self._req("GET", "/trading/assets/balances/get", {"account_id": self._acct()}) or {}
        usd = next((a for a in b.get("account_currency_assets") or [] if a.get("currency") == "USD"), {})
        equity = num(b.get("total_net_liquidation_value")) or num(usd.get("net_liquidation_value")) or 0.0
        day = num(b.get("total_day_profit_loss"))
        return {"equity": equity, "last_equity": self._with_last_equity(equity, equity - day if day is not None else None),
                "buying_power": num(usd.get("buying_power")) or num(usd.get("day_buying_power")) or 0.0,
                "cash": num(b.get("total_cash_balance")) or num(usd.get("cash_balance")) or 0.0, "blocked": False,
                "number": "···" + (getattr(self, "_number", "") or self.account_id or "")[-4:]}

    def positions(self):
        rows = self._req("GET", "/trading/assets/positions/list", {"account_id": self._acct()}) or []
        rows = rows if isinstance(rows, list) else rows.get("data") or []
        out = []
        for p in rows:
            if p.get("instrument_type") not in (None, "EQUITY"):
                continue
            qty, entry = num(p.get("quantity")) or 0.0, num(p.get("cost_price")) or 0.0
            if not qty:
                continue
            px = num(p.get("last_price")) or entry
            out.append({"symbol": p.get("symbol", ""), "qty": qty, "avg_entry": entry, "price": px, "market_value": qty * px,
                        "unrealized_pl": num(p.get("unrealized_profit_loss")) if p.get("unrealized_profit_loss") is not None else (px - entry) * qty})
        return out

    # ---- orders -------------------------------------------------------------
    @staticmethod
    def _time(v):
        if v in (None, ""):
            return None
        if isinstance(v, str) and v.isdigit():
            v = int(v)
        return parse_iso(v)

    def _one(self, o, combo) -> Order:
        side = "buy" if str(o.get("side", "")).upper() == "BUY" else "sell"
        typ = TYPES.get(str(o.get("order_type", "")).upper(), str(o.get("order_type", "")).lower())
        status = STATUS.get(str(o.get("status", "")).upper(), str(o.get("status", "")).lower())
        if status == "new" and side == "sell" and combo in ("STOP_PROFIT", "STOP_LOSS") and str(o.get("status")).upper() == "PENDING":
            status = "held"
        filled = num(o.get("filled_quantity")) or 0.0
        coid = o.get("client_order_id") or ""
        return Order(id=coid or str(o.get("order_id", "")), client_order_id=coid, symbol=o.get("symbol", ""), side=side,
                     type=typ, status=status, qty=num(o.get("total_quantity")) or 0.0, filled_qty=filled,
                     limit_price=num(o.get("limit_price")) if typ == "limit" else None,
                     stop_price=num(o.get("stop_price")) if typ == "stop" else None,
                     submitted_at=self._time(o.get("place_time_at") or o.get("place_time")),
                     filled_at=self._time(o.get("filled_time_at") or o.get("filled_time")) if filled else None,
                     filled_avg_price=num(o.get("filled_price")) if filled else None)

    def _list(self, path, query):
        out, key = [], None
        for _ in range(20):
            q = dict(query, pagination_key=key) if key else dict(query)
            res = self._req("GET", path, q) or {}
            for grp in (res.get("data") if isinstance(res, dict) else res) or []:
                combo = grp.get("combo_type")
                for o in grp.get("orders") or []:
                    out.append(self._one(o, o.get("combo_type") or combo))
            key = res.get("pagination_key") if isinstance(res, dict) else None
            if not key:
                break
        return out

    def orders(self, status: str, after: datetime | None = None) -> list[Order]:
        if status == "open":
            return self._list("/trading/orders/open-orders/list", {"account_id": self._acct()})
        now = datetime.now(timezone.utc)
        start = after or (now - timedelta(days=100))
        rows = self._list("/trading/orders/historical-orders/list", {
            "account_id": self._acct(), "start_time": start.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
            "end_time": (now + timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%S.000Z")})
        if status == "closed":
            rows = [o for o in rows if o.status in ("filled", "canceled", "expired", "rejected")]
        return sorted(rows, key=lambda o: o.submitted_at or datetime.min.replace(tzinfo=timezone.utc), reverse=True)

    @staticmethod
    def _leg(coid, combo, symbol, qty, side, order_type, limit=None, stop=None, tif="GTC"):
        o = {"client_order_id": coid[:32], "combo_type": combo, "instrument_type": "EQUITY", "entrust_type": "QTY",
             "market": "US", "symbol": symbol, "side": side, "order_type": order_type, "time_in_force": tif,
             "quantity": str(int(qty)), "support_trading_session": "CORE"}
        if limit is not None:
            o["limit_price"] = price_str(limit)
        if stop is not None:
            o["stop_price"] = price_str(stop)
        return o

    def _place(self, legs, combo_id=None):
        body = {"account_id": self._acct(), "new_orders": legs}
        if combo_id:
            body["client_combo_order_id"] = combo_id[:32]
        return self._req("POST", "/trading/orders/place", body=body) or {}

    def submit_bracket(self, symbol, qty, limit, stop, target, client_order_id) -> Order:
        base = client_order_id[:29]
        legs = [self._leg(base, "MASTER", symbol, qty, "BUY", "LIMIT", limit=limit),
                self._leg(base + "-T", "STOP_PROFIT", symbol, qty, "SELL", "LIMIT", limit=target),
                self._leg(base + "-S", "STOP_LOSS", symbol, qty, "SELL", "STOP_LOSS", stop=stop)]
        self._place(legs, combo_id=base)
        return Order(id=base, client_order_id=base, symbol=symbol, side="buy", type="limit", status="new", qty=int(qty),
                     filled_qty=0.0, limit_price=limit, stop_price=None, submitted_at=datetime.now(timezone.utc), filled_at=None)

    def submit_protection(self, symbol, qty, stop, target) -> Order:
        import config as C
        base = f"{C.ORDER_TAG}-p-{symbol}-{int(time.time())}"[:29]
        legs = [self._leg(base + "-T", "STOP_PROFIT", symbol, qty, "SELL", "LIMIT", limit=target),
                self._leg(base + "-S", "STOP_LOSS", symbol, qty, "SELL", "STOP_LOSS", stop=stop)]
        self._place(legs, combo_id=base)
        return Order(id=base + "-S", client_order_id=base + "-S", symbol=symbol, side="sell", type="stop", status="new",
                     qty=int(qty), filled_qty=0.0, limit_price=None, stop_price=stop,
                     submitted_at=datetime.now(timezone.utc), filled_at=None)

    def cancel(self, order_id: str):
        try:
            self._req("POST", "/trading/orders/cancel", body={"account_id": self._acct(), "client_order_id": order_id})
        except BrokerError as e:
            if e.status == 417 and "no order record" in str(e).lower():
                return   # already gone (cancelling a buy also cancels its stop and target)
            raise

    def replace_stop(self, order_id: str, new_stop: float) -> Order:
        old = next((o for o in self.orders("open") if o.id == order_id), None)
        if not old:
            raise BrokerError(404, "that stop order isn't open any more", self.name)
        self._req("POST", "/trading/orders/replace", body={"account_id": self._acct(), "modify_orders": [
            {"client_order_id": order_id, "stop_price": price_str(new_stop), "quantity": str(int(old.qty))}]})
        old.stop_price = new_stop
        return old

    def close_position(self, symbol: str) -> Order:
        pos = next((p for p in self.positions() if p["symbol"] == symbol), None)
        if not pos:
            raise BrokerError(404, f"no {symbol} shares to sell", self.name)
        import config as C
        coid = f"{C.ORDER_TAG}-s-{symbol}-{int(time.time())}"[:32]
        self._place([self._leg(coid, "NORMAL", symbol, pos["qty"], "SELL", "MARKET", tif="DAY")])
        return Order(id=coid, client_order_id=coid, symbol=symbol, side="sell", type="market", status="new", qty=pos["qty"],
                     filled_qty=0.0, limit_price=None, stop_price=None, submitted_at=datetime.now(timezone.utc), filled_at=None)

    # ---- market data (Webull's own, or a free Alpaca account if Webull says no) -----
    def backup(self):
        if self._backup is None:
            from broker import AlpacaBroker
            try:
                self._backup = AlpacaBroker(real=False)
            except Exception:
                self._backup = False
        return self._backup or None

    def latest_prices(self, symbols) -> dict[str, float]:
        out = {}
        try:
            for cat in ("US_STOCK", "US_ETF"):
                todo = [s for s in symbols if s not in out]
                for i in range(0, len(todo), 100):
                    res = self._req("GET", "/market-data/stocks/snapshots/list",
                                    {"symbols": ",".join(todo[i:i + 100]), "category": cat}) or []
                    for q in res if isinstance(res, list) else res.get("result") or res.get("data") or []:
                        p = num(q.get("price")) or num(q.get("close"))
                        if p:
                            out[q["symbol"]] = p
        except BrokerError as e:
            if self.backup():
                log.info("Webull prices unavailable (%s); using Alpaca's free data instead", e)
                return self.backup().latest_prices(symbols)
            raise
        log.info("Prices from Webull for %d of %d stocks", len(out), len(symbols))
        return out

    def daily_bars(self, symbols, start: datetime, end: datetime) -> dict[str, list[dict]]:
        out: dict[str, list[dict]] = {}
        try:
            for cat in ("US_STOCK", "US_ETF"):
                todo = [s for s in symbols if s not in out]
                for i in range(0, len(todo), 20):
                    res = self._req("POST", "/market-data/stocks/bars/list", body={
                        "symbols": todo[i:i + 20], "category": cat, "timespan": "D", "count": 1200,
                        "real_time_required": False}) or []
                    groups = res if isinstance(res, list) else res.get("result") or res.get("data") or []
                    for g in groups:
                        rows = []
                        for b in g.get("result") or g.get("bars") or []:
                            t = parse_iso(b.get("time"))
                            if t and start <= t < end and num(b.get("close")) is not None:
                                rows.append({"t": t, "open": num(b["open"]), "high": num(b["high"]), "low": num(b["low"]),
                                             "close": num(b["close"]), "volume": num(b.get("volume")) or 0})
                        if rows:
                            out[g.get("symbol")] = sorted(rows, key=lambda r: r["t"])
        except BrokerError as e:
            if self.backup():
                log.info("Webull daily bars unavailable (%s); using Alpaca's free data instead", e)
                return self.backup().daily_bars(symbols, start, end)
            raise
        log.info("Daily bars from Webull for %d of %d stocks", len(out), len(symbols))
        return out

    def news(self, symbol, limit=6):
        return self.backup().news(symbol, limit) if self.backup() else []
