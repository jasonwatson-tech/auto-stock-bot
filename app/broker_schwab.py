"""
Charles Schwab connection (Beta: built from Schwab's Trader API documentation).

Schwab only lets an app reach accounts through each person's OWN developer app
(Trader API - Individual), so every user:
  1. signs up at developer.schwab.com with their Schwab login,
  2. asks for "Trader API - Individual" and creates an app with the callback URL
     https://127.0.0.1:8182 (Schwab requires https),
  3. pastes the app key and secret into Auto Stock Bot, signs in on Schwab's page, and
     pastes the address Schwab sends them to (that page itself won't load; that's expected).

Schwab sign-ins last 7 days; after that the person signs in again.
There are no practice accounts, so a Schwab connection is always real money.

.env:  BROKER=schwab  BROKER_MODE=real  SCHWAB_APP_KEY=...  SCHWAB_APP_SECRET=...  SCHWAB_ACCOUNT=(optional, last digits)
Sign-in tokens are kept in schwab_tokens.json next to the app (never uploaded).
"""
from __future__ import annotations

import base64
import json
import os
import threading
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path

from brokers_common import BaseBroker, BrokerError, Order, SetupError, TagStore, http, num, parse_iso, price_str

HERE = Path(__file__).resolve().parent
TOKENS = HERE / "schwab_tokens.json"
AUTH_URL = "https://api.schwabapi.com/v1/oauth/authorize"
TOKEN_URL = "https://api.schwabapi.com/v1/oauth/token"
TRADER = "https://api.schwabapi.com/trader/v1"
MARKET = "https://api.schwabapi.com/marketdata/v1"
DEFAULT_CALLBACK = "https://127.0.0.1:8182"
LOGIN_DAYS = 7

STATUS = {"WORKING": "new", "QUEUED": "new", "ACCEPTED": "new", "NEW": "new", "PENDING_ACTIVATION": "new",
          "AWAITING_PARENT_ORDER": "held", "AWAITING_CONDITION": "held", "AWAITING_STOP_CONDITION": "held",
          "AWAITING_MANUAL_REVIEW": "accepted", "AWAITING_UR_OUT": "accepted", "AWAITING_RELEASE_TIME": "held",
          "PENDING_ACKNOWLEDGEMENT": "accepted", "PENDING_REPLACE": "pending_replace", "PENDING_CANCEL": "new",
          "PENDING_RECALL": "new", "FILLED": "filled", "CANCELED": "canceled", "REPLACED": "canceled",
          "EXPIRED": "expired", "REJECTED": "rejected"}
TYPES = {"LIMIT": "limit", "STOP": "stop", "STOP_LIMIT": "stop", "MARKET": "market", "TRAILING_STOP": "stop"}
_lock = threading.Lock()


def callback_url() -> str:
    return (os.getenv("SCHWAB_CALLBACK") or DEFAULT_CALLBACK).strip()


def login_url(app_key: str) -> str:
    return AUTH_URL + "?" + urllib.parse.urlencode({"client_id": app_key, "redirect_uri": callback_url()})


def _basic(app_key, app_secret):
    return "Basic " + base64.b64encode(f"{app_key}:{app_secret}".encode()).decode()


def _save_tokens(data):
    tmp = TOKENS.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    tmp.replace(TOKENS)


def load_tokens() -> dict:
    try:
        return json.loads(TOKENS.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}


def code_from_pasted(text: str) -> str:
    """Pulls the sign-in code out of the address the person pastes (or a bare code)."""
    text = (text or "").strip()
    if "code=" in text:
        q = urllib.parse.parse_qs(urllib.parse.urlparse(text).query)
        code = (q.get("code") or [""])[0]
    else:
        code = urllib.parse.unquote(text)
    if not code:
        raise ValueError("That address doesn't contain a sign-in code. Copy the whole address from the browser's address bar.")
    return code


def finish_login(app_key: str, app_secret: str, pasted: str) -> dict:
    """Swaps the code for sign-in tokens and saves them."""
    code = code_from_pasted(pasted)
    res = http("POST", TOKEN_URL, headers={"Authorization": _basic(app_key, app_secret)},
               form={"grant_type": "authorization_code", "code": code, "redirect_uri": callback_url()}, broker="Schwab")
    now = time.time()
    data = {"access_token": res["access_token"], "refresh_token": res["refresh_token"],
            "access_expires": now + int(res.get("expires_in") or 1800) - 60,
            "login_at": now, "login_expires": now + LOGIN_DAYS * 86400}
    with _lock:
        _save_tokens(data)
    return data


