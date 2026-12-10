"""
Extra features for the dashboard: finished-trade results, the daily summary,
keeping Windows awake, and Windows shortcuts. Only Python's built-in parts.
"""
from __future__ import annotations

import os
import struct
import threading
import uuid
from datetime import datetime
from pathlib import Path

IS_WINDOWS = os.name == "nt"

EVEN_PCT = 0.25   # a trade within 0.25% of the price paid counts as break-even, not a win or a loss
EXIT_REASONS = {
    "stop": "Hit the safety stop",
    "stop_limit": "Hit the safety stop",
    "trailing_stop": "Hit the trailing stop",
    "limit": "Hit the profit target",
    "market": "Sold",
}


# ---------------------------------------------------------------------------
# Finished trades: match each sale to the shares it sold (first in, first out)
# ---------------------------------------------------------------------------
def finished_trades(orders) -> list[dict]:
    fills = [o for o in orders if o.filled_qty > 0 and o.filled_avg_price and o.filled_at]
    fills.sort(key=lambda o: o.filled_at)
    lots: dict[str, list[list]] = {}
    out = []
    for o in fills:
        if o.side == "buy":
            lots.setdefault(o.symbol, []).append([o.filled_qty, o.filled_avg_price, o.filled_at])
            continue
        remaining, cost, matched, opened = o.filled_qty, 0.0, 0.0, None
        queue = lots.get(o.symbol, [])
        while remaining > 1e-9 and queue:
            lot = queue[0]
            take = min(remaining, lot[0])
            cost += take * lot[1]
            matched += take
            remaining -= take
            lot[0] -= take
            opened = opened or lot[2]
            if lot[0] <= 1e-9:
                queue.pop(0)
        if matched <= 0:
            continue  # shares bought before the history we can see
        entry = cost / matched
        pl = (o.filled_avg_price - entry) * matched
        out.append({
            "id": o.id,
            "symbol": o.symbol,
            "shares": matched,
            "entry": round(entry, 2),
            "exit": round(o.filled_avg_price, 2),
            "pl": round(pl, 2),
            "pl_pct": round((o.filled_avg_price / entry - 1) * 100, 2),
            "reason": EXIT_REASONS.get(o.type, "Sold"),
            "opened": opened.isoformat() if opened else None,
            "closed": o.filled_at.isoformat(),
            "days_held": max(0, (o.filled_at - opened).days) if opened else None,
            "even": abs((o.filled_avg_price / entry - 1) * 100) < EVEN_PCT,
        })
    return out[::-1]  # newest first


def is_even(t: dict) -> bool:
    return abs(t.get("pl_pct") or 0) < EVEN_PCT


def scorecard(trades: list[dict]) -> dict:
    even = [t for t in trades if is_even(t)]
    wins = [t for t in trades if t["pl"] > 0 and not is_even(t)]
    losses = [t for t in trades if t["pl"] <= 0 and not is_even(t)]
    decided = len(wins) + len(losses)
    return {
        "count": len(trades),
        "wins": len(wins),
        "losses": len(losses),
        "even": len(even),
        "win_rate": round(len(wins) / decided * 100) if decided else None,
        "total": round(sum(t["pl"] for t in trades), 2),
        "avg_win": round(sum(t["pl"] for t in wins) / len(wins), 2) if wins else None,
        "avg_loss": round(sum(t["pl"] for t in losses) / len(losses), 2) if losses else None,
    }


def daily_summary(account, todays_orders, trades, tz) -> dict:
    today = datetime.now(tz).date()
    bought = sorted({o.symbol for o in todays_orders if o.side == "buy" and o.filled_qty > 0})
    sold = [t for t in trades if datetime.fromisoformat(t["closed"]).astimezone(tz).date() == today]
    day = account["equity"] - account["last_equity"]
    return {
        "bought": bought,
        "sold": [{"symbol": t["symbol"], "pl": t["pl"], "reason": t["reason"]} for t in sold],
        "realized": round(sum(t["pl"] for t in sold), 2),
        "day_change": round(day, 2),
        "day_pct": round(day / account["last_equity"] * 100, 2) if account["last_equity"] else 0.0,
    }


