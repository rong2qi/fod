from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Iterable
from zoneinfo import ZoneInfo

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import CustomerAlert, CustomerEvent, ProjectGroup
from ..schemas import (
    AttributionRanking,
    DashboardOverview,
    DashboardTrend,
    FunnelStep,
    MetricComparisons,
    OverviewMetrics,
    ProjectGroupRanking,
    RankingsResponse,
    TrendPoint,
    TrendSeries,
)
from .alerts import WorkflowError
from .time_windows import comparison_windows, ensure_aware_utc, percent_change, period_window


PAID_EVENT_TYPES = ("payment_success", "recovered_payment")
OPEN_ALERT_STATUSES = ("open", "claimed", "waiting_feedback", "scheduled_callback")


def _group_id(db: Session, code: str | None) -> int | None:
    if not code:
        return None
    group_id = db.scalar(
        select(ProjectGroup.id).where(
            ProjectGroup.code == code.lower(),
            ProjectGroup.is_active.is_(True),
        )
    )
    if group_id is None:
        raise WorkflowError(422, "unknown_project_group", "项目组不存在或已停用")
    return group_id


def _event_query(
    start: datetime,
    end: datetime,
    group_id: int | None,
    channel: str | None,
) -> Select:
    statement = select(CustomerEvent).where(CustomerEvent.occurred_at >= start, CustomerEvent.occurred_at < end)
    if group_id is not None:
        statement = statement.where(CustomerEvent.project_group_id == group_id)
    if channel:
        statement = statement.where(CustomerEvent.channel == channel)
    return statement


def _event_sets(events: Iterable[CustomerEvent]) -> dict[str, set[str]]:
    result: dict[str, set[str]] = defaultdict(set)
    for event in events:
        result[event.event_type].add(event.customer_key)
        if event.event_type in PAID_EVENT_TYPES:
            result["paid"].add(event.customer_key)
    return result


def _funnel(sets: dict[str, set[str]]) -> list[FunnelStep]:
    definitions = (
        ("poster_scan", "海报扫码"),
        ("register", "完成注册"),
        ("deposit", "完成入金"),
        ("paid", "支付成功"),
    )
    counts = [len(sets[key]) for key, _ in definitions]
    first = counts[0]
    steps: list[FunnelStep] = []
    for index, ((key, label), count) in enumerate(zip(definitions, counts, strict=True)):
        previous = counts[index - 1] if index else count
        steps.append(
            FunnelStep(
                key=key,
                label=label,
                count=count,
                step_conversion_rate=round(count / previous * 100, 1) if previous else 0.0,
                overall_conversion_rate=round(count / first * 100, 1) if first else 0.0,
                dropoff_count=max(previous - count, 0) if index else 0,
            )
        )
    return steps


def _alert_counts(
    db: Session,
    start: datetime,
    end: datetime,
    group_id: int | None,
    channel: str | None,
) -> tuple[int, int, int, int]:
    filters = [CustomerAlert.created_at >= start, CustomerAlert.created_at < end]
    if group_id is not None:
        filters.append(CustomerAlert.source_project_group_id == group_id)
    if channel:
        filters.append(CustomerAlert.channel == channel)
    rows = db.scalars(select(CustomerAlert).where(*filters)).all()
    active = [row for row in rows if row.status in OPEN_ALERT_STATUSES]
    payment_failures = [row for row in rows if row.alert_type == "payment_failed"]
    recovered = [row for row in payment_failures if row.status == "converted"]
    return len(active), sum(row.priority == "P0" for row in active), len(payment_failures), len(recovered)


