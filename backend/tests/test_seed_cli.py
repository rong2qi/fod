from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import seed
from app.models import AuditLog, CustomerAlert, CustomerEvent, FollowupRecord, ProjectGroup


def _add_seed_and_formal_data(db: Session, groups) -> tuple[CustomerAlert, CustomerAlert]:
    now = datetime.now(timezone.utc)
    db.add_all(
        [
            CustomerEvent(
                event_id="seed-event",
                customer_key="cus_seed",
                event_type="poster_scan",
                occurred_at=now,
                project_group_id=groups["zod"].id,
                event_metadata={"seed": True},
            ),
            CustomerEvent(
                event_id="formal-event",
                customer_key="cus_formal",
                event_type="poster_scan",
                occurred_at=now,
                project_group_id=groups["zod"].id,
                event_metadata={"source": "csv"},
            ),
        ]
    )
    seed_alert = CustomerAlert(
        dedupe_key="seed:cus_seed:payment_failed",
        customer_key="cus_seed",
        alert_type="payment_failed",
        reason="seed alert",
        priority="P0",
        status="converted",
        score=95,
        project_group_id=groups["zod"].id,
        project_code="seed-001od",
        created_at=now,
        updated_at=now,
    )
    formal_alert = CustomerAlert(
        dedupe_key="manual:cus_formal:payment_failed",
        customer_key="cus_formal",
        alert_type="payment_failed",
        reason="formal alert",
        priority="P0",
        status="converted",
        score=95,
        project_group_id=groups["zod"].id,
        project_code="formal-001od",
        created_at=now,
        updated_at=now,
    )
    db.add_all([seed_alert, formal_alert])
    db.flush()
    for alert, token in ((seed_alert, "seed"), (formal_alert, "formal")):
        db.add(
            FollowupRecord(
                id=f"00000000-0000-4000-8000-{token:0>12}"[-36:],
                alert_id=alert.id,
                result="converted",
                project_group_id=groups["zod"].id,
                project_code=f"{token}-001od",
                actor=token,
                created_at=now,
            )
        )
        db.add(
            AuditLog(
                entity_type="customer_alert",
                entity_id=alert.id,
                action="update_result",
                actor=token,
                before_state={"status": "claimed"},
                after_state={"status": "converted"},
                created_at=now,
            )
        )
    db.commit()
    return seed_alert, formal_alert


def test_purge_removes_only_transitional_rows_and_associations(db: Session, groups) -> None:
    seed_alert, formal_alert = _add_seed_and_formal_data(db, groups)

    before = seed.transitional_data_status(db)
    deleted = seed.purge_transitional_data(db)

    assert before == {
        "customer_events": 1,
        "customer_alerts": 1,
        "followup_records": 1,
        "audit_logs": 1,
        "has_transitional_data": True,
    }
    assert deleted == before
    assert seed.transitional_data_status(db)["has_transitional_data"] is False
    assert db.scalar(select(func.count(ProjectGroup.id))) == 5
    assert db.scalar(select(func.count(CustomerEvent.id))) == 1
    assert db.scalar(select(CustomerEvent.event_id)) == "formal-event"
    assert db.get(CustomerAlert, seed_alert.id) is None
    assert db.get(CustomerAlert, formal_alert.id) is not None
    assert db.scalar(select(func.count(FollowupRecord.id))) == 1
    assert db.scalar(select(func.count(AuditLog.id))) == 1


def test_seed_cli_requires_explicit_confirmation(
    db: Session,
    session_factory,
    groups,
    monkeypatch,
    capsys,
) -> None:
    _add_seed_and_formal_data(db, groups)
    monkeypatch.setattr(seed, "SessionLocal", session_factory)

    assert seed.main(["--status"]) == 0
    assert '"action": "preview"' in capsys.readouterr().out

    assert seed.main(["--purge-transitional"]) == 2
    assert '"action": "refused"' in capsys.readouterr().out
    with session_factory() as check:
        assert seed.transitional_data_status(check)["has_transitional_data"] is True

    assert seed.main(["--purge-transitional", "--confirm"]) == 0
    assert '"action": "purge"' in capsys.readouterr().out
    with session_factory() as check:
        assert seed.transitional_data_status(check)["has_transitional_data"] is False
        assert check.scalar(select(func.count(CustomerEvent.id))) == 1
        assert check.scalar(select(func.count(CustomerAlert.id))) == 1
