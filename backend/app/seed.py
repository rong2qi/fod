from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .database import SessionLocal
from .models import AuditLog, CustomerAlert, CustomerEvent, FollowupRecord, ProjectGroup


GROUPS = ("fod", "zod", "sod", "cod", "kod")
GROUP_FUNNELS = {
    "zod": (36, 31, 25, 21),
    "fod": (32, 25, 18, 15),
    "sod": (29, 21, 15, 12),
    "cod": (26, 17, 11, 8),
    "kod": (23, 14, 8, 6),
}
CHANNELS = ("视频号", "宣讲会", "伙伴转介")
CONTENTS = ("flow-poster-01", "od-video-02", "campus-talk-03")


def ensure_groups(db: Session) -> dict[str, ProjectGroup]:
    existing = {group.code: group for group in db.scalars(select(ProjectGroup)).all()}
    for code in GROUPS:
        if code not in existing:
            group = ProjectGroup(code=code, display_name=code.upper(), is_active=True)
            db.add(group)
            existing[code] = group
    db.flush()
    return existing


def _transitional_ids(db: Session) -> tuple[list[int], list[str]]:
    event_ids = [
        event_id
        for event_id, metadata in db.execute(select(CustomerEvent.id, CustomerEvent.event_metadata)).all()
        if isinstance(metadata, dict) and metadata.get("seed") is True
    ]
    alert_ids = list(
        db.scalars(select(CustomerAlert.id).where(CustomerAlert.dedupe_key.like("seed:%"))).all()
    )
    return event_ids, alert_ids


def transitional_data_status(db: Session) -> dict[str, int | bool]:
    event_ids, alert_ids = _transitional_ids(db)
    followups = 0
    audit_logs = 0
    if alert_ids:
        followups = int(
            db.scalar(select(func.count(FollowupRecord.id)).where(FollowupRecord.alert_id.in_(alert_ids))) or 0
        )
        audit_logs = int(
            db.scalar(
                select(func.count(AuditLog.id)).where(
                    AuditLog.entity_type == "customer_alert",
                    AuditLog.entity_id.in_(alert_ids),
                )
            )
            or 0
        )
    return {
        "customer_events": len(event_ids),
        "customer_alerts": len(alert_ids),
        "followup_records": followups,
        "audit_logs": audit_logs,
        "has_transitional_data": bool(event_ids or alert_ids),
    }


def purge_transitional_data(db: Session) -> dict[str, int | bool]:
    """Delete only marked transitional rows and records owned by seed alerts."""

    event_ids, alert_ids = _transitional_ids(db)
    deleted = transitional_data_status(db)
    if alert_ids:
        db.execute(delete(FollowupRecord).where(FollowupRecord.alert_id.in_(alert_ids)))
        db.execute(
            delete(AuditLog).where(
                AuditLog.entity_type == "customer_alert",
                AuditLog.entity_id.in_(alert_ids),
            )
        )
        db.execute(delete(CustomerAlert).where(CustomerAlert.id.in_(alert_ids)))
    if event_ids:
        db.execute(delete(CustomerEvent).where(CustomerEvent.id.in_(event_ids)))
    db.commit()
    return deleted


def _event(
    *,
    event_id: str,
    customer_key: str,
    event_type: str,
    occurred_at: datetime,
    group: ProjectGroup,
    channel: str,
    content_id: str,
    amount: Decimal | None = None,
    metadata: dict | None = None,
) -> CustomerEvent:
    return CustomerEvent(
        event_id=event_id,
        customer_key=customer_key,
        event_type=event_type,
        occurred_at=occurred_at.astimezone(timezone.utc),
        project_group_id=group.id,
        channel=channel,
        content_id=content_id,
        poster_id=content_id if event_type == "poster_scan" else None,
        source_name=f"{channel} · {content_id}",
        amount=amount,
        currency="CNY" if amount is not None else None,
        event_metadata={"seed": True, **(metadata or {})},
    )


