"""
Pieces every broker connection shares, built only from Python's built-in tools:

- web requests (JSON or form) with friendly errors,
- the US stock market calendar (holidays, half days) worked out on this computer,
  for brokers that don't offer one,
- a small daily record of the account value, for brokers that don't keep a history,
- a note of which orders the bot placed, for brokers that can't label orders.

The bot itself only ever talks to a broker through the methods of BaseBroker
(and AlpacaBroker in broker.py), so every broker looks the same to it.
"""
from __future__ import annotations

import json
import os
import ssl
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from tzutil import get_zone

HERE = Path(__file__).resolve().parent
NY = get_zone("America/New_York")


class BrokerError(RuntimeError):
    """A broker said no, or couldn't be reached. `status` is the web status code (0 = no answer)."""

    def __init__(self, status, message, broker="Broker"):
        super().__init__(f"{broker} error {status}: {message}")
        self.status = status
        self.broker = broker


class SetupError(RuntimeError):
    """The connection details are missing or not allowed (for example real money while it's turned off)."""


@dataclass
class Order:
    id: str
    client_order_id: str
    symbol: str
    side: str          # "buy" / "sell"
    type: str          # "market", "limit", "stop"
    status: str        # new, held, accepted, partially_filled, filled, canceled, expired, rejected
    qty: float
    filled_qty: float
    limit_price: float | None
    stop_price: float | None
    submitted_at: datetime | None
    filled_at: datetime | None
    filled_avg_price: float | None = None


ACTIVE = {"new", "held", "accepted", "partially_filled", "pending_new", "accepted_for_bidding",
          "pending_replace", "calculated"}


def num(x):
    try:
        return None if x in (None, "") else float(x)
    except (TypeError, ValueError):
        return None


def price_str(x: float) -> str:
    return f"{x:.2f}"


def as_list(x):
    """Some brokers send one item as an object and several as a list."""
    if x is None or x == "null":
        return []
    return x if isinstance(x, list) else [x]


# ---------------------------------------------------------------------------
# Web requests
# ---------------------------------------------------------------------------
_primed: set[str] = set()


def prime_windows_certificates(url: str) -> bool:
    """Python on Windows only trusts certificates already in Windows' store, and Windows adds some
    only when it first visits a site itself. This asks Windows (PowerShell, hidden) to visit the
    site once, which installs the missing certificate. Done at most once per site."""
    host = urllib.parse.urlparse(url).hostname or ""
    if os.name != "nt" or not host or host in _primed:
        return False
    _primed.add(host)
    try:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                        f"try {{ Invoke-WebRequest -UseBasicParsing -Method Head -TimeoutSec 20 'https://{host}/' | Out-Null }} catch {{}}"],
                       timeout=40, capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return True
    except Exception:
        return False


def _cert_problem(e) -> bool:
    return "CERTIFICATE_VERIFY_FAILED" in str(getattr(e, "reason", e))


def http(method: str, url: str, *, headers=None, params=None, body=None, form=None, broker="Broker",
         timeout=30, ssl_context=None, want_headers=False, _retry=True):
    """One web request. body= sends JSON, form= sends a web form. Returns the decoded JSON
    (or None), plus the response headers when want_headers=True."""
    if params:
        params = {k: v for k, v in params.items() if v is not None}
        if params:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params, doseq=True)
    h = {"Accept": "application/json", "User-Agent": "AutoStockBot"}
    h.update(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body, separators=(",", ":")).encode() if not isinstance(body, (bytes, str)) else (
            body.encode() if isinstance(body, str) else body)
        h.setdefault("Content-Type", "application/json")
    elif form is not None:
        data = urllib.parse.urlencode(form, doseq=True).encode()
        h.setdefault("Content-Type", "application/x-www-form-urlencoded")
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ssl_context) as r:
            raw, rh = r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        text = e.read().decode(errors="replace")
        try:
            j = json.loads(text)
            if isinstance(j, dict):
                text = (j.get("message") or j.get("error_description") or j.get("error") or j.get("errors")
                        or j.get("fault", {}).get("faultstring") or text)
                if isinstance(text, dict):
                    text = text.get("error") or json.dumps(text)
                if isinstance(text, list):
                    text = "; ".join(str(t) for t in text)
        except ValueError:
            pass
        raise BrokerError(e.code, str(text)[:400], broker) from None
    except (urllib.error.URLError, TimeoutError, ConnectionError, ssl.SSLError) as e:
        if _retry and ssl_context is None and _cert_problem(e) and prime_windows_certificates(url):
            return http(method, url.split("?")[0] if params else url, headers=headers, params=params, body=body, form=form,
                        broker=broker, timeout=timeout, want_headers=want_headers, _retry=False)
        raise BrokerError(0, f"couldn't reach {broker} ({getattr(e, 'reason', e)})", broker) from None
    out = json.loads(raw) if raw.strip() else None
    return (out, rh) if want_headers else out


