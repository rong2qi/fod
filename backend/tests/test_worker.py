from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, select

from app import worker
from app.models import CustomerAlert, CustomerEvent, MetricSnapshot
from app.services.time_windows import period_window
from app.services.worker_jobs import compute_alerts, compute_snapshots


def _event(event_id: str, customer: str, event_type: str, occurred_at: datetime, metadata=None):
    return CustomerEvent(
        event_id=event_id,
        customer_key=customer,
        event_type=event_type,
        occurred_at=occurred_at,
        channel="视频号",
        content_id="flow-poster-01",
        event_metadata=metadata or {},
    )


def test_worker_creates_all_four_rules_and_handles_naive_sqlite_datetimes(
    session_factory,
    settings,
) -> None:
    now = datetime.now(timezone.utc)
    with session_factory() as setup:
        setup.add_all(
            [
                _event("evt-failed", "cus_failed", "payment_failed", (now - timedelta(minutes=30)).replace(tzinfo=None)),
                _event("evt-register", "cus_register", "register", (now - timedelta(hours=3)).replace(tzinfo=None)),
                _event("evt-trial", "cus_trial", "trial_credit", (now - timedelta(hours=7)).replace(tzinfo=None)),
                _event(
                    "evt-stay",
                    "cus_stay",
                    "app_stay",
                    (now - timedelta(hours=1)).replace(tzinfo=None),
                    {"duration_seconds": 1300},
                ),
            ]
        )
        setup.commit()

    with session_factory() as db:
        assert db.scalar(select(CustomerEvent.occurred_at).limit(1)).tzinfo is None
        assert compute_alerts(db, settings) == 4
        assert compute_alerts(db, settings) == 0
        alerts = db.scalars(select(CustomerAlert).order_by(CustomerAlert.alert_type)).all()

    assert {alert.alert_type for alert in alerts} == {
        "payment_failed",
        "registered_no_deposit",
        "trial_no_conversion",
        "high_stay_no_register",
    }
    assert {alert.priority for alert in alerts} == {"P0", "P1", "P2"}
    assert {alert.channel for alert in alerts} == {"视频号"}
    assert {alert.source_project_group_id for alert in alerts} == {None}


def test_worker_snapshots_use_local_period_dates_and_are_idempotent(
    session_factory,
    settings,
    groups,
) -> None:
    now = datetime.now(timezone.utc)
    with session_factory() as setup:
        setup.add_all(
            [
                CustomerEvent(
                    event_id="snapshot-scan",
                    customer_key="cus_snapshot",
                    event_type="poster_scan",
                    occurred_at=now - timedelta(minutes=2),
                    project_group_id=groups["zod"].id,
                    channel="视频号",
                    content_id="flow-poster-01",
                    event_metadata={},
                ),
                CustomerEvent(
                    event_id="snapshot-paid",
                    customer_key="cus_snapshot",
                    event_type="payment_success",
                    occurred_at=now - timedelta(minutes=1),
                    project_group_id=groups["zod"].id,
                    channel="视频号",
                    content_id="flow-poster-01",
                    amount=Decimal("1200.00"),
                    currency="CNY",
                    event_metadata={},
                ),
            ]
        )
        setup.commit()

    expected_writes = 3 * (1 + len(groups)) * 5
    with session_factory() as db:
        assert compute_snapshots(db, settings) == expected_writes
        assert compute_snapshots(db, settings) == expected_writes
        assert db.scalar(select(func.count(MetricSnapshot.id))) == expected_writes
        tz = ZoneInfo(settings.timezone)
        for period in ("day", "week", "month"):
            expected_date = period_window(period, settings.timezone, now)[0].astimezone(tz).date()
            scan_snapshot = db.scalar(
                select(MetricSnapshot).where(
                    MetricSnapshot.period_type == period,
                    MetricSnapshot.snapshot_date == expected_date,
                    MetricSnapshot.project_group_id.is_(None),
                    MetricSnapshot.metric_key == "scans",
                )
            )
            assert scan_snapshot is not None
            assert scan_snapshot.value == Decimal("1.0000")


def test_heartbeat_is_atomic_and_failed_cycle_does_not_refresh(monkeypatch, tmp_path) -> None:
    heartbeat = tmp_path / "fod-worker-heartbeat"
    settings = SimpleNamespace(worker_heartbeat_file=heartbeat)
    monkeypatch.setattr(
        worker,
        "run_worker_cycle",
        lambda _db, _settings: {"alerts_created": 2, "snapshots_written": 30},
    )

    result = worker.run_cycle_with_heartbeat(None, settings)
    original = heartbeat.read_text(encoding="utf-8")
    original_mtime_ns = heartbeat.stat().st_mtime_ns
    payload = json.loads(original)

    assert result == {"alerts_created": 2, "snapshots_written": 30}
    assert payload["alerts_created"] == 2
    assert payload["snapshots_written"] == 30
    assert payload["completed_at"].endswith("+00:00")
    assert not heartbeat.with_name(".fod-worker-heartbeat.tmp").exists()

    def fail_cycle(_db, _settings):
        raise RuntimeError("worker failed")

    monkeypatch.setattr(worker, "run_worker_cycle", fail_cycle)
    with pytest.raises(RuntimeError, match="worker failed"):
        worker.run_cycle_with_heartbeat(None, settings)
    assert heartbeat.read_text(encoding="utf-8") == original
    assert heartbeat.stat().st_mtime_ns == original_mtime_ns
