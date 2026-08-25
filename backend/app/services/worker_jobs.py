from __future__ import annotations

import logging
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import CustomerAlert, CustomerEvent, MetricSnapshot, ProjectGroup, utcnow
from .dashboard import OPEN_ALERT_STATUSES, PAID_EVENT_TYPES
from .time_windows import ensure_aware_utc, period_window

logger = logging.getLogger(__name__)


ALERT_REASONS = {
    "payment_failed": "支付失败后仍未完成支付",
    "registered_no_deposit": "完成注册后仍未入金",
    "trial_no_conversion": "已领取体验金但尚未完成支付",
    "high_stay_no_register": "高停留客户仍未完成注册",
}


def _has_later(events: list[CustomerEvent], event_types: tuple[str, ...], after: datetime) -> bool:
    after_utc = ensure_aware_utc(after)
    return any(
        event.event_type in event_types and ensure_aware_utc(event.occurred_at) > after_utc
        for event in events
    )


def compute_alerts(db: Session, settings: Settings) -> int:
    """Create rule-based alerts idempotently from recent non-seed events."""

    now = datetime.now(timezone.utc)
    since = now - timedelta(days=7)
    recent = db.scalars(
        select(CustomerEvent)
        .where(CustomerEvent.occurred_at >= since)
        .order_by(CustomerEvent.customer_key, CustomerEvent.occurred_at)
    ).all()
    by_customer: dict[str, list[CustomerEvent]] = defaultdict(list)
    for event in recent:
        if event.event_metadata.get("seed") is True:
            continue
        by_customer[event.customer_key].append(event)

    active_pairs = set(
        db.execute(
            select(CustomerAlert.customer_key, CustomerAlert.alert_type).where(
                CustomerAlert.status.in_(OPEN_ALERT_STATUSES)
            )
        ).all()
    )
    created = 0
    for customer_key, events in by_customer.items():
        candidates: list[tuple[str, CustomerEvent, str, int]] = []
        failures = [event for event in events if event.event_type == "payment_failed"]
        if failures:
            source = failures[-1]
            if not _has_later(events, PAID_EVENT_TYPES, source.occurred_at):
                candidates.append(("payment_failed", source, "P0", 96))
        registrations = [event for event in events if event.event_type == "register"]
        if registrations:
            source = registrations[-1]
            if now - ensure_aware_utc(source.occurred_at) >= timedelta(hours=2) and not _has_later(
                events, ("deposit",), source.occurred_at
            ):
                candidates.append(("registered_no_deposit", source, "P1", 84))
        trials = [event for event in events if event.event_type == "trial_credit"]
        if trials:
            source = trials[-1]
            if now - ensure_aware_utc(source.occurred_at) >= timedelta(hours=6) and not _has_later(
                events, PAID_EVENT_TYPES, source.occurred_at
            ):
                candidates.append(("trial_no_conversion", source, "P1", 81))
        stays = [
            event
            for event in events
            if event.event_type == "app_stay" and float(event.event_metadata.get("duration_seconds", 0)) >= 1200
        ]
        if stays:
            source = stays[-1]
            if not _has_later(events, ("register",), source.occurred_at):
                candidates.append(("high_stay_no_register", source, "P2", 72))

        # One active alert of each rule per customer; older triggering events remain auditable.
        for alert_type, source, priority, score in candidates:
            if (customer_key, alert_type) in active_pairs:
                continue
            dedupe_key = f"{alert_type}:{source.event_id}"
            if db.scalar(select(CustomerAlert.id).where(CustomerAlert.dedupe_key == dedupe_key)):
                continue
            db.add(
                CustomerAlert(
                    dedupe_key=dedupe_key,
                    customer_key=customer_key,
                    alert_type=alert_type,
                    reason=ALERT_REASONS[alert_type],
                    priority=priority,
                    status="open",
                    score=score,
                    source_name=source.source_name or source.channel,
                    amount=source.amount,
                    currency=source.currency or "CNY",
                    source_project_group_id=source.project_group_id,
                    channel=source.channel,
                    created_at=now,
                    updated_at=now,
                )
            )
            active_pairs.add((customer_key, alert_type))
            created += 1
    db.commit()
    return created


def _snapshot_upsert(
    db: Session,
    *,
    period: str,
    snapshot_date: date,
    group_id: int | None,
    metric_key: str,
    value: Decimal,
) -> None:
    record = db.scalar(
        select(MetricSnapshot).where(
            MetricSnapshot.period_type == period,
            MetricSnapshot.snapshot_date == snapshot_date,
            MetricSnapshot.project_group_id == group_id,
            MetricSnapshot.metric_key == metric_key,
        )
    )
    if record:
        record.value = value
        record.generated_at = utcnow()
    else:
        db.add(
            MetricSnapshot(
                period_type=period,
                snapshot_date=snapshot_date,
                project_group_id=group_id,
                metric_key=metric_key,
                value=value,
                dimensions={},
            )
        )


def compute_snapshots(db: Session, settings: Settings) -> int:
    """Refresh day/week/month aggregates for the global view and every active group."""

    groups = db.scalars(select(ProjectGroup).where(ProjectGroup.is_active.is_(True))).all()
    now = datetime.now(timezone.utc)
    tz = ZoneInfo(settings.timezone)
    written = 0
    for period in ("day", "week", "month"):
        start, end = period_window(period, settings.timezone, now)
        snapshot_date = start.astimezone(tz).date()
        for group in [None, *groups]:
            statement = select(CustomerEvent).where(
                CustomerEvent.occurred_at >= start, CustomerEvent.occurred_at < end
            )
            if group:
                statement = statement.where(CustomerEvent.project_group_id == group.id)
            events = db.scalars(statement).all()
            customers: dict[str, set[str]] = defaultdict(set)
            for event in events:
                customers[event.event_type].add(event.customer_key)
                if event.event_type in PAID_EVENT_TYPES:
                    customers["paid"].add(event.customer_key)
            revenue = sum(
                Decimal(event.amount or 0) for event in events if event.event_type in PAID_EVENT_TYPES
            )
            metrics = {
                "scans": Decimal(len(customers["poster_scan"])),
                "registrations": Decimal(len(customers["register"])),
                "deposits": Decimal(len(customers["deposit"])),
                "paid_customers": Decimal(len(customers["paid"])),
                "revenue": revenue,
            }
            for metric_key, value in metrics.items():
                _snapshot_upsert(
                    db,
                    period=period,
                    snapshot_date=snapshot_date,
                    group_id=group.id if group else None,
                    metric_key=metric_key,
                    value=value,
                )
                written += 1
    db.commit()
    return written


def run_worker_cycle(db: Session, settings: Settings) -> dict[str, int]:
    alerts_created = compute_alerts(db, settings)
    snapshots_written = compute_snapshots(db, settings)
    logger.info(
        "worker_cycle_complete",
        extra={"alerts_created": alerts_created, "snapshots_written": snapshots_written},
    )
    return {"alerts_created": alerts_created, "snapshots_written": snapshots_written}