# ---------------------------------------------------------------------------
# Keep Windows awake while the bot runs
# ---------------------------------------------------------------------------
class KeepAwake:
    """Asks Windows not to go to sleep (the screen may still turn off).
    Windows ties the request to the thread that made it, so a small thread
    holds it until told to stop."""
    ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001

    def __init__(self):
        self._stop = threading.Event()
        self._thread = None
        self.error = None

    @property
    def active(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def on(self):
        if not IS_WINDOWS or self.active:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._hold, daemon=True)
        self._thread.start()

    def off(self):
        self._stop.set()

    def _hold(self):
        try:
            import ctypes
            k = ctypes.windll.kernel32
            if not k.SetThreadExecutionState(self.ES_CONTINUOUS | self.ES_SYSTEM_REQUIRED):
                self.error = "Windows refused the keep-awake request"
                return
            self._stop.wait()
            k.SetThreadExecutionState(self.ES_CONTINUOUS)
        except Exception as e:
            self.error = str(e)


# ---------------------------------------------------------------------------
# Windows shortcuts (.lnk), written directly so no add-ons are needed
# ---------------------------------------------------------------------------
_LNK_CLSID = uuid.UUID("00021401-0000-0000-C000-000000000046").bytes_le


def make_lnk(target: str, args: str = "", workdir: str = "", icon: str = "",
             description: str = "", show: int = 1) -> bytes:
    """Builds a Windows shortcut file (the MS-SHLLINK format) pointing at a local file.
    show: 1 = normal window, 7 = minimized."""
    flags = 0x02 | 0x80  # HasLinkInfo | IsUnicode

    def counted(text):
        return struct.pack("<H", len(text)) + text.encode("utf-16-le")

    strings = b""
    if description:
        flags |= 0x04
        strings += counted(description)
    if workdir:
        flags |= 0x10
        strings += counted(workdir)
    if args:
        flags |= 0x20
        strings += counted(args)
    if icon:
        flags |= 0x40
        strings += counted(icon)

    header = struct.pack("<I16sIIQQQIiIHHII", 0x4C, _LNK_CLSID, flags, 0x20, 0, 0, 0, 0, 0, show, 0, 0, 0, 0)

    try:
        ansi = target.encode("mbcs") + b"\0"
    except (LookupError, UnicodeEncodeError):
        ansi = target.encode("ascii", "replace") + b"\0"
    uni = target.encode("utf-16-le") + b"\0\0"
    volume = struct.pack("<IIII", 17, 3, 0, 0x10) + b"\0"  # fixed drive, empty label
    hdr_size = 0x24
    vol_off = hdr_size
    base_off = vol_off + len(volume)
    suffix_off = base_off + len(ansi)
    base_uni_off = suffix_off + 1
    suffix_uni_off = base_uni_off + len(uni)
    total = suffix_uni_off + 2
    link_info = struct.pack("<IIIIIIIII", total, hdr_size, 0x1, vol_off, base_off, 0, suffix_off,
                            base_uni_off, suffix_uni_off) + volume + ansi + b"\0" + uni + b"\0\0"
    assert len(link_info) == total
    return header + link_info + strings + b"\0\0\0\0"


def create_shortcut(path: Path, target: str, args: str = "", workdir: str = "", icon: str = "",
                    description: str = "", show: int = 7) -> str:
    """Makes a Windows shortcut the official way. Tries, in order:
    1. Windows' own shortcut maker (the ShellLink COM object), called through Python's ctypes;
    2. PowerShell's WScript.Shell, the classic scripting way;
    3. writing the shortcut file by hand (last resort).
    Returns which method worked."""
    errors = []
    for name, fn in (("windows", _shortcut_com), ("powershell", _shortcut_powershell)):
        try:
            fn(str(path), target, args, workdir, icon, description, show)
            if path.exists() and path.stat().st_size > 0:
                return name
        except Exception as e:
            errors.append(f"{name}: {e}")
    path.write_bytes(make_lnk(target, args, workdir, icon, description, show))
    return "manual (" + "; ".join(errors) + ")"


