"""Time zone helpers: dates are stored in UTC and shown/counted in the students' time zone."""

import os
from datetime import datetime, time, timedelta, timezone

try:
    from zoneinfo import ZoneInfo
    LOCAL_TZ = ZoneInfo(os.getenv("APP_TIMEZONE", "Asia/Almaty"))
except Exception:  # no time zone data on the machine
    LOCAL_TZ = timezone(timedelta(hours=5))


def to_local(dt: datetime) -> datetime:
    if dt.tzinfo is None:  # SQLite returns naive UTC
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(LOCAL_TZ)


def day_start_utc(now: datetime | None = None) -> datetime:
    """Start of «today» in the local time zone, as a UTC time for database queries."""
    today = (now or datetime.now(LOCAL_TZ)).astimezone(LOCAL_TZ).date()
    return datetime.combine(today, time.min, tzinfo=LOCAL_TZ).astimezone(timezone.utc)


def month_start_utc(now: datetime | None = None) -> datetime:
    first = (now or datetime.now(LOCAL_TZ)).astimezone(LOCAL_TZ).date().replace(day=1)
    return datetime.combine(first, time.min, tzinfo=LOCAL_TZ).astimezone(timezone.utc)
