"""Timezone utilities built on standard-library zoneinfo."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

POPULAR_TIMEZONES: list[tuple[str, str]] = [
    ("UTC", "🌍 UTC"),
    ("Europe/Moscow", "Москва"),
    ("Europe/Kaliningrad", "Калининград"),
    ("Asia/Yekaterinburg", "Екатеринбург"),
    ("Asia/Almaty", "Алматы"),
    ("Asia/Novosibirsk", "Новосибирск"),
    ("Asia/Vladivostok", "Владивосток"),
    ("Asia/Tbilisi", "Тбилиси"),
    ("Asia/Dubai", "Дубай"),
    ("Europe/Berlin", "Берлин"),
    ("Europe/Minsk", "Минск"),
    ("Europe/Kyiv", "Киев"),
]


def is_valid_timezone(tz_name: str) -> bool:
    try:
        ZoneInfo(tz_name.strip())
        return True
    except (ZoneInfoNotFoundError, KeyError, ValueError):
        return False


def get_zoneinfo(tz_name: str | None) -> ZoneInfo:
    if tz_name:
        try:
            return ZoneInfo(tz_name)
        except (ZoneInfoNotFoundError, KeyError, ValueError):
            return ZoneInfo("UTC")
    return ZoneInfo("UTC")


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def ensure_utc(dt: datetime) -> datetime:
    """Ensure datetime is timezone-aware in UTC."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def now_local(tz_name: str | None) -> datetime:
    return now_utc().astimezone(get_zoneinfo(tz_name))


def today_local(tz_name: str | None) -> date:
    return now_local(tz_name).date()


def week_start_local(tz_name: str | None, reference_date: date | None = None) -> date:
    """Return Monday of the user's current local week."""
    current = reference_date or today_local(tz_name)
    return current - timedelta(days=current.weekday())


def local_date_range_to_utc(
    tz_name: str | None, start_date: date, end_date_inclusive: date
) -> tuple[datetime, datetime]:
    """Convert inclusive local [start_date, end_date_inclusive] to [start_utc, end_utc)."""
    tz = get_zoneinfo(tz_name)
    start_local = datetime.combine(start_date, time.min, tzinfo=tz)
    end_local_excl = datetime.combine(
        end_date_inclusive + timedelta(days=1), time.min, tzinfo=tz
    )
    return start_local.astimezone(timezone.utc), end_local_excl.astimezone(timezone.utc)


def format_local_time(dt: datetime, tz_name: str | None) -> str:
    return dt.astimezone(get_zoneinfo(tz_name)).strftime("%H:%M")


def format_local_datetime(dt: datetime, tz_name: str | None) -> str:
    return dt.astimezone(get_zoneinfo(tz_name)).strftime("%d.%m %H:%M")
