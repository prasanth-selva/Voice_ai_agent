"""Business timezone and slot helpers (Asia/Kolkata by default)."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.core.config import settings

SLOT_HOURS = list(range(9, 18))  # 09:00-10:00 ... 17:00-18:00
SLOT_LABELS = [f"{h:02d}:00-{h + 1:02d}:00" for h in SLOT_HOURS]


def business_tz() -> ZoneInfo:
    return ZoneInfo(settings.business_timezone)


def now_utc() -> datetime:
    return datetime.now(UTC)


def now_local() -> datetime:
    return datetime.now(business_tz())


def today_local() -> date:
    return now_local().date()


def tomorrow_local() -> date:
    return today_local() + timedelta(days=1)


def slot_bounds(day: date, slot_label: str) -> tuple[datetime, datetime]:
    """Convert '10:00-11:00' on a business date into UTC-aware datetimes."""
    try:
        start_s, end_s = slot_label.split("-")
        sh, sm = (int(x) for x in start_s.split(":"))
        eh, em = (int(x) for x in end_s.split(":"))
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"invalid slot label: {slot_label!r}") from exc
    if not (0 <= sh < 24 and 0 <= eh <= 24) or (eh, em) <= (sh, sm):
        raise ValueError(f"invalid slot range: {slot_label!r}")
    tz = business_tz()
    start = datetime.combine(day, time(sh, sm), tzinfo=tz)
    end = datetime.combine(day, time(eh % 24, em), tzinfo=tz)
    if eh == 24:
        end = datetime.combine(day + timedelta(days=1), time(0, 0), tzinfo=tz)
    return start.astimezone(UTC), end.astimezone(UTC)


def slot_label_for(dt: datetime) -> str:
    local = dt.astimezone(business_tz())
    start_h = local.hour
    return f"{start_h:02d}:00-{start_h + 1:02d}:00"


def local_date_of(dt: datetime) -> date:
    return dt.astimezone(business_tz()).date()


def format_local(dt: datetime) -> str:
    return dt.astimezone(business_tz()).strftime("%Y-%m-%d %H:%M")


def day_bounds_utc(day: date) -> tuple[datetime, datetime]:
    tz = business_tz()
    start = datetime.combine(day, time(0, 0), tzinfo=tz)
    end = datetime.combine(day + timedelta(days=1), time(0, 0), tzinfo=tz)
    return start.astimezone(UTC), end.astimezone(UTC)
