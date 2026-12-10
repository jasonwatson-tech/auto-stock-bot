"""
Interactive Brokers connection (Beta, Advanced: built from IBKR's Web API documentation).

For personal accounts IBKR requires its "Client Portal Gateway", a small Java
program from IBKR that runs on the same computer. The person starts it, signs in
at https://localhost:5000 in their browser, and the bot talks to IBKR through it.
IBKR signs the gateway out about once a day, so expect to sign in again daily.

Practice (paper) accounts at IBKR have numbers starting with D; real ones don't.
The app checks the account number matches the mode you chose.

.env:  BROKER=ibkr  BROKER_MODE=practice|real  IBKR_GATEWAY=https://localhost:5000  IBKR_ACCOUNT=(optional)
"""
from __future__ import annotations

import json
import os
import ssl
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

from brokers_common import BaseBroker, BrokerError, Order, SetupError, http, num, parse_iso, price_str

HERE = Path(__file__).resolve().parent
CONIDS = HERE / "ibkr_conids.json"
HISTORY = HERE / "ibkr_order_history.json"

STATUS = {"presubmitted": "held", "submitted": "new", "pendingsubmit": "accepted", "pendingcancel": "new",
          "filled": "filled", "cancelled": "canceled", "inactive": "rejected", "apicancelled": "canceled"}
TYPES = {"lmt": "limit", "limit": "limit", "stp": "stop", "stop": "stop", "stop limit": "stop", "stp lmt": "stop",
         "mkt": "market", "market": "market"}


def _local_ssl(url: str):
    """The gateway uses its own certificate on this computer; accept it for localhost only."""
    host = urllib.parse.urlparse(url).hostname or ""
    if host in ("localhost", "127.0.0.1", "::1"):
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx
    return None


