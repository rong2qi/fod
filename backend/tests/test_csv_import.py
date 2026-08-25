from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.import_csv import import_alerts, import_customer_events, import_followups
from app.models import CustomerAlert, CustomerEvent, FollowupRecord


def _event_row(event_id: str = "evt-001", **overrides: str) -> dict[str, str]:
    row = {
        "event_id": event_id,
        "customer_key": "cus_csv_0001",
        "event_type": "poster_scan",
        "occurred_at": datetime.now(timezone.utc).isoformat(),
        "project_group": "zod",
        "channel": "视频号",
        "content_id": "flow-poster-01",
        "poster_id": "flow-poster-01",
        "source_name": "视频号 · flow-poster-01",
        "amount": "",
        "currency": "",
        "metadata_json": "{}",
    }
    row.update(overrides)
    return row


def _alert_row(**overrides: str) -> dict[str, str]:
    now = datetime.now(timezone.utc).isoformat()
    row = {
        "dedupe_key": "csv:alert:001",
        "customer_key": "cus_csv_alert",
        "alert_type": "payment_failed",
        "reason": "支付失败待处理",
        "priority": "P0",
        "status": "claimed",
        "score": "95",
        "source_name": "视频号",
        "amount": "2680.00",
        "currency": "CNY",
        "source_project_group": "zod",
        "channel": "视频号",
        "project_group": "zod",
        "project_code": "flow-001od",
        "claimed_by": "csv-import",
        "created_at": now,
        "updated_at": now,
        "next_followup_at": "",
        "version": "2",
    }
    row.update(overrides)
    return row


def test_customer_event_validate_insert_upsert_and_duplicate_report(db: Session, groups) -> None:
    row = _event_row()

    validated = import_customer_events(db, [row], "validate")
    assert validated.committed is False
    assert validated.inserted == 1
    assert db.scalar(select(func.count(CustomerEvent.id))) == 0

    inserted = import_customer_events(db, [row], "insert")
    assert inserted.committed is True
    assert inserted.inserted == 1
    assert db.scalar(select(func.count(CustomerEvent.id))) == 1

    updated = import_customer_events(
        db,
        [_event_row(source_name="宣讲会 · 更新来源", amount="550.00", currency="CNY")],
        "upsert",
    )
    assert updated.updated == 1
    stored = db.scalar(select(CustomerEvent).where(CustomerEvent.event_id == "evt-001"))
    assert stored is not None
    assert stored.source_name == "宣讲会 · 更新来源"
    assert float(stored.amount) == 550.0

    duplicate = import_customer_events(db, [row], "insert")
    assert duplicate.committed is False
    assert [(issue.row, issue.code) for issue in duplicate.issues] == [(2, "duplicate_event")]


def test_csv_validation_reports_every_invalid_row_and_rolls_back(db: Session, groups) -> None:
    rows = [
        _event_row("evt-valid"),
        _event_row("evt-time", occurred_at="not-a-time"),
        _event_row("evt-group", project_group="unknown"),
        _event_row("evt-valid"),
        _event_row("evt-nan", amount="NaN", currency="CNY"),
        _event_row("x" * 81),
        _event_row("evt-infinity", amount="Infinity", currency="CNY"),
    ]

    report = import_customer_events(db, rows, "insert")

    assert report.committed is False
    assert report.inserted == 0
    assert [issue.row for issue in report.issues] == [3, 4, 5, 6, 7, 8]
    assert [issue.code for issue in report.issues] == [
        "invalid_time",
        "unknown_group",
        "duplicate_event",
        "invalid_amount",
        "field_too_long",
        "invalid_amount",
    ]
    assert db.scalar(select(func.count(CustomerEvent.id))) == 0


def test_alert_project_code_and_historical_followup_import(db: Session, groups) -> None:
    invalid = import_alerts(db, [_alert_row(project_code="flow-001OD")], "validate")
    assert [(issue.row, issue.code) for issue in invalid.issues] == [(2, "invalid_project_code")]

    alert_report = import_alerts(db, [_alert_row()], "insert")
    assert alert_report.committed is True
    alert = db.scalar(select(CustomerAlert).where(CustomerAlert.dedupe_key == "csv:alert:001"))
    assert alert is not None
    assert alert.source_project_group_id == groups["zod"].id
    assert alert.channel == "视频号"

    followup_row = {
        "id": "00000000-0000-4000-8000-000000000001",
        "alert_id": alert.id,
        "result": "scheduled_callback",
        "note": "下午再次联系",
        "project_group": "zod",
        "project_code": "flow-001od",
        "next_followup_at": datetime.now(timezone.utc).isoformat(),
        "actor": "csv-import",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    validated = import_followups(db, [followup_row], "validate")
    assert validated.inserted == 1
    assert db.scalar(select(func.count(FollowupRecord.id))) == 0

    inserted = import_followups(db, [followup_row], "insert")
    assert inserted.inserted == 1
    followup_row["note"] = "已改为明早联系"
    updated = import_followups(db, [followup_row], "upsert")
    assert updated.updated == 1
    followup = db.get(FollowupRecord, followup_row["id"])
    assert followup is not None
    assert followup.note == "已改为明早联系"


def test_commit_failure_is_returned_as_row_issue_and_batch_is_rolled_back(
    db: Session,
    groups,
    monkeypatch,
) -> None:
    def fail_commit() -> None:
        raise IntegrityError("forced commit failure", {}, RuntimeError("forced"))

    monkeypatch.setattr(db, "commit", fail_commit)

    report = import_customer_events(db, [_event_row("evt-commit")], "insert")

    assert report.committed is False
    assert report.inserted == 0
    assert [(issue.row, issue.code) for issue in report.issues] == [(2, "database_error")]
    assert "整批已回滚" in report.issues[0].message
    assert db.scalar(select(func.count(CustomerEvent.id))) == 0
