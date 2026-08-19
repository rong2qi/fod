from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_uuid() -> str:
    return str(uuid.uuid4())


class ProjectGroup(Base):
    __tablename__ = "project_groups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(16), unique=True, nullable=False, index=True)
    display_name: Mapped[str] = mapped_column(String(64), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class CustomerEvent(Base):
    __tablename__ = "customer_events"
    __table_args__ = (
        CheckConstraint("amount IS NULL OR amount >= 0", name="ck_event_amount_nonnegative"),
        Index("ix_customer_events_customer_time", "customer_key", "occurred_at"),
        Index("ix_customer_events_type_time", "event_type", "occurred_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String(80), unique=True, nullable=False, index=True)
    customer_key: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    event_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    project_group_id: Mapped[int | None] = mapped_column(ForeignKey("project_groups.id", ondelete="SET NULL"), nullable=True)
    channel: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    content_id: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    poster_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    source_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    event_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    project_group: Mapped[ProjectGroup | None] = relationship(lazy="joined")


class CustomerAlert(Base):
    __tablename__ = "customer_alerts"
    __table_args__ = (
        CheckConstraint("priority IN ('P0','P1','P2')", name="ck_alert_priority"),
        CheckConstraint(
            "status IN ('open','claimed','waiting_feedback','scheduled_callback','converted','closed')",
            name="ck_alert_status",
        ),
        CheckConstraint("amount IS NULL OR amount >= 0", name="ck_alert_amount_nonnegative"),
        Index("ix_customer_alerts_queue", "status", "priority", "created_at"),
        Index("ix_customer_alerts_customer", "customer_key", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    dedupe_key: Mapped[str] = mapped_column(String(180), unique=True, nullable=False)
    customer_key: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    alert_type: Mapped[str] = mapped_column(String(48), nullable=False, index=True)
    reason: Mapped[str] = mapped_column(String(240), nullable=False)
    priority: Mapped[str] = mapped_column(String(2), nullable=False, default="P1")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="open")
    score: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    source_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="CNY")
    project_group_id: Mapped[int | None] = mapped_column(ForeignKey("project_groups.id", ondelete="SET NULL"), nullable=True)
    project_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    claimed_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    next_followup_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    project_group: Mapped[ProjectGroup | None] = relationship(lazy="joined")
    followups: Mapped[list[FollowupRecord]] = relationship(back_populates="alert", cascade="all, delete-orphan")


class FollowupRecord(Base):
    __tablename__ = "followup_records"
    __table_args__ = (
        CheckConstraint(
            "result IN ('continue_followup','waiting_feedback','scheduled_callback','converted','closed')",
            name="ck_followup_result",
        ),
        Index("ix_followup_alert_time", "alert_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    alert_id: Mapped[str] = mapped_column(ForeignKey("customer_alerts.id", ondelete="CASCADE"), nullable=False)
    result: Mapped[str] = mapped_column(String(24), nullable=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    project_group_id: Mapped[int | None] = mapped_column(ForeignKey("project_groups.id", ondelete="SET NULL"), nullable=True)
    project_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    next_followup_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    actor: Mapped[str] = mapped_column(String(80), nullable=False, default="fod-dashboard")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    alert: Mapped[CustomerAlert] = relationship(back_populates="followups")
    project_group: Mapped[ProjectGroup | None] = relationship(lazy="joined")


class MetricSnapshot(Base):
    __tablename__ = "metric_snapshots"
    __table_args__ = (
        UniqueConstraint("period_type", "snapshot_date", "project_group_id", "metric_key", name="uq_metric_snapshot"),
        CheckConstraint("period_type IN ('day','week','month')", name="ck_snapshot_period"),
        Index("ix_metric_snapshots_lookup", "period_type", "snapshot_date", "metric_key"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    period_type: Mapped[str] = mapped_column(String(8), nullable=False)
    snapshot_date: Mapped[date] = mapped_column(Date, nullable=False)
    project_group_id: Mapped[int | None] = mapped_column(ForeignKey("project_groups.id", ondelete="CASCADE"), nullable=True)
    metric_key: Mapped[str] = mapped_column(String(64), nullable=False)
    value: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False, default=Decimal("0"))
    dimensions: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    project_group: Mapped[ProjectGroup | None] = relationship(lazy="joined")


class AuditLog(Base):
    __tablename__ = "audit_logs"
    __table_args__ = (Index("ix_audit_entity_time", "entity_type", "entity_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(80), nullable=False)
    action: Mapped[str] = mapped_column(String(48), nullable=False)
    actor: Mapped[str] = mapped_column(String(80), nullable=False, default="fod-dashboard")
    before_state: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    after_state: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    request_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
