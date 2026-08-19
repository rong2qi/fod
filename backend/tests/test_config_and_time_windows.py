from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from app.config import Settings
from app.services.time_windows import comparison_windows


def test_settings_accept_production_environment_names(monkeypatch, tmp_path) -> None:
    frontend = tmp_path / "frontend"
    heartbeat = tmp_path / "worker-heartbeat"
    monkeypatch.setenv("APP_TIMEZONE", "UTC")
    monkeypatch.setenv("APP_FRONTEND_DIR", str(frontend))
    monkeypatch.setenv("AUTO_CREATE_SCHEMA", "false")
    monkeypatch.setenv("WORKER_HEARTBEAT_FILE", str(heartbeat))

    settings = Settings(_env_file=None)

    assert settings.timezone == "UTC"
    assert settings.frontend_dir == frontend
    assert settings.auto_create_schema is False
    assert settings.worker_heartbeat_file == heartbeat


@pytest.mark.parametrize(
    ("period", "current_start", "previous_start", "previous_end"),
    [
        ("day", (2026, 8, 19, 0, 0), (2026, 8, 18, 0, 0), (2026, 8, 18, 17, 30)),
        ("week", (2026, 8, 17, 0, 0), (2026, 8, 10, 0, 0), (2026, 8, 12, 17, 30)),
        ("month", (2026, 8, 1, 0, 0), (2026, 7, 1, 0, 0), (2026, 7, 19, 17, 30)),
    ],
)
def test_comparison_windows_use_equal_local_progress(
    period: str,
    current_start: tuple[int, int, int, int, int],
    previous_start: tuple[int, int, int, int, int],
    previous_end: tuple[int, int, int, int, int],
) -> None:
    tz = ZoneInfo("Asia/Shanghai")
    now = datetime(2026, 8, 19, 9, 30, tzinfo=timezone.utc)

    start, end, prior_start, prior_end = comparison_windows(period, "Asia/Shanghai", now)

    assert start.astimezone(tz).replace(tzinfo=None) == datetime(*current_start)
    assert end.astimezone(tz).replace(tzinfo=None) == datetime(2026, 8, 19, 17, 30)
    assert prior_start.astimezone(tz).replace(tzinfo=None) == datetime(*previous_start)
    assert prior_end.astimezone(tz).replace(tzinfo=None) == datetime(*previous_end)


def test_month_comparison_caps_at_end_of_shorter_previous_month() -> None:
    tz = ZoneInfo("Asia/Shanghai")
    now = datetime(2026, 3, 31, 12, 0, tzinfo=tz)

    start, _end, prior_start, prior_end = comparison_windows("month", "Asia/Shanghai", now)

    assert start.astimezone(tz) == datetime(2026, 3, 1, tzinfo=tz)
    assert prior_start.astimezone(tz) == datetime(2026, 2, 1, tzinfo=tz)
    assert prior_end.astimezone(tz) == datetime(2026, 3, 1, tzinfo=tz)