def _shortcut_com(path, target, args, workdir, icon, description, show):
    import ctypes
    from ctypes import wintypes

    class GUID(ctypes.Structure):
        _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort),
                    ("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]

    ole32 = ctypes.OleDLL("ole32")

    def guid(text):
        g = GUID()
        ole32.CLSIDFromString(ctypes.c_wchar_p(text), ctypes.byref(g))
        return g

    def call(obj, index, argtypes, *args, restype=ctypes.HRESULT):
        vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        fn = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtbl[index])
        return fn(obj, *args)

    init = ctypes.windll.ole32.CoInitialize(None)  # 0 or 1 = we must uninitialize later
    link, pf = ctypes.c_void_p(), ctypes.c_void_p()
    try:
        ole32.CoCreateInstance(ctypes.byref(guid("{00021401-0000-0000-C000-000000000046}")), None, 1,
                               ctypes.byref(guid("{000214F9-0000-0000-C000-000000000046}")), ctypes.byref(link))
        W = ctypes.c_wchar_p
        call(link, 20, [W], target)                       # IShellLinkW::SetPath
        if args:
            call(link, 11, [W], args)                     # SetArguments
        if workdir:
            call(link, 9, [W], workdir)                   # SetWorkingDirectory
        if icon:
            call(link, 17, [W, ctypes.c_int], icon, 0)    # SetIconLocation
        if description:
            call(link, 7, [W], description)               # SetDescription
        call(link, 15, [ctypes.c_int], show)              # SetShowCmd
        iid_pf = guid("{0000010B-0000-0000-C000-000000000046}")
        call(link, 0, [ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)], ctypes.byref(iid_pf), ctypes.byref(pf))
        call(pf, 6, [W, wintypes.BOOL], path, True)       # IPersistFile::Save
    finally:
        for obj in (pf, link):
            if obj.value:
                call(obj, 2, [], restype=ctypes.c_ulong)  # Release
        if init in (0, 1):
            ctypes.windll.ole32.CoUninitialize()


def _shortcut_powershell(path, target, args, workdir, icon, description, show):
    import subprocess
    q = lambda v: "'" + str(v).replace("'", "''") + "'"
    script = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut({q(path)});"
              f"$s.TargetPath={q(target)};$s.Arguments={q(args)};$s.WorkingDirectory={q(workdir)};"
              f"$s.IconLocation={q(icon + ',0')};$s.Description={q(description)};$s.WindowStyle={int(show)};$s.Save()")
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
                       capture_output=True, text=True, timeout=30, creationflags=0x08000000)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout or "PowerShell failed").strip()[:300])


def _known_folder(csidl: int) -> Path | None:
    if not IS_WINDOWS:
        return None
    import ctypes
    buf = ctypes.create_unicode_buffer(1024)
    if ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buf) != 0:
        return None
    return Path(buf.value)


def desktop_folder():
    return _known_folder(0x10)   # works when OneDrive moves the Desktop too


def startup_folder():
    return _known_folder(0x07)   # programs here start when you sign in to Windows


# ---------------------------------------------------------------------------
# Earnings dates (Nasdaq's free public calendar, the one behind nasdaq.com)
# ---------------------------------------------------------------------------
NASDAQ_EARNINGS_URL = "https://api.nasdaq.com/api/calendar/earnings"
_BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Origin": "https://www.nasdaq.com",
    "Referer": "https://www.nasdaq.com/",
}
_TIMES = {"time-pre-market": "before the market opens", "time-after-hours": "after the market closes"}


def _rows(obj):
    """Finds the list of earnings rows wherever it sits in Nasdaq's answer."""
    if isinstance(obj, list) and obj and isinstance(obj[0], dict) and "symbol" in obj[0]:
        return obj
    if isinstance(obj, dict):
        for v in obj.values():
            found = _rows(v)
            if found:
                return found
    return []


def fetch_earnings(symbols, days: int = 10, today=None, opener=None) -> dict:
    """Upcoming earnings for the given tickers over the next `days` calendar days.
    Returns {symbol: {"date": "YYYY-MM-DD", "when": "..."}}. Raises if Nasdaq can't be reached."""
    import json
    import urllib.request
    from datetime import date, timedelta
    wanted = {s.upper() for s in symbols}
    today = today or date.today()
    found, errors, ok = {}, [], 0
    open_url = opener or (lambda req: urllib.request.urlopen(req, timeout=20).read())
    for k in range(days + 1):
        d = today + timedelta(days=k)
        if d.weekday() >= 5:
            continue
        req = urllib.request.Request(f"{NASDAQ_EARNINGS_URL}?date={d.isoformat()}", headers=_BROWSER_HEADERS)
        try:
            data = json.loads(open_url(req) or b"{}")
            ok += 1
        except Exception as e:
            errors.append(str(e))
            continue
        for row in _rows(data):
            sym = str(row.get("symbol", "")).upper()
            if sym in wanted and sym not in found:
                found[sym] = {"date": d.isoformat(), "when": _TIMES.get(row.get("time", ""), "")}
    if ok == 0:
        raise RuntimeError(errors[0] if errors else "no answer from Nasdaq")
    return found


# ---------------------------------------------------------------------------
# Market holidays and half days
# ---------------------------------------------------------------------------
def _easter(y):
    a, b, c = y % 19, y // 100, y % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = (h + l - 7 * m + 114) % 31 + 1
    from datetime import date
    return date(y, month, day)