def _metrics_for_window(
    db: Session,
    start: datetime,
    end: datetime,
    group_id: int | None,
    channel: str | None,
) -> tuple[OverviewMetrics, list[FunnelStep]]:
    events = db.scalars(_event_query(start, end, group_id, channel)).all()
    sets = _event_sets(events)
    funnel = _funnel(sets)
    scans = len(sets["poster_scan"])
    paid = len(sets["paid"])
    recovered_amount = sum(
        Decimal(event.amount or 0) for event in events if event.event_type == "recovered_payment"
    )
    open_alerts, p0_alerts, failed, recovered = _alert_counts(db, start, end, group_id, channel)
    metrics = OverviewMetrics(
        paid_customers=paid,
        scan_to_payment_rate=round(paid / scans * 100, 1) if scans else 0.0,
        open_alerts=open_alerts,
        p0_alerts=p0_alerts,
        recovered_amount=float(recovered_amount),
        recovery_rate=round(recovered / failed * 100, 1) if failed else 0.0,
    )
    return metrics, funnel


def get_overview(
    db: Session,
    settings: Settings,
    period: str,
    project_group: str | None,
    channel: str | None,
) -> DashboardOverview:
    start, end, prior_start, prior_end = comparison_windows(period, settings.timezone)
    group_id = _group_id(db, project_group)
    current, funnel = _metrics_for_window(db, start, end, group_id, channel)
    previous, _ = _metrics_for_window(db, prior_start, prior_end, group_id, channel)
    updated_event = db.scalar(select(func.max(CustomerEvent.occurred_at)))
    updated_alert = db.scalar(select(func.max(CustomerAlert.updated_at)))
    candidates = [ensure_aware_utc(value) for value in (updated_event, updated_alert) if value]
    updated_at = max(candidates, default=datetime.now(timezone.utc))
    return DashboardOverview(
        period=period,
        timezone=settings.timezone,
        updated_at=updated_at,
        funnel=funnel,
        metrics=current,
        comparisons=MetricComparisons(
            paid_customers_delta=percent_change(current.paid_customers, previous.paid_customers),
            scan_to_payment_rate_delta=round(
                current.scan_to_payment_rate - previous.scan_to_payment_rate, 1
            ),
            open_alerts_delta=percent_change(current.open_alerts, previous.open_alerts),
            recovered_amount_delta=percent_change(current.recovered_amount, previous.recovered_amount),
        ),
    )


def get_trend(
    db: Session,
    settings: Settings,
    period: str,
    days: int,
    project_group: str | None,
    channel: str | None,
) -> DashboardTrend:
    tz = ZoneInfo(settings.timezone)
    local_today = datetime.now(timezone.utc).astimezone(tz).date()
    range_days = {"day": days, "week": 7, "month": 30}[period]
    first_day = local_today - timedelta(days=range_days - 1)
    start = datetime.combine(first_day, datetime.min.time(), tzinfo=tz).astimezone(timezone.utc)
    end = datetime.combine(local_today + timedelta(days=1), datetime.min.time(), tzinfo=tz).astimezone(timezone.utc)
    group_id = _group_id(db, project_group)
    events = db.scalars(_event_query(start, end, group_id, channel)).all()
    alerts_query = select(CustomerAlert).where(CustomerAlert.created_at >= start, CustomerAlert.created_at < end)
    if group_id is not None:
        alerts_query = alerts_query.where(CustomerAlert.source_project_group_id == group_id)
    if channel:
        alerts_query = alerts_query.where(CustomerAlert.channel == channel)
    alerts = db.scalars(alerts_query).all()

    values: dict[str, dict[date, set[str] | int]] = {
        "registrations": defaultdict(set),
        "payments": defaultdict(set),
        "alerts": defaultdict(int),
    }
    for event in events:
        local_date = ensure_aware_utc(event.occurred_at).astimezone(tz).date()
        if event.event_type == "register":
            values["registrations"][local_date].add(event.customer_key)  # type: ignore[union-attr]
        if event.event_type in PAID_EVENT_TYPES:
            values["payments"][local_date].add(event.customer_key)  # type: ignore[union-attr]
    for alert in alerts:
        local_date = ensure_aware_utc(alert.created_at).astimezone(tz).date()
        values["alerts"][local_date] += 1  # type: ignore[operator]

    labels = {"registrations": "注册客户", "payments": "支付客户", "alerts": "新增预警"}
    series: list[TrendSeries] = []
    for key in ("registrations", "payments", "alerts"):
        points: list[TrendPoint] = []
        for offset in range(range_days):
            current_day = first_day + timedelta(days=offset)
            raw = values[key].get(current_day, set() if key != "alerts" else 0)
            value = len(raw) if isinstance(raw, set) else raw
            points.append(TrendPoint(date=current_day, value=float(value)))
        series.append(TrendSeries(key=key, label=labels[key], points=points))
    return DashboardTrend(period=period, timezone=settings.timezone, series=series)


