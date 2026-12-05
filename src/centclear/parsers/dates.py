"""Deterministic date parsing and business-day arithmetic helpers."""
from __future__ import annotations

import datetime as dt


_DATE_FORMATS = (
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%dT%H:%M:%SZ",
    "%Y-%m-%d %H:%M:%S %Z",
    "%Y-%m-%d %H:%M:%S %z",
    "%Y-%m-%dT%H:%M:%S%z",
    "%Y-%m-%d %H:%M",
    "%m/%d/%Y",
    "%d/%m/%Y",
    "%d.%m.%Y",
    "%d.%m.%Y %H:%M:%S UTC",
)


def parse_iso_date(raw: str) -> str:
    """Normalize common gateway/bank date strings into strict YYYY-MM-DD."""
    s = raw.strip()
    if not s:
        return ""
    # Fast path for ISO YYYY-MM-DD prefix (covers YYYY-MM-DD, YYYY-MM-DD HH:MM:SS +0000, ISO8601)
    if len(s) >= 10 and s[4] == "-" and s[7] == "-":
        candidate = s[:10]
        dt.date.fromisoformat(candidate)
        return candidate

    # Amazon UTC suffix e.g. '2026-08-25 14:22:01 UTC' or '25.08.2026 14:22:01 UTC'
    cleaned = s.replace(" UTC", "").replace(" GMT", "").strip()
    if len(cleaned) >= 10 and cleaned[4] == "-" and cleaned[7] == "-":
        candidate = cleaned[:10]
        dt.date.fromisoformat(candidate)
        return candidate

    for fmt in _DATE_FORMATS:
        try:
            return dt.datetime.strptime(cleaned, fmt).date().isoformat()
        except ValueError:
            continue
    raise ValueError(f"Unrecognized date format: {raw!r}")


def business_days_between(start_iso: str, end_iso: str) -> int:
    """Return signed business-day lag from start_iso to end_iso (Mon-Fri)."""
    d1 = dt.date.fromisoformat(start_iso)
    d2 = dt.date.fromisoformat(end_iso)
    if d1 == d2:
        return 0
    step = 1 if d2 > d1 else -1
    cur = d1
    count = 0
    while cur != d2:
        cur += dt.timedelta(days=step)
        if cur.weekday() < 5:
            count += step
    return count