def seed_demo_data(db: Session, timezone_name: str = "Asia/Shanghai") -> bool:
    """Seed deterministic transitional data once; returns True when rows were created."""

    groups = ensure_groups(db)
    event_count = db.scalar(select(func.count(CustomerEvent.id))) or 0
    if event_count:
        db.commit()
        return False

    tz = ZoneInfo(timezone_name)
    local_now = datetime.now(timezone.utc).astimezone(tz)
    events: list[CustomerEvent] = []
    for days_ago in range(14):
        day = (local_now - timedelta(days=days_ago)).date()
        base = datetime(day.year, day.month, day.day, 1, 0, tzinfo=tz)
        for group_index, code in enumerate(GROUPS):
            scans, registrations, deposits, payments = GROUP_FUNNELS[code]
            # The preceding window is a little weaker, producing meaningful comparison values.
            if days_ago >= 7:
                registrations = max(registrations - 2, 0)
                deposits = max(deposits - 2, 0)
                payments = max(payments - 2, 0)
            for index in range(scans):
                customer_key = f"cus_{day:%m%d}_{code}_{index:03d}"
                token = f"seed-{day:%Y%m%d}-{code}-{index:03d}"
                event_time = base + timedelta(minutes=group_index * 3 + index * 4)
                channel = CHANNELS[(index + group_index) % len(CHANNELS)]
                content = CONTENTS[(index + days_ago) % len(CONTENTS)]
                events.append(
                    _event(
                        event_id=f"{token}-scan",
                        customer_key=customer_key,
                        event_type="poster_scan",
                        occurred_at=event_time,
                        group=groups[code],
                        channel=channel,
                        content_id=content,
                    )
                )
                if index % 3 == 0:
                    events.append(
                        _event(
                            event_id=f"{token}-stay",
                            customer_key=customer_key,
                            event_type="app_stay",
                            occurred_at=event_time + timedelta(minutes=8),
                            group=groups[code],
                            channel=channel,
                            content_id=content,
                            metadata={"duration_seconds": 900 + index * 17},
                        )
                    )
                if index < registrations:
                    events.append(
                        _event(
                            event_id=f"{token}-register",
                            customer_key=customer_key,
                            event_type="register",
                            occurred_at=event_time + timedelta(minutes=18),
                            group=groups[code],
                            channel=channel,
                            content_id=content,
                        )
                    )
                if index < registrations and index % 2 == 0:
                    events.append(
                        _event(
                            event_id=f"{token}-trial",
                            customer_key=customer_key,
                            event_type="trial_credit",
                            occurred_at=event_time + timedelta(minutes=25),
                            group=groups[code],
                            channel=channel,
                            content_id=content,
                            amount=Decimal("550.00"),
                        )
                    )
                if index < deposits:
                    events.append(
                        _event(
                            event_id=f"{token}-deposit",
                            customer_key=customer_key,
                            event_type="deposit",
                            occurred_at=event_time + timedelta(minutes=42),
                            group=groups[code],
                            channel=channel,
                            content_id=content,
                            amount=Decimal(1000 + index * 30),
                        )
                    )
                if index < payments:
                    amount = Decimal(1680 + group_index * 90 + index * 45)
                    if index and index % 7 == 0:
                        events.append(
                            _event(
                                event_id=f"{token}-failed",
                                customer_key=customer_key,
                                event_type="payment_failed",
                                occurred_at=event_time + timedelta(minutes=55),
                                group=groups[code],
                                channel=channel,
                                content_id=content,
                                amount=amount,
                                metadata={"failure_reason": "支付通道超时"},
                            )
                        )
                        events.append(
                            _event(
                                event_id=f"{token}-recovered",
                                customer_key=customer_key,
                                event_type="recovered_payment",
                                occurred_at=event_time + timedelta(minutes=78),
                                group=groups[code],
                                channel=channel,
                                content_id=content,
                                amount=amount,
                                metadata={"recovered": True},
                            )
                        )
                    else:
                        events.append(
                            _event(
                                event_id=f"{token}-paid",
                                customer_key=customer_key,
                                event_type="payment_success",
                                occurred_at=event_time + timedelta(minutes=62),
                                group=groups[code],
                                channel=channel,
                                content_id=content,
                                amount=amount,
                            )
                        )
    db.add_all(events)
    db.flush()

    alert_specs = (
        ("cus_focus_001", "payment_failed", "支付失败后 32 分钟仍未完成", "P0", 96, "视频号 · flow-poster-01", "2680.00"),
        ("cus_focus_002", "registered_no_deposit", "完成注册 6 小时仍未入金", "P0", 92, "宣讲会 · campus-talk-03", None),
        ("cus_focus_003", "trial_no_conversion", "已领体验金且连续浏览，尚未转化", "P1", 88, "伙伴转介", "550.00"),
        ("cus_focus_004", "high_stay_no_register", "APP 停留 37 分钟但未注册", "P1", 84, "视频号 · od-video-02", None),
        ("cus_focus_005", "payment_failed", "银行卡验证失败，客户仍在线", "P1", 82, "宣讲会", "1880.00"),
        ("cus_focus_006", "registered_no_deposit", "注册后多次访问入金页", "P1", 79, "flow-poster-01", None),
        ("cus_focus_007", "trial_no_conversion", "体验金到账 24 小时未使用", "P2", 71, "伙伴转介", "550.00"),
        ("cus_focus_008", "high_stay_no_register", "网站停留 21 分钟并查看支付说明", "P2", 68, "od-video-02", None),
    )
    alert_base = local_now - timedelta(hours=3)
    alerts: list[CustomerAlert] = []
    for index, spec in enumerate(alert_specs):
        customer, alert_type, reason, priority, score, source, amount = spec
        created = (alert_base + timedelta(minutes=index * 14)).astimezone(timezone.utc)
        focus_group = groups["zod"] if index < 3 else groups[GROUPS[index % len(GROUPS)]]
        channel = CHANNELS[index % len(CHANNELS)]
        content = CONTENTS[index % len(CONTENTS)]
        alert = CustomerAlert(
            dedupe_key=f"seed:{customer}:{alert_type}",
            customer_key=customer,
            alert_type=alert_type,
            reason=reason,
            priority=priority,
            status="open",
            score=score,
            source_name=source,
            amount=Decimal(amount) if amount else None,
            currency="CNY",
            source_project_group_id=focus_group.id,
            channel=channel,
            created_at=created,
            updated_at=created,
        )
        alerts.append(alert)
        db.add(alert)
        # A short anonymous journey makes the detail panel useful before live data arrives.
        db.add_all(
            [
                _event(
                    event_id=f"focus-{index}-scan",
                    customer_key=customer,
                    event_type="poster_scan",
                    occurred_at=created - timedelta(hours=2),
                    group=focus_group,
                    channel=channel,
                    content_id=content,
                ),
                _event(
                    event_id=f"focus-{index}-stay",
                    customer_key=customer,
                    event_type="app_stay",
                    occurred_at=created - timedelta(hours=1, minutes=35),
                    group=focus_group,
                    channel=channel,
                    content_id=content,
                    metadata={"duration_seconds": 1260 + index * 110},
                ),
            ]
        )
        if alert_type != "high_stay_no_register":
            db.add(
                _event(
                    event_id=f"focus-{index}-register",
                    customer_key=customer,
                    event_type="register",
                    occurred_at=created - timedelta(hours=1),
                    group=focus_group,
                    channel=channel,
                    content_id=content,
                )
            )
        if alert_type == "payment_failed":
            db.add(
                _event(
                    event_id=f"focus-{index}-failed",
                    customer_key=customer,
                    event_type="payment_failed",
                    occurred_at=created - timedelta(minutes=32),
                    group=focus_group,
                    channel=channel,
                    content_id=content,
                    amount=Decimal(amount or "0"),
                    metadata={"failure_reason": "支付通道未完成验证"},
                )
            )
    db.flush()

    # One historical closed loop demonstrates persisted follow-up and does not enter the open queue.
    historical = CustomerAlert(
        dedupe_key="seed:cus_history_001:payment_failed",
        customer_key="cus_history_001",
        alert_type="payment_failed",
        reason="支付失败后已人工挽回",
        priority="P0",
        status="converted",
        score=95,
        source_name="视频号 · flow-poster-01",
        amount=Decimal("3280.00"),
        currency="CNY",
        source_project_group_id=groups["zod"].id,
        channel="视频号",
        project_group_id=groups["zod"].id,
        project_code="pay-h001od",
        claimed_by="seed",
        version=3,
        created_at=(local_now - timedelta(hours=7)).astimezone(timezone.utc),
        updated_at=(local_now - timedelta(hours=5)).astimezone(timezone.utc),
    )
    db.add(historical)
    db.flush()
    db.add(
        FollowupRecord(
            alert_id=historical.id,
            result="converted",
            note="确认支付链路后协助客户重新提交，已成功",
            project_group_id=groups["zod"].id,
            project_code="pay-h001od",
            actor="seed",
            created_at=historical.updated_at,
        )
    )
    db.add(
        AuditLog(
            entity_type="customer_alert",
            entity_id=historical.id,
            action="claim",
            actor="seed",
            before_state={"status": "open", "version": 1},
            after_state={"status": "claimed", "project_group": "zod", "project_code": "pay-h001od", "version": 2},
            created_at=(local_now - timedelta(hours=6, minutes=45)).astimezone(timezone.utc),
        )
    )
    db.commit()
    return True


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Inspect or purge FOD transitional seed data")
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--status", action="store_true", help="preview transitional row counts (default)")
    actions.add_argument(
        "--purge-transitional",
        action="store_true",
        help="delete marked seed rows and records associated with seed alerts",
    )
    parser.add_argument(
        "--confirm",
        action="store_true",
        help="required together with --purge-transitional",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    with SessionLocal() as db:
        before = transitional_data_status(db)
        if not args.purge_transitional:
            print(json.dumps({"action": "preview", "transitional": before}, ensure_ascii=False, indent=2))
            return 0
        if not args.confirm:
            print(
                json.dumps(
                    {
                        "action": "refused",
                        "error": "--purge-transitional requires --confirm",
                        "transitional": before,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 2
        deleted = purge_transitional_data(db)
        remaining = transitional_data_status(db)
    print(
        json.dumps(
            {"action": "purge", "deleted": deleted, "remaining": remaining},
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
