from __future__ import annotations

import re
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect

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
    }
    assert expected_tables <= set(inspect(engine).get_table_names())
    command.check(config)

    command.downgrade(config, "base")
    assert not (expected_tables & set(inspect(engine).get_table_names()))
    engine.dispose()
    get_settings.cache_clear()
