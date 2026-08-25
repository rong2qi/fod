from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import case, func, select, update
from sqlalchemy.orm import Session

from ..auth import Principal

from ..models import AuditLog, CustomerAlert, CustomerEvent, FollowupRecord, ProjectGroup, utcnow
from ..schemas import (
    AlertDetail,
    AlertListResponse,
    AlertSummary,
    ClaimAlertRequest,
    TimelineItem,
    UpdateAlertResultRequest,
)
from .time_windows import ensure_aware_utc


@dataclass
class WorkflowError(Exception):
    status_code: int
    code: str
    message: str

    def __str__(self) -> str:
        return self.message


EVENT_LABELS = {
    "poster_scan": "扫码进入",
    "website_visit": "访问网站",
    "app_stay": "浏览 APP",
    "register": "完成注册",
    "trial_credit": "领取体验金",
    "deposit": "完成入金",
    "payment_attempt": "发起支付",
    "payment_failed": "支付失败",
    "payment_success": "支付成功",
    "recovered_payment": "挽回并支付成功",
}

FOLLOWUP_LABELS = {
    "continue_followup": "继续跟进",
    "waiting_feedback": "等待反馈",
    "scheduled_callback": "预约回访",
    "converted": "转化成功",
    "closed": "关闭跟进",
}

ALERT_PREFIXES = {
    "payment_failed": "pay",
    "registered_no_deposit": "reg",
    "trial_no_conversion": "trial",
    "high_stay_no_register": "flow",
}

STATUS_BY_RESULT = {
    "continue_followup": "claimed",
    "waiting_feedback": "waiting_feedback",
    "scheduled_callback": "scheduled_callback",
    "converted": "converted",
    "closed": "closed",
}


def _active_group_id(db: Session, code: str) -> int:
    group_id = db.scalar(
        select(ProjectGroup.id).where(
            ProjectGroup.code == code.lower(),
            ProjectGroup.is_active.is_(True),
        )
    )
    if group_id is None:
        raise WorkflowError(422, "unknown_project_group", "项目组不存在或已停用")
    return group_id


def recommended_code(alert: CustomerAlert) -> str:
    prefix = ALERT_PREFIXES.get(alert.alert_type, "flow")
    customer_suffix = "".join(character for character in alert.customer_key.lower() if character.isalnum())[-4:] or "cust"
    date_token = ensure_aware_utc(alert.created_at).strftime("%m%d")
    return f"{prefix}-{customer_suffix}-{date_token}od"[:32]


def _summary(alert: CustomerAlert) -> AlertSummary:
    return AlertSummary(
        id=alert.id,
        customer_key=alert.customer_key,
        alert_type=alert.alert_type,
        reason=alert.reason,
        priority=alert.priority,
        status=alert.status,
        score=alert.score,
        source_name=alert.source_name,
        amount=float(alert.amount) if alert.amount is not None else None,
        currency=alert.currency,
        source_project_group=alert.source_project_group.code if alert.source_project_group else None,
        channel=alert.channel,
        project_group=alert.project_group.code if alert.project_group else None,
        project_code=alert.project_code,
        next_followup_at=alert.next_followup_at,
        version=alert.version,
        created_at=alert.created_at,
        updated_at=alert.updated_at,
        recommended_project_code=recommended_code(alert),
    )