def login_status() -> dict:
    t = load_tokens()
    if not t.get("refresh_token"):
        return {"signed_in": False, "expires": None, "days_left": 0}
    left = (t.get("login_expires", 0) - time.time()) / 86400
    return {"signed_in": left > 0, "expires": datetime.fromtimestamp(t.get("login_expires", 0), timezone.utc).isoformat(),
            "days_left": round(max(0.0, left), 1)}


class SchwabBroker(BaseBroker):
    key = "schwab"
    name = "Schwab"
    is_real = True

    def __init__(self):
        super().__init__()
        self.app_key = os.getenv("SCHWAB_APP_KEY", "").strip()
        self.app_secret = os.getenv("SCHWAB_APP_SECRET", "").strip()
        if not self.app_key or not self.app_secret:
            raise SetupError("SCHWAB_APP_KEY / SCHWAB_APP_SECRET are missing from the .env file.")
        if not load_tokens().get("refresh_token"):
            raise SetupError("Sign in to Schwab first.")
        self.tags = TagStore("schwab")
        self._hash = None
        self._number = None

    # ---- sign-in ----------------------------------------------------------
    def _token(self) -> str:
        with _lock:
            t = load_tokens()
            if time.time() < t.get("access_expires", 0) and t.get("access_token"):
                return t["access_token"]
            if time.time() > t.get("login_expires", 0):
                raise SetupError("Your Schwab sign-in has expired (Schwab requires signing in every 7 days). Sign in again.")
            try:
                res = http("POST", TOKEN_URL, headers={"Authorization": _basic(self.app_key, self.app_secret)},
                           form={"grant_type": "refresh_token", "refresh_token": t["refresh_token"]}, broker="Schwab")
            except BrokerError as e:
                if e.status in (400, 401):
                    raise SetupError("Schwab ended the sign-in. Sign in again.") from None
                raise
            t["access_token"] = res["access_token"]
            t["access_expires"] = time.time() + int(res.get("expires_in") or 1800) - 60
            if res.get("refresh_token"):
                t["refresh_token"] = res["refresh_token"]
            _save_tokens(t)
            return t["access_token"]

    def _req(self, method, url, params=None, body=None, want_headers=False):
        return http(method, url, headers={"Authorization": f"Bearer {self._token()}"}, params=params, body=body,
                    broker=self.name, want_headers=want_headers)

    def login_days_left(self) -> float:
        return login_status()["days_left"]

    def _acct(self):
        if not self._hash:
            rows = self._req("GET", TRADER + "/accounts/accountNumbers") or []
            want = os.getenv("SCHWAB_ACCOUNT", "").strip()
            pick = next((r for r in rows if want and str(r["accountNumber"]).endswith(want)), rows[0] if rows else None)
            if not pick:
                raise BrokerError(404, "no accounts are linked to this Schwab app", self.name)
            self._hash, self._number = pick["hashValue"], str(pick["accountNumber"])
        return self._hash

    # ---- account ----------------------------------------------------------
    def _account_raw(self):
        return (self._req("GET", f"{TRADER}/accounts/{self._acct()}", {"fields": "positions"}) or {}).get("securitiesAccount") or {}

    def account(self):
        a = self._account_raw()
        cur, init = a.get("currentBalances") or {}, a.get("initialBalances") or {}
        equity = num(cur.get("liquidationValue")) or num(init.get("liquidationValue")) or 0.0
        last = num(init.get("liquidationValue")) or num(init.get("accountValue"))
        bp = num(cur.get("buyingPower")) or num(cur.get("cashAvailableForTrading")) or num(cur.get("availableFunds")) or 0.0
        return {"equity": equity, "last_equity": self._with_last_equity(equity, last), "buying_power": bp,
                "cash": num(cur.get("cashBalance")) or 0.0,
                "blocked": bool(a.get("isClosingOnlyRestricted")), "number": "···" + (self._number or "")[-4:]}

    def positions(self):
        out = []
        for p in self._account_raw().get("positions") or []:
            inst = p.get("instrument") or {}
            if inst.get("assetType") not in ("EQUITY", "COLLECTIVE_INVESTMENT", "ETF", None):
                continue
            qty = (num(p.get("longQuantity")) or 0.0) - (num(p.get("shortQuantity")) or 0.0)
            if not qty:
                continue
            mv = num(p.get("marketValue")) or 0.0
            entry = num(p.get("averagePrice")) or 0.0
            px = mv / qty if qty else entry
            out.append({"symbol": inst.get("symbol", ""), "qty": qty, "avg_entry": entry, "price": px, "market_value": mv,
                        "unrealized_pl": num(p.get("longOpenProfitLoss")) if p.get("longOpenProfitLoss") is not None else (px - entry) * qty})
        return out

    # ---- orders -------------------------------------------------------------
    def _one(self, o, tag) -> Order:
        leg = (o.get("orderLegCollection") or [{}])[0]
        side = "buy" if str(leg.get("instruction", "")).upper().startswith("BUY") else "sell"
        typ = TYPES.get(str(o.get("orderType", "")).upper(), str(o.get("orderType", "")).lower())
        qty, filled = num(o.get("quantity")) or 0.0, num(o.get("filledQuantity")) or 0.0
        status = STATUS.get(str(o.get("status", "")).upper(), str(o.get("status", "")).lower())
        if status == "new" and 0 < filled < qty:
            status = "partially_filled"
        fills = [(num(x.get("price")), num(x.get("quantity"))) for act in o.get("orderActivityCollection") or []
                 for x in act.get("executionLegs") or []]
        fq = sum(q or 0 for _, q in fills)
        avg = sum((p or 0) * (q or 0) for p, q in fills) / fq if fq else None
        return Order(id=str(o["orderId"]), client_order_id=tag, symbol=(leg.get("instrument") or {}).get("symbol", ""),
                     side=side, type=typ, status=status, qty=qty, filled_qty=filled,
                     limit_price=num(o.get("price")) if typ == "limit" else None,
                     stop_price=num(o.get("stopPrice")) if typ == "stop" else None,
                     submitted_at=parse_iso(o.get("enteredTime")),
                     filled_at=parse_iso(o.get("closeTime")) if filled else None, filled_avg_price=avg)

    def _flatten(self, rows, tags, parent_tag="") -> list[Order]:
        out = []
        for o in rows:
            tag = tags.get(str(o.get("orderId", ""))) or parent_tag
            if o.get("orderLegCollection"):
                out.append(self._one(o, tag))
            out += self._flatten(o.get("childOrderStrategies") or [], tags, tag)
        return out

    def orders(self, status: str, after: datetime | None = None) -> list[Order]:
        now = datetime.now(timezone.utc)
        start = after or (now - timedelta(days=100))
        start = max(start, now - timedelta(days=364))
        fmt = "%Y-%m-%dT%H:%M:%S.000Z"
        rows = self._req("GET", f"{TRADER}/accounts/{self._acct()}/orders",
                         {"fromEnteredTime": start.strftime(fmt), "toEnteredTime": (now + timedelta(minutes=5)).strftime(fmt),
                          "maxResults": 3000}) or []
        out = self._flatten(rows, self.tags.all())
        if status == "open":
            out = [o for o in out if o.status in ("new", "held", "accepted", "partially_filled", "pending_replace")]
        elif status == "closed":
            out = [o for o in out if o.status in ("filled", "canceled", "expired", "rejected")]
        return sorted(out, key=lambda o: o.submitted_at or datetime.min.replace(tzinfo=timezone.utc), reverse=True)

    @staticmethod
    def _single(symbol, qty, instruction, order_type, price=None, stop=None, duration="GOOD_TILL_CANCEL"):
        o = {"orderType": order_type, "session": "NORMAL", "duration": duration, "orderStrategyType": "SINGLE",
             "orderLegCollection": [{"instruction": instruction, "quantity": int(qty),
                                     "instrument": {"symbol": symbol, "assetType": "EQUITY"}}]}
        if price is not None:
            o["price"] = price_str(price)
        if stop is not None:
            o["stopPrice"] = price_str(stop)
        return o

    def _place(self, spec, tag, symbol, qty, side, typ, limit=None, stop=None) -> Order:
        _, headers = self._req("POST", f"{TRADER}/accounts/{self._acct()}/orders", body=spec, want_headers=True)
        loc = headers.get("Location") or headers.get("location") or ""
        oid = loc.rstrip("/").rsplit("/", 1)[-1] if loc else ""
        if not oid:
            raise BrokerError(0, "Schwab didn't say which order it created", self.name)
        self.tags.put(oid, tag)
        return Order(id=oid, client_order_id=tag, symbol=symbol, side=side, type=typ, status="new", qty=qty, filled_qty=0.0,
                     limit_price=limit, stop_price=stop, submitted_at=datetime.now(timezone.utc), filled_at=None)

    def submit_bracket(self, symbol, qty, limit, stop, target, client_order_id) -> Order:
        spec = self._single(symbol, qty, "BUY", "LIMIT", price=limit)
        spec["orderStrategyType"] = "TRIGGER"
        spec["childOrderStrategies"] = [{"orderStrategyType": "OCO", "childOrderStrategies": [
            self._single(symbol, qty, "SELL", "LIMIT", price=target),
            self._single(symbol, qty, "SELL", "STOP", stop=stop)]}]
        return self._place(spec, client_order_id, symbol, int(qty), "buy", "limit", limit=limit)

    def submit_protection(self, symbol, qty, stop, target) -> Order:
        import config as C
        tag = f"{C.ORDER_TAG}-protect-{symbol}-{int(datetime.now().timestamp())}"
        spec = {"orderStrategyType": "OCO", "childOrderStrategies": [
            self._single(symbol, qty, "SELL", "LIMIT", price=target),
            self._single(symbol, qty, "SELL", "STOP", stop=stop)]}
        return self._place(spec, tag, symbol, int(qty), "sell", "stop", stop=stop)

    def cancel(self, order_id: str):
        self._req("DELETE", f"{TRADER}/accounts/{self._acct()}/orders/{order_id}")

    def replace_stop(self, order_id: str, new_stop: float) -> Order:
        old = next((o for o in self.orders("open") if o.id == str(order_id)), None)
        if not old:
            raise BrokerError(404, "that stop order isn't open any more", self.name)
        spec = self._single(old.symbol, old.qty, "SELL", "STOP", stop=new_stop)
        _, headers = self._req("PUT", f"{TRADER}/accounts/{self._acct()}/orders/{order_id}", body=spec, want_headers=True)
        loc = headers.get("Location") or headers.get("location") or ""
        new_id = loc.rstrip("/").rsplit("/", 1)[-1] if loc else str(order_id)
        if old.client_order_id:
            self.tags.put(new_id, old.client_order_id)
        return Order(id=new_id, client_order_id=old.client_order_id, symbol=old.symbol, side="sell", type="stop", status="new",
                     qty=old.qty, filled_qty=0.0, limit_price=None, stop_price=new_stop,
                     submitted_at=datetime.now(timezone.utc), filled_at=None)

    def close_position(self, symbol: str) -> Order:
        pos = next((p for p in self.positions() if p["symbol"] == symbol), None)
        if not pos:
            raise BrokerError(404, f"no {symbol} shares to sell", self.name)
        import config as C
        tag = f"{C.ORDER_TAG}-sell-{symbol}-{int(datetime.now().timestamp())}"
        return self._place(self._single(symbol, pos["qty"], "SELL", "MARKET", duration="DAY"), tag, symbol, pos["qty"], "sell", "market")

    # ---- market data ----------------------------------------------------------
    def latest_prices(self, symbols) -> dict[str, float]:
        out = {}
        for i in range(0, len(symbols), 200):
            res = self._req("GET", MARKET + "/quotes", {"symbols": ",".join(symbols[i:i + 200]), "fields": "quote"}) or {}
            for sym, v in res.items():
                q = (v or {}).get("quote") or {}
                p = num(q.get("lastPrice")) or num(q.get("mark")) or num(q.get("closePrice"))
                if p:
                    out[sym] = p
        return out

    def daily_bars(self, symbols, start: datetime, end: datetime) -> dict[str, list[dict]]:
        out = {}
        for sym in symbols:
            res = self._req("GET", MARKET + "/pricehistory", {
                "symbol": sym, "periodType": "year", "frequencyType": "daily", "frequency": 1,
                "startDate": int(start.timestamp() * 1000), "endDate": int(end.timestamp() * 1000),
                "needExtendedHoursData": "false"}) or {}
            rows = [{"t": parse_iso(c["datetime"]), "open": num(c.get("open")), "high": num(c.get("high")),
                     "low": num(c.get("low")), "close": num(c.get("close")), "volume": num(c.get("volume")) or 0}
                    for c in res.get("candles") or [] if c.get("close") is not None]
            rows = [r for r in rows if r["t"] < end]
            if rows:
                out[sym] = sorted(rows, key=lambda r: r["t"])
        return out
