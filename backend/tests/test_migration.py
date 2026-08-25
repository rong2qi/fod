from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

from app.config import get_settings


BACKEND_DIR = Path(__file__).resolve().parents[1]
REVISION = BACKEND_DIR / "migrations" / "versions" / "20260819_0001_initial.py"


def test_initial_migration_is_explicit_and_round_trips(monkeypatch, tmp_path) -> None:
    source = REVISION.read_text(encoding="utf-8")
    assert "Base.metadata" not in source
    assert re.search(r'op\.create_table\(\s*"customer_events"', source)
    assert re.search(r'op\.create_table\(\s*"audit_logs"', source)

    database_path = tmp_path / "migration.sqlite3"
    database_url = f"sqlite:///{database_path.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    get_settings.cache_clear()
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "migrations"))

    command.upgrade(config, "head")

    engine = create_engine(database_url)
    expected_tables = {
        "project_groups",
        "customer_events",
        "customer_alerts",
        "followup_records",
        "metric_snapshots",
        "audit_logs",
        "organizations",
        "users",
        "user_identities",
        "memberships",
        "auth_sessions",
        "oidc_login_transactions",
        "security_audit_logs",
    }
    assert expected_tables <= set(inspect(engine).get_table_names())
    command.check(config)

    command.downgrade(config, "base")
    assert not (expected_tables & set(inspect(engine).get_table_names()))
    engine.dispose()
    get_settings.cache_clear()


def test_existing_0001_database_upgrades_without_losing_business_rows(monkeypatch, tmp_path) -> None:
    database_path = tmp_path / "existing.sqlite3"
    database_url = f"sqlite:///{database_path.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    get_settings.cache_clear()
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "migrations"))

    command.upgrade(config, "20260819_0001")
    # Bind as ISO text so Python 3.12's deprecated sqlite datetime adapter is
    # not invoked under this suite's warnings-as-errors policy.
    now = datetime.now(timezone.utc).isoformat()
    engine = create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(
            text("INSERT INTO project_groups (code, display_name, is_active, created_at, updated_at) VALUES (:code, :name, :active, :now, :now)"),
            {"code": "fod", "name": "FOD", "active": True, "now": now},
        )
        connection.execute(
            text("INSERT INTO customer_events (event_id, customer_key, event_type, occurred_at, event_metadata, imported_at) VALUES (:id, :customer, :event_type, :now, :metadata, :now)"),
            {"id": "historic-event", "customer": "historic-customer", "event_type": "registered", "now": now, "metadata": "{}"},
        )

    command.upgrade(config, "head")
    inspector = inspect(engine)
    assert "organizations" in inspector.get_table_names()
    assert "singleton_key" in {column["name"] for column in inspector.get_columns("organizations")}
    with engine.connect() as connection:
        assert connection.execute(text("SELECT customer_key FROM customer_events WHERE event_id = 'historic-event'")).scalar_one() == "historic-customer"
    assert {index["name"] for index in inspector.get_indexes("auth_sessions")} >= {"ix_auth_sessions_token_hash", "ix_auth_sessions_idle_expires_at"}
    engine.dispose()
    get_settings.cache_clear()


def test_alert_source_migration_backfills_only_exact_trigger_events(monkeypatch, tmp_path) -> None:
    database_path = tmp_path / "source-attribution.sqlite3"
    database_url = f"sqlite:///{database_path.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    get_settings.cache_clear()
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "migrations"))

    command.upgrade(config, "20260821_0002")
    now = datetime.now(timezone.utc).isoformat()
    engine = create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(
            text("INSERT INTO project_groups (code, display_name, is_active, created_at, updated_at) VALUES ('zod', 'ZOD', 1, :now, :now)"),
            {"now": now},
        )
        group_id = connection.execute(text("SELECT id FROM project_groups WHERE code = 'zod'")).scalar_one()
        connection.execute(
            text("INSERT INTO customer_events (event_id, customer_key, event_type, occurred_at, project_group_id, channel, event_metadata, imported_at) VALUES ('evt-exact', 'cus-exact', 'payment_failed', :now, :group_id, '视频号', '{}', :now)"),
            {"now": now, "group_id": group_id},
        )
        connection.execute(
            text("INSERT INTO customer_events (event_id, customer_key, event_type, occurred_at, project_group_id, channel, event_metadata, imported_at) VALUES ('evt-wrong', 'cus-event-owner', 'payment_failed', :now, :group_id, '视频号', '{}', :now)"),
            {"now": now, "group_id": group_id},
        )
        for alert_id, dedupe_key, customer_key in (
            ('alert-exact', 'payment_failed:evt-exact', 'cus-exact'),
            ('alert-wrong-customer', 'payment_failed:evt-wrong', 'cus-other'),
            ('alert-manual', 'manual:evt-exact', 'cus-exact'),
        ):
            connection.execute(
                text("INSERT INTO customer_alerts (id, dedupe_key, customer_key, alert_type, reason, priority, status, score, currency, version, created_at, updated_at) VALUES (:id, :dedupe, :customer, 'payment_failed', 'test', 'P1', 'open', 1, 'CNY', 1, :now, :now)"),
                {"id": alert_id, "dedupe": dedupe_key, "customer": customer_key, "now": now},
            )

    command.upgrade(config, "head")
    with engine.connect() as connection:
        rows = connection.execute(text("SELECT id, source_project_group_id, channel FROM customer_alerts ORDER BY id")).mappings().all()
        assert rows == [
            {"id": "alert-exact", "source_project_group_id": group_id, "channel": "视频号"},
            {"id": "alert-manual", "source_project_group_id": None, "channel": None},
            {"id": "alert-wrong-customer", "source_project_group_id": None, "channel": None},
        ]
    command.downgrade(config, "20260821_0002")
    assert "source_project_group_id" not in {column["name"] for column in inspect(engine).get_columns("customer_alerts")}
    engine.dispose()
    get_settings.cache_clear()
