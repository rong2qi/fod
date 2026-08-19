"""Create the initial FOD operational schema.

Revision ID: 20260819_0001
Revises: None
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20260819_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "project_groups",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("code", sa.String(length=16), nullable=False),
        sa.Column("display_name", sa.String(length=64), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_project_groups_code", "project_groups", ["code"], unique=True)

    op.create_table(
        "customer_events",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("event_id", sa.String(length=80), nullable=False),
        sa.Column("customer_key", sa.String(length=80), nullable=False),
        sa.Column("event_type", sa.String(length=40), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("project_group_id", sa.Integer(), nullable=True),
        sa.Column("channel", sa.String(length=64), nullable=True),
        sa.Column("content_id", sa.String(length=80), nullable=True),
        sa.Column("poster_id", sa.String(length=80), nullable=True),
        sa.Column("source_name", sa.String(length=120), nullable=True),
        sa.Column("amount", sa.Numeric(precision=18, scale=2), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=True),
        sa.Column("event_metadata", sa.JSON(), nullable=False),
        sa.Column("imported_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("amount IS NULL OR amount >= 0", name="ck_event_amount_nonnegative"),
        sa.ForeignKeyConstraint(["project_group_id"], ["project_groups.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_customer_events_event_id", "customer_events", ["event_id"], unique=True)
    op.create_index("ix_customer_events_customer_key", "customer_events", ["customer_key"], unique=False)
    op.create_index("ix_customer_events_event_type", "customer_events", ["event_type"], unique=False)
    op.create_index("ix_customer_events_occurred_at", "customer_events", ["occurred_at"], unique=False)
    op.create_index("ix_customer_events_channel", "customer_events", ["channel"], unique=False)
    op.create_index("ix_customer_events_content_id", "customer_events", ["content_id"], unique=False)
    op.create_index(
        "ix_customer_events_customer_time",
        "customer_events",
        ["customer_key", "occurred_at"],
        unique=False,
    )
    op.create_index(
        "ix_customer_events_type_time",
        "customer_events",
        ["event_type", "occurred_at"],
        unique=False,
    )

    op.create_table(
        "customer_alerts",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("dedupe_key", sa.String(length=180), nullable=False),
        sa.Column("customer_key", sa.String(length=80), nullable=False),
        sa.Column("alert_type", sa.String(length=48), nullable=False),
        sa.Column("reason", sa.String(length=240), nullable=False),
        sa.Column("priority", sa.String(length=2), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("score", sa.Integer(), nullable=False),
        sa.Column("source_name", sa.String(length=120), nullable=True),
        sa.Column("amount", sa.Numeric(precision=18, scale=2), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("project_group_id", sa.Integer(), nullable=True),
        sa.Column("project_code", sa.String(length=32), nullable=True),
        sa.Column("claimed_by", sa.String(length=80), nullable=True),
        sa.Column("next_followup_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("priority IN ('P0','P1','P2')", name="ck_alert_priority"),
        sa.CheckConstraint(
            "status IN ('open','claimed','waiting_feedback','scheduled_callback','converted','closed')",
            name="ck_alert_status",
        ),
        sa.CheckConstraint("amount IS NULL OR amount >= 0", name="ck_alert_amount_nonnegative"),
        sa.ForeignKeyConstraint(["project_group_id"], ["project_groups.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("dedupe_key"),
    )
    op.create_index("ix_customer_alerts_alert_type", "customer_alerts", ["alert_type"], unique=False)
    op.create_index("ix_customer_alerts_customer_key", "customer_alerts", ["customer_key"], unique=False)
    op.create_index("ix_customer_alerts_created_at", "customer_alerts", ["created_at"], unique=False)
    op.create_index(
        "ix_customer_alerts_queue",
        "customer_alerts",
        ["status", "priority", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_customer_alerts_customer",
        "customer_alerts",
        ["customer_key", "created_at"],
        unique=False,
    )

    op.create_table(
        "followup_records",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("alert_id", sa.String(length=36), nullable=False),
        sa.Column("result", sa.String(length=24), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("project_group_id", sa.Integer(), nullable=True),
        sa.Column("project_code", sa.String(length=32), nullable=True),
        sa.Column("next_followup_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("actor", sa.String(length=80), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "result IN ('continue_followup','waiting_feedback','scheduled_callback','converted','closed')",
            name="ck_followup_result",
        ),
        sa.ForeignKeyConstraint(["alert_id"], ["customer_alerts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_group_id"], ["project_groups.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_followup_alert_time",
        "followup_records",
        ["alert_id", "created_at"],
        unique=False,
    )

    op.create_table(
        "metric_snapshots",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("period_type", sa.String(length=8), nullable=False),
        sa.Column("snapshot_date", sa.Date(), nullable=False),
        sa.Column("project_group_id", sa.Integer(), nullable=True),
        sa.Column("metric_key", sa.String(length=64), nullable=False),
        sa.Column("value", sa.Numeric(precision=20, scale=4), nullable=False),
        sa.Column("dimensions", sa.JSON(), nullable=False),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("period_type IN ('day','week','month')", name="ck_snapshot_period"),
        sa.ForeignKeyConstraint(["project_group_id"], ["project_groups.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "period_type",
            "snapshot_date",
            "project_group_id",
            "metric_key",
            name="uq_metric_snapshot",
        ),
    )
    op.create_index(
        "ix_metric_snapshots_lookup",
        "metric_snapshots",
        ["period_type", "snapshot_date", "metric_key"],
        unique=False,
    )

    op.create_table(
        "audit_logs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("entity_type", sa.String(length=32), nullable=False),
        sa.Column("entity_id", sa.String(length=80), nullable=False),
        sa.Column("action", sa.String(length=48), nullable=False),
        sa.Column("actor", sa.String(length=80), nullable=False),
        sa.Column("before_state", sa.JSON(), nullable=False),
        sa.Column("after_state", sa.JSON(), nullable=False),
        sa.Column("request_id", sa.String(length=80), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_audit_entity_time",
        "audit_logs",
        ["entity_type", "entity_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_table("audit_logs")
    op.drop_table("metric_snapshots")
    op.drop_table("followup_records")
    op.drop_table("customer_alerts")
    op.drop_table("customer_events")
    op.drop_table("project_groups")
