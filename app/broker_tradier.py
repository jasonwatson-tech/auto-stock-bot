"""
Tradier connection (Beta: built from Tradier's documentation).

Sign-in: one access token from the person's Tradier account (web.tradier.com,
Settings > API Access). Practice uses Tradier's sandbox (paper money, prices
15 minutes late); real money uses api.tradier.com.

.env:  BROKER=tradier   BROKER_MODE=practice|real   TRADIER_TOKEN=...   TRADIER_ACCOUNT=(optional)
"""
from __future__ import annotations

import os
import re
from datetime import datetime, timedelta, timezone

from brokers_common import (BaseBroker, BrokerError, Order, SetupError, as_list, http, num, parse_iso,
                            price_str)

LIVE = "https://api.tradier.com/v1"
SANDBOX = "https://sandbox.tradier.com/v1"

STATUS = {"open": "new", "partially_filled": "partially_filled", "filled": "filled", "expired": "expired",
          "canceled": "canceled", "pending": "held", "rejected": "rejected", "error": "rejected",
          "calculated": "accepted", "accepted_for_bidding": "accepted"}
TYPES = {"market": "market", "limit": "limit", "stop": "stop", "stop_limit": "stop"}


def items(res, outer, inner) -> list:
    """Tradier wraps lists like {"orders": {"order": [...]}}; an empty list comes back as "null"."""
    box = (res or {}).get(outer) if isinstance(res, dict) else None
    return as_list(box.get(inner)) if isinstance(box, dict) else []


def tag_for(coid: str) -> str:
    """Tradier tags allow letters, numbers and dashes only."""
    return re.sub(r"[^A-Za-z0-9-]", "-", coid)[:255]