def parse_iso(s):
    """Times like 2026-12-03T15:00:00.123456789Z, 2026-12-03T15:00:00+0000, or epoch milliseconds."""
    if s in (None, ""):
        return None
    if isinstance(s, (int, float)):
        return datetime.fromtimestamp(s / 1000 if s > 1e11 else s, timezone.utc)
    s = str(s).strip().replace("Z", "+00:00")
    if len(s) >= 5 and s[-5] in "+-" and s[-3] != ":":    # +0000 -> +00:00
        s = s[:-2] + ":" + s[-2:]
    if "." in s:
        head, rest = s.split(".", 1)
        n = 0
        while n < len(rest) and rest[n].isdigit():   # only the digits right after the dot, not the time zone's
            n += 1
        frac, tz = rest[:n], rest[n:]
        s = f"{head}.{frac[:6].ljust(6, '0')}{tz}"
    d = datetime.fromisoformat(s)
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# US stock market calendar (NYSE rules), for brokers that don't provide one
# ---------------------------------------------------------------------------
def _easter(y):
    a, b, c = y % 19, y // 100, y % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l_ = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l_) // 451
    month = (h + l_ - 7 * m + 114) // 31
    day = ((h + l_ - 7 * m + 114) % 31) + 1
    return date(y, month, day)


def _nth_weekday(y, month, weekday, n):
    d = date(y, month, 1)
    d += timedelta(days=(weekday - d.weekday()) % 7)
    return d + timedelta(weeks=n - 1)


def _last_weekday(y, month, weekday):
    d = date(y, month + 1, 1) - timedelta(days=1) if month < 12 else date(y, 12, 31)
    return d - timedelta(days=(d.weekday() - weekday) % 7)


def _observed(d):
    if d.weekday() == 5:
        return d - timedelta(days=1)
    if d.weekday() == 6:
        return d + timedelta(days=1)
    return d


def market_holidays(y) -> set[date]:
    hs = {
        _nth_weekday(y, 1, 0, 3),       # Martin Luther King Jr. Day
        _nth_weekday(y, 2, 0, 3),       # Presidents' Day
        _easter(y) - timedelta(days=2),  # Good Friday
        _last_weekday(y, 5, 0),         # Memorial Day
        _observed(date(y, 7, 4)),       # Independence Day
        _nth_weekday(y, 9, 0, 1),       # Labor Day
        _nth_weekday(y, 11, 3, 4),      # Thanksgiving
        _observed(date(y, 12, 25)),     # Christmas
    }
    ny = date(y, 1, 1)
    if ny.weekday() != 5:               # NYSE doesn't close the Friday before when Jan 1 is a Saturday
        hs.add(_observed(ny))
    if y >= 2022:
        hs.add(_observed(date(y, 6, 19)))  # Juneteenth
    return hs


def early_closes(y) -> set[date]:
    out = set()
    thanks = _nth_weekday(y, 11, 3, 4)
    out.add(thanks + timedelta(days=1))
    for d in (date(y, 7, 3), date(y, 12, 24)):
        if d.weekday() < 5 and d not in market_holidays(y):
            if d.month == 7 and _observed(date(y, 7, 4)) == d:
                continue
            out.add(d)
    return out


def is_trading_day(d: date) -> bool:
    return d.weekday() < 5 and d not in market_holidays(d.year)


def local_calendar(start: date, end: date) -> list[dict]:
    rows, d = [], start
    while d <= end:
        if is_trading_day(d):
            rows.append({"date": d.isoformat(), "open": "09:30", "close": "13:00" if d in early_closes(d.year) else "16:00"})
        d += timedelta(days=1)
    return rows


def _session(d: date):
    close = (13, 0) if d in early_closes(d.year) else (16, 0)
    o = datetime(d.year, d.month, d.day, 9, 30, tzinfo=NY)
    c = datetime(d.year, d.month, d.day, close[0], close[1], tzinfo=NY)
    return o.astimezone(timezone.utc), c.astimezone(timezone.utc)


