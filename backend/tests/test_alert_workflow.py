from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AuditLog, CustomerAlert, FollowupRecord
from app.auth import Principal
from app.schemas import ClaimAlertRequest
from app.services.alerts import WorkflowError, claim_alert


RESULT_STATUSES = {
    "continue_followup": "claimed",
    "waiting_feedback": "waiting_feedback",
    "scheduled_callback": "scheduled_callback",
    "converted": "converted",
    "closed": "closed",
}


def _create_open_alert(db: Session, token: str) -> CustomerAlert:
    now = datetime.now(timezone.utc)
    alert = CustomerAlert(
        dedupe_key=f"workflow:{token}",
        customer_key=f"cus_{token}",
        alert_type="payment_failed",
        reason="支付失败待跟进",
        priority="P0",
        status="open",
        score=95,
        created_at=now,
        updated_at=now,
    )
    db.add(alert)
    db.commit()
    return alert


def test_project_code_requires_lowercase_od_suffix() -> None:
    valid = ClaimAlertRequest(project_group="ZOD", project_code="flow-001od", expected_version=1)

    assert valid.project_group == "zod"
    assert valid.project_code == "flow-001od"
    for invalid in ("flow-001", "flow-001OD", "-flowod", "flow 001od"):
        with pytest.raises(ValidationError):
            ClaimAlertRequest(project_group="zod", project_code=invalid, expected_version=1)


def test_followup_update_requires_claimed_alert(client, db: Session, groups) -> None:
    alert = _create_open_alert(db, "unclaimed")

    response = client.patch(
        f"/api/v1/alerts/{alert.id}/result",
        json={"result": "continue_followup", "expected_version": 1},
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "alert_not_claimed"


@pytest.mark.parametrize(("result", "expected_status"), RESULT_STATUSES.items())
def test_claim_and_each_followup_result_write_timeline_and_audit(
    client,
    db: Session,
    groups,
    result: str,
    expected_status: str,
) -> None:
    alert = _create_open_alert(db, result)
    claim_response = client.post(
        f"/api/v1/alerts/{alert.id}/claim",
        json={"project_group": "zod", "project_code": "flow-001od", "expected_version": 1},
    )

    assert claim_response.status_code == 200
    claimed = claim_response.json()
    assert claimed["status"] == "claimed"
    assert claimed["version"] == 2
    assert [item["kind"] for item in claimed["timeline"]] == ["claim"]

    payload: dict[str, object] = {
        "result": result,
        "note": f"result={result}",
        "expected_version": 2,
    }
    if result == "scheduled_callback":
        payload["next_followup_at"] = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
    update_response = client.patch(
        f"/api/v1/alerts/{alert.id}/result",
        json=payload,
    )

    assert update_response.status_code == 200
    updated = update_response.json()
    assert updated["status"] == expected_status
    assert updated["version"] == 3
    assert [item["kind"] for item in updated["timeline"]] == ["claim", "followup"]
    assert updated["timeline"][-1]["key"] == result

    db.expire_all()
    audits = db.scalars(
        select(AuditLog).where(AuditLog.entity_id == alert.id).order_by(AuditLog.created_at)
    ).all()
    followups = db.scalars(select(FollowupRecord).where(FollowupRecord.alert_id == alert.id)).all()
    assert [audit.action for audit in audits] == ["claim", "update_result"]
    assert all(audit.actor == "user:test-user" for audit in audits)
    assert len(followups) == 1
    assert followups[0].result == result


def test_concurrent_claim_allows_exactly_one_winner(db: Session, session_factory, groups) -> None:
    alert = _create_open_alert(db, "concurrent")
    barrier = Barrier(2)

    def attempt(actor: str) -> tuple[str, int]:
        with session_factory() as session:
            barrier.wait(timeout=10)
            try:
                detail = claim_alert(
                    session,
                    alert.id,
                    ClaimAlertRequest(
                        project_group="zod",
                        project_code=f"flow-{actor}od",
                        expected_version=1,
                    ),
                    Principal(actor, "test-org", f"{actor}@example.invalid", actor, frozenset({"ops_admin"}), f"session-{actor}"),
                    f"request-{actor}",
                )
                return "success", detail.version
            except WorkflowError as exc:
                return exc.code, exc.status_code

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(attempt, ("a", "b")))

    assert sorted(results) == [("success", 2), ("version_conflict", 409)]
    db.expire_all()
    stored = db.get(CustomerAlert, alert.id)
    assert stored is not None
    assert stored.status == "claimed"
    assert stored.version == 2
    assert db.scalar(select(func.count(AuditLog.id)).where(AuditLog.entity_id == alert.id)) == 1


def test_client_actor_header_is_not_a_trusted_audit_identity(client, db: Session, groups) -> None:
    alert = _create_open_alert(db, "spoof")
    response = client.post(
        f"/api/v1/alerts/{alert.id}/claim",
        json={"project_group": "zod", "project_code": "flow-spoofod", "expected_version": 1},
        headers={"X-FOD-Actor": "attacker@invalid"},
    )
    assert response.status_code == 200
    audit = db.scalar(select(AuditLog).where(AuditLog.entity_id == alert.id))
    assert audit is not None
    assert audit.actor == "user:test-user"