class TradierBroker(BaseBroker):
    key = "tradier"
    name = "Tradier"

    def __init__(self, real: bool = False, token: str | None = None, account: str | None = None):
        self.is_real = bool(real)
        super().__init__()
        self.base = LIVE if self.is_real else SANDBOX
        token = (token or os.getenv("TRADIER_TOKEN", "")).strip()
        if not token:
            raise SetupError("TRADIER_TOKEN is missing from the .env file.")
        self.headers = {"Authorization": f"Bearer {token}"}
        self.account_id = (account or os.getenv("TRADIER_ACCOUNT", "")).strip() or None
        self._parent: dict[str, str] = {}

    def _get(self, path, params=None):
        return http("GET", self.base + path, headers=self.headers, params=params, broker=self.name)

    def _send(self, method, path, form=None):
        return http(method, self.base + path, headers=self.headers, form=form, broker=self.name)

    def _acct(self):
        if not self.account_id:
            prof = (self._get("/user/profile") or {}).get("profile") or {}
            accts = [a for a in as_list(prof.get("account")) if (a.get("status") or "active").lower() == "active"]
            if not accts:
                raise BrokerError(404, "no active account found for this token", self.name)
            self.account_id = str(accts[0]["account_number"])
        return self.account_id

    # ---- account ----------------------------------------------------------
    def account(self):
        b = (self._get(f"/accounts/{self._acct()}/balances") or {}).get("balances") or {}
        equity = num(b.get("total_equity")) or 0.0
        bp = num((b.get("margin") or {}).get("stock_buying_power")) or num((b.get("cash") or {}).get("cash_available"))
        return {"equity": equity, "last_equity": self._with_last_equity(equity),
                "buying_power": bp if bp is not None else num(b.get("total_cash")) or 0.0,
                "cash": num(b.get("total_cash")) or 0.0, "blocked": False, "number": self._acct()}

    def positions(self):
        rows = items(self._get(f"/accounts/{self._acct()}/positions"), "positions", "position")
        rows = [r for r in rows if num(r.get("quantity"))]
        prices = self.latest_prices([r["symbol"] for r in rows]) if rows else {}
        out = []
        for r in rows:
            qty = num(r["quantity"])
            entry = (num(r.get("cost_basis")) or 0.0) / qty if qty else 0.0
            px = prices.get(r["symbol"], entry)
            out.append({"symbol": r["symbol"], "qty": qty, "avg_entry": entry, "price": px,
                        "market_value": qty * px, "unrealized_pl": (px - entry) * qty})
        return out

    # ---- orders -------------------------------------------------------------
    def _orders_raw(self):
        rows, page = [], 1
        while page <= 10:
            res = self._get(f"/accounts/{self._acct()}/orders", {"includeTags": "true", "page": page, "limit": 500})
            got = items(res, "orders", "order")
            rows += got
            if len(got) < 500:
                break
            page += 1
        return rows

    def _one(self, o, tag, parent_type="") -> Order:
        side = "buy" if str(o.get("side", "")).startswith("buy") else "sell"
        status = STATUS.get(str(o.get("status", "")).lower(), str(o.get("status", "")).lower())
        if status == "held" and side == "buy":
            status = "accepted"
        typ = TYPES.get(str(o.get("type", "")).lower(), str(o.get("type", "")).lower())
        filled = num(o.get("exec_quantity")) or 0.0
        return Order(
            id=str(o["id"]), client_order_id=tag or "", symbol=o.get("symbol", ""), side=side, type=typ,
            status=status, qty=num(o.get("quantity")) or 0.0, filled_qty=filled,
            limit_price=num(o.get("price")) if typ == "limit" else None,
            stop_price=num(o.get("stop_price")) if typ == "stop" else None,
            submitted_at=parse_iso(o.get("create_date")),
            filled_at=parse_iso(o.get("transaction_date")) if filled else None,
            filled_avg_price=num(o.get("avg_fill_price")) if filled else None)

    def _flatten(self, rows) -> list[Order]:
        out = []
        for o in rows:
            tag = o.get("tag") or ""
            legs = as_list(o.get("leg"))
            if legs:
                for leg in legs:
                    self._parent[str(leg["id"])] = str(o["id"])
                    out.append(self._one(leg, tag))
            else:
                out.append(self._one(o, tag))
        return out

    def orders(self, status: str, after: datetime | None = None) -> list[Order]:
        rows = self._flatten(self._orders_raw())
        if status == "open":
            return [o for o in rows if o.status in ("new", "held", "accepted", "partially_filled")]
        if after:
            rows = [o for o in rows if o.submitted_at and o.submitted_at >= after]
        if status == "closed":
            rows = [o for o in rows if o.status in ("filled", "canceled", "expired", "rejected")]
        return sorted(rows, key=lambda o: o.submitted_at or datetime.min.replace(tzinfo=timezone.utc), reverse=True)

    def _placed(self, res, coid, symbol, qty, side, typ, limit=None, stop=None) -> Order:
        oid = str(((res or {}).get("order") or {}).get("id", ""))
        if not oid:
            raise BrokerError(400, f"order wasn't accepted: {res}", self.name)
        return Order(id=oid, client_order_id=coid, symbol=symbol, side=side, type=typ, status="new", qty=qty,
                     filled_qty=0.0, limit_price=limit, stop_price=stop,
                     submitted_at=datetime.now(timezone.utc), filled_at=None)

    def submit_bracket(self, symbol, qty, limit, stop, target, client_order_id) -> Order:
        q = str(int(qty))
        form = {"class": "otoco", "duration": "gtc", "tag": tag_for(client_order_id),
                "symbol[0]": symbol, "side[0]": "buy", "quantity[0]": q, "type[0]": "limit", "price[0]": price_str(limit),
                "symbol[1]": symbol, "side[1]": "sell", "quantity[1]": q, "type[1]": "limit", "price[1]": price_str(target),
                "symbol[2]": symbol, "side[2]": "sell", "quantity[2]": q, "type[2]": "stop", "stop[2]": price_str(stop)}
        res = self._send("POST", f"/accounts/{self._acct()}/orders", form)
        return self._placed(res, tag_for(client_order_id), symbol, int(qty), "buy", "limit", limit=limit)

    def submit_protection(self, symbol, qty, stop, target) -> Order:
        import config as C
        tag = tag_for(f"{C.ORDER_TAG}-protect-{symbol}-{int(datetime.now().timestamp())}")
        q = str(int(qty))
        form = {"class": "oco", "duration": "gtc", "tag": tag,
                "symbol[0]": symbol, "side[0]": "sell", "quantity[0]": q, "type[0]": "limit", "price[0]": price_str(target),
                "symbol[1]": symbol, "side[1]": "sell", "quantity[1]": q, "type[1]": "stop", "stop[1]": price_str(stop)}
        res = self._send("POST", f"/accounts/{self._acct()}/orders", form)
        return self._placed(res, tag, symbol, int(qty), "sell", "stop", stop=stop)

    def cancel(self, order_id: str):
        target = self._parent.get(str(order_id), str(order_id))   # a linked order is cancelled as a whole
        try:
            self._send("DELETE", f"/accounts/{self._acct()}/orders/{target}")
        except BrokerError as e:
            if target != str(order_id) and e.status in (400, 404):
                self._send("DELETE", f"/accounts/{self._acct()}/orders/{order_id}")
            else:
                raise

    def replace_stop(self, order_id: str, new_stop: float) -> Order:
        self._send("PUT", f"/accounts/{self._acct()}/orders/{order_id}",
                   {"type": "stop", "stop": price_str(new_stop), "duration": "gtc"})
        for o in self.orders("open"):
            if o.id == str(order_id):
                return o
        return Order(id=str(order_id), client_order_id="", symbol="", side="sell", type="stop", status="new", qty=0,
                     filled_qty=0, limit_price=None, stop_price=new_stop, submitted_at=None, filled_at=None)

    def close_position(self, symbol: str) -> Order:
        pos = next((p for p in self.positions() if p["symbol"] == symbol), None)
        if not pos:
            raise BrokerError(404, f"no {symbol} shares to sell", self.name)
        import config as C
        tag = tag_for(f"{C.ORDER_TAG}-sell-{symbol}-{int(datetime.now().timestamp())}")
        res = self._send("POST", f"/accounts/{self._acct()}/orders",
                         {"class": "equity", "symbol": symbol, "side": "sell", "quantity": str(int(pos["qty"])),
                          "type": "market", "duration": "day", "tag": tag})
        return self._placed(res, tag, symbol, pos["qty"], "sell", "market")

    # ---- market data ----------------------------------------------------------
    def latest_prices(self, symbols) -> dict[str, float]:
        out = {}
        for i in range(0, len(symbols), 200):
            res = http("POST", self.base + "/markets/quotes", headers=self.headers,
                       form={"symbols": ",".join(symbols[i:i + 200])}, broker=self.name)
            for q in items(res, "quotes", "quote"):
                p = num(q.get("last")) or num(q.get("close")) or num(q.get("prevclose"))
                if p:
                    out[q["symbol"]] = p
        return out

    def daily_bars(self, symbols, start: datetime, end: datetime) -> dict[str, list[dict]]:
        out = {}
        last = (end - timedelta(seconds=1)).date()
        for sym in symbols:
            res = self._get("/markets/history", {"symbol": sym, "interval": "daily",
                                                 "start": start.date().isoformat(), "end": last.isoformat()})
            days = items(res, "history", "day")
            rows = []
            for d in days:
                if num(d.get("close")) is None:
                    continue
                t = datetime.fromisoformat(d["date"]).replace(tzinfo=timezone.utc) + timedelta(hours=5)
                rows.append({"t": t, "open": num(d.get("open")), "high": num(d.get("high")), "low": num(d.get("low")),
                             "close": num(d.get("close")), "volume": num(d.get("volume")) or 0})
            if rows:
                out[sym] = rows
        return out