def _load(p, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return default


class IBKRBroker(BaseBroker):
    key = "ibkr"
    name = "Interactive Brokers"

    def __init__(self, real: bool = False):
        self.is_real = bool(real)
        super().__init__()
        self.base = (os.getenv("IBKR_GATEWAY") or "https://localhost:5000").rstrip("/") + "/v1/api"
        self.ctx = _local_ssl(self.base)
        self.account_id = os.getenv("IBKR_ACCOUNT", "").strip() or None
        self._conids = _load(CONIDS, {})

    def _req(self, method, path, params=None, body=None):
        return http(method, self.base + path, params=params, body=body, broker=self.name, ssl_context=self.ctx, timeout=30)

    def status(self) -> dict:
        try:
            s = self._req("GET", "/iserver/auth/status") or {}
        except BrokerError as e:
            if e.status == 0:
                return {"running": False, "authenticated": False}
            raise
        return {"running": True, "authenticated": bool(s.get("authenticated")), "connected": bool(s.get("connected"))}

    def _ready(self):
        st = self.status()
        if not st["running"]:
            raise SetupError("IBKR's Client Portal Gateway isn't running on this computer. Start it, then sign in at https://localhost:5000.")
        if not st["authenticated"]:
            raise SetupError("Sign in to IBKR's gateway at https://localhost:5000 (IBKR signs it out about once a day).")
        try:
            self._req("POST", "/tickle")
        except BrokerError:
            pass

    def _acct(self):
        if not self.account_id:
            self._ready()
            res = self._req("GET", "/iserver/accounts") or {}
            accts = res.get("accounts") or []
            want = [a for a in accts if str(a).upper().startswith("D") != self.is_real]
            if not want:
                kind = "real-money" if self.is_real else "paper (practice)"
                raise SetupError(f"No {kind} account in this IBKR login. Paper accounts start with D.")
            self.account_id = str(want[0])
        elif str(self.account_id).upper().startswith("D") == self.is_real:
            raise SetupError("This IBKR account doesn't match the money mode you chose (paper accounts start with D).")
        return self.account_id

    def conid(self, symbol) -> int:
        if symbol in self._conids:
            return self._conids[symbol]
        res = self._req("GET", "/trsrv/stocks", {"symbols": symbol}) or {}
        for item in res.get(symbol) or []:
            for c in item.get("contracts") or []:
                if c.get("isUS", True):
                    self._conids[symbol] = int(c["conid"])
                    try:
                        CONIDS.write_text(json.dumps(self._conids), encoding="utf-8")
                    except OSError:
                        pass
                    return self._conids[symbol]
        raise BrokerError(404, f"IBKR doesn't recognize {symbol}", self.name)

    # ---- account ----------------------------------------------------------
    def account(self):
        a = self._acct()
        s = self._req("GET", f"/portfolio/{a}/summary") or {}
        amt = lambda k: num((s.get(k) or {}).get("amount"))  # noqa: E731
        equity = amt("netliquidation") or 0.0
        return {"equity": equity, "last_equity": self._with_last_equity(equity, amt("previousdayequitywithloanvalue")),
                "buying_power": amt("buyingpower") or amt("availablefunds") or 0.0, "cash": amt("totalcashvalue") or 0.0,
                "blocked": False, "number": a}

    def positions(self):
        a = self._acct()
        out = []
        for p in self._req("GET", f"/portfolio/{a}/positions/0") or []:
            if p.get("assetClass") not in (None, "STK"):
                continue
            qty = num(p.get("position")) or 0.0
            if not qty:
                continue
            sym = p.get("ticker") or str(p.get("contractDesc", "")).split(" ")[0]
            self._conids.setdefault(sym, int(p["conid"])) if p.get("conid") else None
            px = num(p.get("mktPrice")) or 0.0
            entry = num(p.get("avgPrice")) or num(p.get("avgCost")) or 0.0
            out.append({"symbol": sym, "qty": qty, "avg_entry": entry, "price": px, "market_value": num(p.get("mktValue")) or qty * px,
                        "unrealized_pl": num(p.get("unrealizedPnl")) if p.get("unrealizedPnl") is not None else (px - entry) * qty})
        return out

    # ---- orders -------------------------------------------------------------
    def _one(self, o) -> Order:
        side = "buy" if str(o.get("side", "")).upper().startswith("B") else "sell"
        typ = TYPES.get(str(o.get("orderType") or o.get("origOrderType") or "").lower(), "limit")
        status = STATUS.get(str(o.get("status", "")).lower().replace("_", ""), str(o.get("status", "")).lower())
        if status == "held" and side == "buy":
            status = "accepted"
        filled = num(o.get("filledQuantity")) or 0.0
        qty = num(o.get("totalSize")) or (filled + (num(o.get("remainingQuantity")) or 0.0))
        if status in ("new", "held") and 0 < filled < qty:
            status = "partially_filled"
        px = num(o.get("price"))
        aux = num(o.get("auxPrice")) or num(o.get("stop_price"))
        return Order(id=str(o.get("orderId")), client_order_id=o.get("order_ref") or o.get("cOID") or "",
                     symbol=o.get("ticker", ""), side=side, type=typ, status=status, qty=qty, filled_qty=filled,
                     limit_price=px if typ == "limit" else None, stop_price=(aux or px) if typ == "stop" else None,
                     submitted_at=parse_iso(o.get("lastExecutionTime_r")) if o.get("lastExecutionTime_r") else None,
                     filled_at=parse_iso(o.get("lastExecutionTime_r")) if filled else None,
                     filled_avg_price=num(o.get("avgPrice")) if filled else None)

    def _remember(self, orders: list[Order]):
        """IBKR only lists today's orders, so finished ones are kept here for the trade history."""
        hist = _load(HISTORY, {})
        changed = False
        for o in orders:
            if o.status in ("filled", "canceled", "expired", "rejected") and o.id not in hist:
                d = o.__dict__.copy()
                for k in ("submitted_at", "filled_at"):
                    d[k] = d[k].isoformat() if d[k] else None
                hist[o.id] = d
                changed = True
        if changed:
            try:
                HISTORY.write_text(json.dumps(dict(list(hist.items())[-3000:])), encoding="utf-8")
            except OSError:
                pass
        return hist

    def orders(self, status: str, after: datetime | None = None) -> list[Order]:
        self._acct()
        res = self._req("GET", "/iserver/account/orders", {"force": "false"}) or {}
        live = [self._one(o) for o in res.get("orders") or []]
        if status == "open":
            return [o for o in live if o.status in ("new", "held", "accepted", "partially_filled")]
        hist = self._remember(live)
        ids = {o.id for o in live}
        for d in hist.values():
            if d["id"] not in ids:
                d = dict(d, submitted_at=parse_iso(d["submitted_at"]), filled_at=parse_iso(d["filled_at"]))
                live.append(Order(**d))
        if after:
            live = [o for o in live if (o.filled_at or o.submitted_at or datetime.now(timezone.utc)) >= after]
        if status == "closed":
            live = [o for o in live if o.status in ("filled", "canceled", "expired", "rejected")]
        return sorted(live, key=lambda o: o.filled_at or o.submitted_at or datetime.min.replace(tzinfo=timezone.utc), reverse=True)

    def _submit(self, orders: list[dict]):
        """Sends orders and answers IBKR's 'are you sure?' questions (for example price warnings)."""
        res = self._req("POST", f"/iserver/account/{self._acct()}/orders", body={"orders": orders})
        for _ in range(6):
            items = res if isinstance(res, list) else [res]
            ask = next((x for x in items if isinstance(x, dict) and x.get("id") and x.get("message")), None)
            if not ask:
                break
            res = self._req("POST", f"/iserver/reply/{ask['id']}", body={"confirmed": True})
        items = res if isinstance(res, list) else [res]
        err = next((x.get("error") for x in items if isinstance(x, dict) and x.get("error")), None)
        if err:
            raise BrokerError(400, err, self.name)
        return items

    def _leg(self, conid, coid, side, otype, qty, price, parent=None, oca=False):
        o = {"acctId": self._acct(), "conid": conid, "cOID": coid, "orderType": otype, "side": side,
             "tif": "GTC", "quantity": int(qty), "price": float(price_str(price))}
        if parent:
            o["parentId"] = parent
        if oca:
            o["isSingleGroup"] = True
        return o

    def submit_bracket(self, symbol, qty, limit, stop, target, client_order_id) -> Order:
        c = self.conid(symbol)
        items = self._submit([self._leg(c, client_order_id, "BUY", "LMT", qty, limit),
                              self._leg(c, client_order_id + "-T", "SELL", "LMT", qty, target, parent=client_order_id),
                              self._leg(c, client_order_id + "-S", "SELL", "STP", qty, stop, parent=client_order_id)])
        oid = next((str(x.get("order_id")) for x in items if isinstance(x, dict) and x.get("order_id")), client_order_id)
        return Order(id=oid, client_order_id=client_order_id, symbol=symbol, side="buy", type="limit", status="new", qty=int(qty),
                     filled_qty=0.0, limit_price=limit, stop_price=None, submitted_at=datetime.now(timezone.utc), filled_at=None)

    def submit_protection(self, symbol, qty, stop, target) -> Order:
        import config as C
        c = self.conid(symbol)
        base = f"{C.ORDER_TAG}-protect-{symbol}-{int(time.time())}"
        items = self._submit([self._leg(c, base + "-T", "SELL", "LMT", qty, target, oca=True),
                              self._leg(c, base + "-S", "SELL", "STP", qty, stop, oca=True)])
        oid = next((str(x.get("order_id")) for x in items if isinstance(x, dict) and x.get("order_id")), base)
        return Order(id=oid, client_order_id=base, symbol=symbol, side="sell", type="stop", status="new", qty=int(qty),
                     filled_qty=0.0, limit_price=None, stop_price=stop, submitted_at=datetime.now(timezone.utc), filled_at=None)

    def cancel(self, order_id: str):
        self._req("DELETE", f"/iserver/account/{self._acct()}/order/{order_id}")

    def replace_stop(self, order_id: str, new_stop: float) -> Order:
        old = next((o for o in self.orders("open") if o.id == str(order_id)), None)
        if not old:
            raise BrokerError(404, "that stop order isn't open any more", self.name)
        res = self._req("POST", f"/iserver/account/{self._acct()}/order/{order_id}",
                        body={"conid": self.conid(old.symbol), "orderType": "STP", "side": "SELL", "tif": "GTC",
                              "quantity": int(old.qty), "price": float(price_str(new_stop))})
        for _ in range(6):
            items = res if isinstance(res, list) else [res]
            ask = next((x for x in items if isinstance(x, dict) and x.get("id") and x.get("message")), None)
            if not ask:
                break
            res = self._req("POST", f"/iserver/reply/{ask['id']}", body={"confirmed": True})
        old.stop_price = new_stop
        return old

    def close_position(self, symbol: str) -> Order:
        pos = next((p for p in self.positions() if p["symbol"] == symbol), None)
        if not pos:
            raise BrokerError(404, f"no {symbol} shares to sell", self.name)
        import config as C
        coid = f"{C.ORDER_TAG}-sell-{symbol}-{int(time.time())}"
        o = {"acctId": self._acct(), "conid": self.conid(symbol), "cOID": coid, "orderType": "MKT", "side": "SELL",
             "tif": "DAY", "quantity": int(pos["qty"])}
        self._submit([o])
        return Order(id=coid, client_order_id=coid, symbol=symbol, side="sell", type="market", status="new", qty=pos["qty"],
                     filled_qty=0.0, limit_price=None, stop_price=None, submitted_at=datetime.now(timezone.utc), filled_at=None)

    # ---- market data ----------------------------------------------------------
    def latest_prices(self, symbols) -> dict[str, float]:
        self._ready()
        conids = {}
        for s in symbols:
            try:
                conids[self.conid(s)] = s
            except BrokerError:
                pass
        out = {}
        ids = list(conids)
        for attempt in range(2):   # IBKR's first snapshot call often comes back empty
            for i in range(0, len(ids), 50):
                rows = self._req("GET", "/iserver/marketdata/snapshot",
                                 {"conids": ",".join(str(x) for x in ids[i:i + 50]), "fields": "31"}) or []
                for r in rows:
                    p = num(str(r.get("31", "")).lstrip("CH"))
                    if p and r.get("conid") in conids:
                        out[conids[r["conid"]]] = p
            if len(out) == len(conids):
                break
            time.sleep(1)
        return out

    def daily_bars(self, symbols, start: datetime, end: datetime) -> dict[str, list[dict]]:
        self._ready()
        years = max(1, min(5, int((end - start).days / 365) + 1))
        out = {}
        for s in symbols:
            try:
                c = self.conid(s)
            except BrokerError:
                continue
            res = self._req("GET", "/iserver/marketdata/history", {"conid": c, "period": f"{years}y", "bar": "1d",
                                                                   "outsideRth": "false"}) or {}
            rows = [{"t": parse_iso(b["t"]), "open": num(b.get("o")), "high": num(b.get("h")), "low": num(b.get("l")),
                     "close": num(b.get("c")), "volume": num(b.get("v")) or 0} for b in res.get("data") or []]
            rows = [r for r in rows if r["close"] is not None and start <= r["t"] < end]
            if rows:
                out[s] = sorted(rows, key=lambda r: r["t"])
        return out