def local_clock(now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(NY).date()
    is_open = False
    if is_trading_day(today):
        o, c = _session(today)
        is_open = o <= now < c
    d = today
    next_open = next_close = None
    for _ in range(15):
        if is_trading_day(d):
            o, c = _session(d)
            if next_open is None and o > now:
                next_open = o
            if next_close is None and c > now:
                next_close = c
        if next_open and next_close:
            break
        d += timedelta(days=1)
    return {"is_open": is_open, "now": now, "next_open": next_open, "next_close": next_close}


# ---------------------------------------------------------------------------
# Small files kept next to the app
# ---------------------------------------------------------------------------
_file_lock = threading.Lock()


def _load(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return default


def _save(path: Path, data):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    tmp.replace(path)


class EquityLog:
    """One account value per trading day, written by the app, for the chart and the
    'today' figures at brokers that don't report yesterday's value."""

    def __init__(self, key: str):
        self.path = HERE / f"equity_history_{key}.json"

    def record(self, equity: float, when: datetime | None = None):
        if not equity:
            return
        day = (when or datetime.now(timezone.utc)).astimezone(NY).date().isoformat()
        with _file_lock:
            data = _load(self.path, {})
            if data.get(day) != round(equity, 2):
                data[day] = round(equity, 2)
                if len(data) > 800:
                    data = dict(sorted(data.items())[-800:])
                try:
                    _save(self.path, data)
                except OSError:
                    pass

    def previous_close(self, today: date | None = None) -> float | None:
        today = today or datetime.now(timezone.utc).astimezone(NY).date()
        data = _load(self.path, {})
        before = [v for k, v in sorted(data.items()) if k < today.isoformat()]
        return before[-1] if before else None

    def history(self) -> list[dict]:
        out = []
        for k, v in sorted(_load(self.path, {}).items()):
            d = date.fromisoformat(k)
            out.append({"t": int(datetime(d.year, d.month, d.day, 16, 0, tzinfo=NY).timestamp()), "equity": v})
        return out


class TagStore:
    """Remembers the bot's own label for each order, at brokers that can't store one."""

    def __init__(self, key: str):
        self.path = HERE / f"order_tags_{key}.json"

    def put(self, order_id: str, tag: str):
        with _file_lock:
            data = _load(self.path, {})
            data[str(order_id)] = tag
            if len(data) > 5000:
                data = dict(list(data.items())[-5000:])
            try:
                _save(self.path, data)
            except OSError:
                pass

    def get(self, order_id) -> str:
        return _load(self.path, {}).get(str(order_id), "")

    def all(self) -> dict:
        return _load(self.path, {})


# ---------------------------------------------------------------------------
# Base class: what a broker connection must provide, plus shared fallbacks
# ---------------------------------------------------------------------------
class BaseBroker:
    key = "base"          # short id, e.g. "tradier"
    name = "Broker"       # shown to people, e.g. "Tradier"
    is_real = False       # True when this connection trades real money
    beta = True           # built from the broker's documentation, not yet confirmed by a user
    supports_news = False

    def __init__(self):
        self.equity_log = EquityLog(self.storage_key())

    def storage_key(self):
        return f"{self.key}_{'real' if self.is_real else 'practice'}"

    @property
    def label(self) -> str:
        return f"{self.name} {'real money' if self.is_real else 'practice'}"

    # --- shared fallbacks ---------------------------------------------------
    def clock(self):
        return local_clock()

    def calendar(self, start, end) -> list[dict]:
        return local_calendar(start, end)

    def portfolio_history(self, period="1A"):
        return self.equity_log.history()

    def news(self, symbol, limit=6) -> list[dict]:
        return []

    def asset(self, symbol) -> dict:
        prices = self.latest_prices([symbol])
        if symbol not in prices:
            raise BrokerError(404, f"{symbol} wasn't found", self.name)
        return {"symbol": symbol, "name": symbol, "exchange": "", "tradable": True, "status": "active", "class": "us_equity"}

    def close_all(self):
        """Cancels every open order, then sells every stock at the market price."""
        for o in self.orders("open"):
            try:
                self.cancel(o.id)
            except BrokerError:
                pass
        time.sleep(1.5)
        for p in self.positions():
            if p["qty"] > 0:
                try:
                    self.close_position(p["symbol"])
                except BrokerError:
                    time.sleep(1.5)
                    self.close_position(p["symbol"])

    def _with_last_equity(self, equity: float, reported_last: float | None = None) -> float:
        """Records today's value and returns yesterday's closing value."""
        self.equity_log.record(equity)
        if reported_last:
            return reported_last
        return self.equity_log.previous_close() or equity
