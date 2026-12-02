"""Time helpers. Storage is UTC ISO-8601; business dates are IST calendar dates."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30), name="IST")
_ISO_FMT = "%Y-%m-%dT%H:%M:%SZ"
_FILTER_DATE_RE = re.compile(r"^(\d{2})-(\d{2})-(\d{4})$")


def iso_utc(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime(_ISO_FMT)


def parse_iso_utc(value: str) -> datetime:
    return datetime.strptime(value, _ISO_FMT).replace(tzinfo=UTC)


def ist_date_of(value: str | datetime) -> date:
    dt = parse_iso_utc(value) if isinstance(value, str) else value
    return dt.astimezone(IST).date()


def ist_day_start_utc(d: date) -> str:
    """UTC ISO timestamp of 00:00 IST on calendar date d."""
    return iso_utc(datetime(d.year, d.month, d.day, tzinfo=IST))


def ist_datetime(d: date, hour: int, minute: int = 0) -> datetime:
    return datetime(d.year, d.month, d.day, hour, minute, tzinfo=IST)


def parse_filter_date(value: str) -> date | None:
    """Parse the API's filter date format DD-MM-YYYY. Returns None if malformed."""
    m = _FILTER_DATE_RE.match(value)
    if not m:
        return None
    day, month, year = (int(x) for x in m.groups())
    try:
        return date(year, month, day)
    except ValueError:
        return None


def delivery_delay_days(promised_date: str | None, delivered_at: str | None) -> int | None:
    """Days between the promised IST date and the IST date of delivery (never negative)."""
    if not promised_date or not delivered_at:
        return None
    promised = date.fromisoformat(promised_date)
    return max(0, (ist_date_of(delivered_at) - promised).days)