def list_alerts(
    db: Session,
    page: int,
    page_size: int,
    status: str | None,
    priority: str | None,
    alert_type: str | None,
    project_group: str | None,
    source_project_group: str | None,
    channel: str | None,
) -> AlertListResponse:
    filters = []
    if status:
        filters.append(CustomerAlert.status == status)
    if priority:
        filters.append(CustomerAlert.priority == priority)
    if alert_type:
        filters.append(CustomerAlert.alert_type == alert_type)
    if project_group:
        filters.append(CustomerAlert.project_group_id == _active_group_id(db, project_group))
    if source_project_group:
        filters.append(CustomerAlert.source_project_group_id == _active_group_id(db, source_project_group))
    if channel:
        filters.append(CustomerAlert.channel == channel)
    total = db.scalar(select(func.count(CustomerAlert.id)).where(*filters)) or 0
    priority_order = case((CustomerAlert.priority == "P0", 0), (CustomerAlert.priority == "P1", 1), else_=2)
    statement = (
        select(CustomerAlert)
        .where(*filters)
        .order_by(priority_order, CustomerAlert.score.desc(), CustomerAlert.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    alerts = db.scalars(statement).unique().all()
    return AlertListResponse(
        items=[_summary(alert) for alert in alerts],
        total=int(total),
        page=page,
        page_size=page_size,
    )


def _timeline(db: Session, alert: CustomerAlert) -> list[TimelineItem]:
    items: list[TimelineItem] = []
    events = db.scalars(
        select(CustomerEvent)
        .where(CustomerEvent.customer_key == alert.customer_key)
        .order_by(CustomerEvent.occurred_at)
    ).all()
    for event in events:
        metadata_note = None
        if event.event_type == "app_stay" and event.event_metadata.get("duration_seconds"):
            minutes = round(float(event.event_metadata["duration_seconds"]) / 60)
            metadata_note = f"停留约 {minutes} 分钟"
        elif event.event_type == "payment_failed":
            metadata_note = str(event.event_metadata.get("failure_reason") or "支付未完成")
        items.append(
            TimelineItem(
                id=f"event:{event.event_id}",
                occurred_at=event.occurred_at,
                kind="customer_event",
                key=event.event_type,
                label=EVENT_LABELS.get(event.event_type, event.event_type),
                note=metadata_note,
                amount=float(event.amount) if event.amount is not None else None,
                currency=event.currency,
            )
        )
    claims = db.scalars(
        select(AuditLog)
        .where(
            AuditLog.entity_type == "customer_alert",
            AuditLog.entity_id == alert.id,
            AuditLog.action == "claim",
        )
        .order_by(AuditLog.created_at)
    ).all()
    for claim in claims:
        group = claim.after_state.get("project_group")
        code = claim.after_state.get("project_code")
        items.append(
            TimelineItem(
                id=f"audit:{claim.id}",
                occurred_at=claim.created_at,
                kind="claim",
                key="claim",
                label="领取跟进",
                note=f"{group} · {code}" if group and code else None,
            )
        )
    followups = db.scalars(
        select(FollowupRecord)
        .where(FollowupRecord.alert_id == alert.id)
        .order_by(FollowupRecord.created_at)
    ).all()
    for record in followups:
        note_parts = [record.note] if record.note else []
        if record.next_followup_at:
            note_parts.append(f"下次回访：{record.next_followup_at.isoformat()}")
        items.append(
            TimelineItem(
                id=f"followup:{record.id}",
                occurred_at=record.created_at,
                kind="followup",
                key=record.result,
                label=FOLLOWUP_LABELS.get(record.result, record.result),
                note="；".join(note_parts) or None,
            )
        )
    return sorted(items, key=lambda item: ensure_aware_utc(item.occurred_at))


def get_alert(db: Session, alert_id: str) -> AlertDetail:
    alert = db.get(CustomerAlert, alert_id)
    if alert is None:
        raise WorkflowError(404, "alert_not_found", "预警不存在")
    summary = _summary(alert)
    return AlertDetail(**summary.model_dump(), timeline=_timeline(db, alert))


def _alert_state(alert: CustomerAlert) -> dict:
    return {
        "status": alert.status,
        "project_group": alert.project_group.code if alert.project_group else None,
        "project_code": alert.project_code,
        "version": alert.version,
        "next_followup_at": alert.next_followup_at.isoformat() if alert.next_followup_at else None,
    }


def _conflict_or_missing(db: Session, alert_id: str) -> WorkflowError:
    exists = db.scalar(select(CustomerAlert.id).where(CustomerAlert.id == alert_id))
    if exists is None:
        return WorkflowError(404, "alert_not_found", "预警不存在")
    return WorkflowError(409, "version_conflict", "预警已被其他人更新，请刷新后重试")


def claim_alert(
    db: Session,
    alert_id: str,
    payload: ClaimAlertRequest,
    actor: Principal,
    request_id: str | None,
) -> AlertDetail:
    group = db.scalar(
        select(ProjectGroup).where(ProjectGroup.code == payload.project_group, ProjectGroup.is_active.is_(True))
    )
    if group is None:
        raise WorkflowError(422, "unknown_project_group", "项目组不存在或已停用")
    before = db.get(CustomerAlert, alert_id)
    if before is None:
        raise WorkflowError(404, "alert_not_found", "预警不存在")
    before_state = _alert_state(before)
    now = utcnow()
    result = db.execute(
        update(CustomerAlert)
        .where(
            CustomerAlert.id == alert_id,
            CustomerAlert.version == payload.expected_version,
            CustomerAlert.status == "open",
        )
        .values(
            project_group_id=group.id,
            project_code=payload.project_code,
            claimed_by=actor.audit_actor,
            status="claimed",
            updated_at=now,
            version=CustomerAlert.version + 1,
        )
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        db.rollback()
        raise _conflict_or_missing(db, alert_id)
    after_state = {
        "status": "claimed",
        "project_group": group.code,
        "project_code": payload.project_code,
        "version": payload.expected_version + 1,
        "next_followup_at": None,
    }
    db.add(
        AuditLog(
            entity_type="customer_alert",
            entity_id=alert_id,
            action="claim",
            actor=actor.audit_actor,
            before_state=before_state,
            after_state=after_state,
            request_id=request_id,
        )
    )
    db.commit()
    db.expire_all()
    return get_alert(db, alert_id)


def update_result(
    db: Session,
    alert_id: str,
    payload: UpdateAlertResultRequest,
    actor: Principal,
    request_id: str | None,
) -> AlertDetail:
    before = db.get(CustomerAlert, alert_id)
    if before is None:
        raise WorkflowError(404, "alert_not_found", "预警不存在")
    if before.project_group_id is None or before.project_code is None:
        raise WorkflowError(409, "alert_not_claimed", "请先领取该预警，再更新跟进结果")
    before_state = _alert_state(before)
    new_status = STATUS_BY_RESULT[payload.result.value]
    now = utcnow()
    result = db.execute(
        update(CustomerAlert)
        .where(
            CustomerAlert.id == alert_id,
            CustomerAlert.version == payload.expected_version,
            CustomerAlert.status.notin_(("converted", "closed")),
        )
        .values(
            status=new_status,
            next_followup_at=payload.next_followup_at,
            updated_at=now,
            version=CustomerAlert.version + 1,
        )
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        db.rollback()
        raise _conflict_or_missing(db, alert_id)
    db.add(
        FollowupRecord(
            alert_id=alert_id,
            result=payload.result.value,
            note=payload.note,
            project_group_id=before.project_group_id,
            project_code=before.project_code,
            next_followup_at=payload.next_followup_at,
            actor=actor.audit_actor,
            created_at=now,
        )
    )
    after_state = {
        "status": new_status,
        "project_group": before.project_group.code if before.project_group else None,
        "project_code": before.project_code,
        "version": payload.expected_version + 1,
        "next_followup_at": payload.next_followup_at.isoformat() if payload.next_followup_at else None,
        "result": payload.result.value,
    }
    db.add(
        AuditLog(
            entity_type="customer_alert",
            entity_id=alert_id,
            action="update_result",
            actor=actor.audit_actor,
            before_state=before_state,
            after_state=after_state,
            request_id=request_id,
            created_at=now,
        )
    )
    db.commit()
    db.expire_all()
    return get_alert(db, alert_id)