def holiday_name(d) -> str:
    """Name of a US stock-market holiday or half day (best guess from the date)."""
    from datetime import date, timedelta
    y = d.year

    def nth(month, weekday, n):
        first = date(y, month, 1)
        return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))

    def last(month, weekday):
        nxt = date(y + (month == 12), month % 12 + 1, 1) - timedelta(days=1)
        return nxt - timedelta(days=(nxt.weekday() - weekday) % 7)

    def observed(x):
        return x - timedelta(days=1) if x.weekday() == 5 else x + timedelta(days=1) if x.weekday() == 6 else x

    thanksgiving = nth(11, 3, 4)
    names = {   # half days first, so a real holiday on the same date wins below
        thanksgiving + timedelta(days=1): "the day after Thanksgiving", date(y, 12, 24): "Christmas Eve",
        date(y, 7, 3): "the day before Independence Day",
    }
    names.update({
        observed(date(y, 1, 1)): "New Year's Day", nth(1, 0, 3): "Martin Luther King Jr. Day",
        nth(2, 0, 3): "Presidents' Day", _easter(y) - timedelta(days=2): "Good Friday",
        last(5, 0): "Memorial Day", observed(date(y, 6, 19)): "Juneteenth",
        observed(date(y, 7, 4)): "Independence Day", nth(9, 0, 1): "Labor Day",
        thanksgiving: "Thanksgiving", observed(date(y, 12, 25)): "Christmas",
    })
    if d.month == 12 and d.day == 31 and d.weekday() == 4:
        return "New Year's Day (observed)"
    return names.get(d, "a market holiday")


def market_events(calendar_rows, start, days: int = 10) -> list[dict]:
    """Closed days and early closes in the next `days` days, from Alpaca's calendar."""
    from datetime import date, timedelta
    by_date = {r["date"]: r for r in calendar_rows}
    out = []
    for k in range(days + 1):
        d = start + timedelta(days=k)
        if d.weekday() >= 5:
            continue
        row = by_date.get(d.isoformat())
        if row is None:
            out.append({"date": d.isoformat(), "kind": "closed", "name": holiday_name(d)})
        elif row["close"] < "16:00":
            h, m = map(int, row["close"].split(":"))
            out.append({"date": d.isoformat(), "kind": "early", "name": holiday_name(d),
                        "close_ct": f"{h - 1:02d}:{m:02d}",                    # Central is one hour behind Eastern
                        "cutoff_ct": f"{max(h - 2, 0):02d}:{m:02d}"})          # no new buys in the last hour
    return out


# ---------------------------------------------------------------------------
# Market weather (from S&P 500 prices)
# ---------------------------------------------------------------------------
def market_weather(spy_bars, strategy_kind: str = "dip") -> dict | None:
    import math
    import statistics
    import strategy as S
    if len(spy_bars) < 210:
        return None
    ind = S.add_indicators(spy_bars)
    last = ind[-1]
    price = last["close"]
    rets = [spy_bars[i]["close"] / spy_bars[i - 1]["close"] - 1 for i in range(len(spy_bars) - 20, len(spy_bars))]
    vol = statistics.pstdev(rets) * math.sqrt(252) * 100           # yearly swing size, %
    month = (price / spy_bars[-21]["close"] - 1) * 100
    above200, above50 = price > last["sma_long"], price > last["sma_mid"]
    if not above200:
        w = ("falling", "⛈", "The market is in a downtrend",
             "The S&P 500 is below its average of the past 200 days. The bot isn't buying new stocks until it recovers. "
             "Stocks you own keep their safety stops.")
    elif vol > 25:
        w = ("stormy", "🌧", "Rising overall, but very bumpy",
             "Prices are swinging a lot from day to day. The bot still buys, but safety stops get hit more often in weather like this.")
    elif not above50:
        w = ("choppy", "🌤", "Rising overall, but slipping lately",
             "The S&P 500 is still above its long-term average but has dipped recently. "
             + ("Dips like this are what the bot looks for, so it may find buys." if strategy_kind == "dip"
                else "Fewer stocks are reaching new highs, so Trend rider may find fewer chances."))
    else:
        w = ("calm", "☀️", "Calm and rising",
             "The S&P 500 is rising steadily with normal day-to-day moves. Good conditions for this bot.")
    level, icon, title, text = w
    return {"level": level, "icon": icon, "title": title, "text": text,
            "month_pct": round(month, 1), "swing_pct": round(vol, 1)}