def _attribution_rows(events: list[CustomerEvent], attribute: str) -> list[AttributionRanking]:
    buckets: dict[str, list[CustomerEvent]] = defaultdict(list)
    for event in events:
        name = getattr(event, attribute) or "未归因"
        buckets[name].append(event)
    raw_rows: list[tuple[str, int, int, int, float, float]] = []
    for name, bucket in buckets.items():
        sets = _event_sets(bucket)
        scans = len(sets["poster_scan"])
        registrations = len(sets["register"])
        paid = len(sets["paid"])
        revenue = float(
            sum(Decimal(event.amount or 0) for event in bucket if event.event_type in PAID_EVENT_TYPES)
        )
        conversion = round(paid / scans * 100, 1) if scans else 0.0
        raw_rows.append((name, scans, registrations, paid, conversion, revenue))
    raw_rows.sort(key=lambda row: (row[3], row[4], row[5]), reverse=True)
    return [
        AttributionRanking(
            rank=index,
            name=row[0],
            scans=row[1],
            registrations=row[2],
            paid_customers=row[3],
            conversion_rate=row[4],
            revenue=row[5],
        )
        for index, row in enumerate(raw_rows[:10], 1)
    ]


def get_rankings(
    db: Session,
    settings: Settings,
    period: str,
    project_group: str | None,
    channel: str | None,
) -> RankingsResponse:
    start, end, prior_start, prior_end = comparison_windows(period, settings.timezone)
    group_id = _group_id(db, project_group)
    groups = db.scalars(select(ProjectGroup).where(ProjectGroup.is_active.is_(True)).order_by(ProjectGroup.code)).all()
    events = db.scalars(_event_query(start, end, group_id, channel)).all()
    previous_events = db.scalars(_event_query(prior_start, prior_end, group_id, channel)).all()
    group_rows: list[tuple[str, float, int, float, float]] = []
    for group in groups:
        bucket = [event for event in events if event.project_group_id == group.id]
        previous_bucket = [event for event in previous_events if event.project_group_id == group.id]
        sets = _event_sets(bucket)
        previous_sets = _event_sets(previous_bucket)
        scans, paid = len(sets["poster_scan"]), len(sets["paid"])
        previous_scans, previous_paid = len(previous_sets["poster_scan"]), len(previous_sets["paid"])
        conversion = round(paid / scans * 100, 1) if scans else 0.0
        previous_conversion = round(previous_paid / previous_scans * 100, 1) if previous_scans else 0.0
        revenue = float(
            sum(Decimal(event.amount or 0) for event in bucket if event.event_type in PAID_EVENT_TYPES)
        )
        group_rows.append((group.code, conversion, paid, revenue, round(conversion - previous_conversion, 1)))
    group_rows.sort(key=lambda row: (row[2], row[1], row[3]), reverse=True)
    project_groups = [
        ProjectGroupRanking(
            rank=index,
            name=row[0],
            conversion_rate=row[1],
            paid_customers=row[2],
            revenue=row[3],
            delta=row[4],
            is_champion=index == 1,
        )
        for index, row in enumerate(group_rows, 1)
    ]
    return RankingsResponse(
        period=period,
        project_groups=project_groups,
        contents=_attribution_rows(events, "content_id"),
        channels=_attribution_rows(events, "channel"),
    )
