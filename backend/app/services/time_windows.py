from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo


def ensure_aware_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def period_window(period: str, timezone_name: str, now: datetime | None = None) -> tuple[datetime, datetime]:
    tz = ZoneInfo(timezone_name)
    local_now = (now or datetime.now(timezone.utc)).astimezone(tz)
    start_local = _period_start(period, local_now)
    return start_local.astimezone(timezone.utc), local_now.astimezone(timezone.utc)


def _period_start(period: str, local_now: datetime) -> datetime:
    if period == "day":
        start_local = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    elif period == "week":
        start_local = (local_now - timedelta(days=local_now.weekday())).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
    elif period == "month":
        start_local = local_now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    else:
        raise ValueError(f"unsupported period: {period}")
    return start_local


def comparison_windows(
    period: str,
    timezone_name: str,
    now: datetime | None = None,
) -> tuple[datetime, datetime, datetime, datetime]:
    """Return current and previous-period windows at equal local progress.

    A day is compared with the same elapsed time yesterday, a week with the
    same elapsed time in the previous week, and a month with the same elapsed
    wall-clock duration in the previous calendar month. Shorter previous
    months are capped at their end.
    """

    tz = ZoneInfo(timezone_name)
    local_now = (now or datetime.now(timezone.utc)).astimezone(tz)
    current_start_local = _period_start(period, local_now)
    if period == "day":
        previous_start_local = current_start_local - timedelta(days=1)
    elif period == "week":
        previous_start_local = current_start_local - timedelta(days=7)
    elif period == "month":
        previous_month_last_day = current_start_local - timedelta(days=1)
        previous_start_local = previous_month_last_day.replace(
            day=1,
            hour=0,
            minute=0,
            second=0,
            microsecond=0,
        )
    else:
        raise ValueError(f"unsupported period: {period}")

    elapsed = local_now - current_start_local
    previous_end_local = min(previous_start_local + elapsed, current_start_local)
    return (
        current_start_local.astimezone(timezone.utc),
        local_now.astimezone(timezone.utc),
        previous_start_local.astimezone(timezone.utc),
        previous_end_local.astimezone(timezone.utc),
    )


def percent_change(current: float, previous: float) -> float:
    if previous == 0:
        return 100.0 if current > 0 else 0.0
    return round((current - previous) / previous * 100, 1)
