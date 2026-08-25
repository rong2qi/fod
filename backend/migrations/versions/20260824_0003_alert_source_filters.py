"""Preserve immutable alert source attribution for dashboard filtering.

Only alerts whose canonical ``alert_type:event_id`` key identifies one event
for the same anonymous customer are backfilled.  Imported/manual and
ambiguous history intentionally remains unattributed rather than guessing.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20260824_0003"
down_revision = "20260821_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("customer_alerts") as batch:
        batch.add_column(sa.Column("source_project_group_id", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("channel", sa.String(length=64), nullable=True))
        batch.create_foreign_key(
            "fk_customer_alerts_source_project_group_id_project_groups",
            "project_groups",
            ["source_project_group_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch.create_index("ix_customer_alerts_source_project_group_id", ["source_project_group_id"])
        batch.create_index("ix_customer_alerts_channel", ["channel"])

    bind = op.get_bind()
    alerts = sa.table(
        "customer_alerts",
        sa.column("id", sa.String),
        sa.column("dedupe_key", sa.String),
        sa.column("customer_key", sa.String),
        sa.column("alert_type", sa.String),
        sa.column("source_project_group_id", sa.Integer),
        sa.column("channel", sa.String),
    )
    events = sa.table(
        "customer_events",
        sa.column("event_id", sa.String),
        sa.column("customer_key", sa.String),
        sa.column("project_group_id", sa.Integer),
        sa.column("channel", sa.String),
    )
    matches = bind.execute(
        sa.select(
            alerts.c.id,
            events.c.project_group_id,
            events.c.channel,
        ).select_from(
            alerts.join(
                events,
                sa.and_(
                    alerts.c.dedupe_key == alerts.c.alert_type + sa.literal(":") + events.c.event_id,
                    alerts.c.customer_key == events.c.customer_key,
                ),
            )
        )
    ).mappings()
    for match in matches:
        bind.execute(
            sa.update(alerts)
            .where(alerts.c.id == match["id"])
            .values(
                source_project_group_id=match["project_group_id"],
                channel=match["channel"],
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("customer_alerts") as batch:
        batch.drop_index("ix_customer_alerts_channel")
        batch.drop_index("ix_customer_alerts_source_project_group_id")
        batch.drop_constraint("fk_customer_alerts_source_project_group_id_project_groups", type_="foreignkey")
        batch.drop_column("channel")
        batch.drop_column("source_project_group_id")
