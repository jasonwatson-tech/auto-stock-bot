"""
Time zones without add-on packages.

Windows does not ship the time-zone database that Python's zoneinfo uses, so if
it is missing this falls back to built-in US rules: daylight saving time runs
from 2:00 AM on the second Sunday of March to 2:00 AM on the first Sunday of
November (the rule since 2007).
"""
from __future__ import annotations

from datetime import datetime, timedelta, tzinfo

_US_STANDARD_OFFSETS = {
    "America/New_York": (-5, "EST", "EDT"),
    "America/Chicago": (-6, "CST", "CDT"),
    "America/Denver": (-7, "MST", "MDT"),
    "America/Los_Angeles": (-8, "PST", "PDT"),
}
_HOUR = timedelta(hours=1)


def _first_sunday(year, month):
    d = datetime(year, month, 1)
    return d + timedelta(days=(6 - d.weekday()) % 7)


class USZone(tzinfo):
    def __init__(self, key):
        hours, self.std_name, self.dst_name = _US_STANDARD_OFFSETS[key]
        self.key = key
        self.std = timedelta(hours=hours)

    def _dst_start_end_wall(self, year):
        start = _first_sunday(year, 3) + timedelta(days=7, hours=2)  # 2:00 AM standard -> 3:00 AM
        end = _first_sunday(year, 11) + timedelta(hours=2)           # 2:00 AM daylight -> 1:00 AM
        return start, end

    def dst(self, dt):
        if dt is None:
            return timedelta(0)
        start, end = self._dst_start_end_wall(dt.year)
        wall = dt.replace(tzinfo=None)
        return _HOUR if start <= wall < end - _HOUR * (dt.fold == 1) else timedelta(0)

    def utcoffset(self, dt):
        return self.std + self.dst(dt)

    def tzname(self, dt):
        return self.dst_name if self.dst(dt) else self.std_name

    def fromutc(self, dt):
        std_wall = dt.replace(tzinfo=None) + self.std
        start, end = self._dst_start_end_wall(std_wall.year)
        if start <= std_wall < end - _HOUR:          # bounds expressed in standard time
            return (std_wall + _HOUR).replace(tzinfo=self)
        if end - _HOUR <= std_wall < end:            # the repeated 1 AM hour in November
            return std_wall.replace(tzinfo=self, fold=1)
        return std_wall.replace(tzinfo=self)

    def __repr__(self):
        return f"USZone({self.key!r})"


def get_zone(key: str) -> tzinfo:
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(key)
    except Exception:  # time-zone database missing (normal on Windows)
        if key in _US_STANDARD_OFFSETS:
            return USZone(key)
        raise
