from __future__ import annotations

import os
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker


os.environ["DATABASE_URL"] = "sqlite://"
os.environ["AUTO_CREATE_SCHEMA"] = "false"
os.environ["SEED_ON_START"] = "false"
os.environ["APP_TIMEZONE"] = "Asia/Shanghai"

from app.config import Settings  # noqa: E402
from app.auth import Principal, get_principal, verify_write_request  # noqa: E402
from app.database import Base, get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models import ProjectGroup  # noqa: E402


@pytest.fixture
def db_engine(tmp_path) -> Iterator[Engine]:
    database_path = tmp_path / "test.sqlite3"
    engine = create_engine(
        f"sqlite:///{database_path.as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 30},
        pool_pre_ping=True,
    )

    @event.listens_for(engine, "connect")
    def configure_sqlite(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=30000")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.close()

    Base.metadata.create_all(engine)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def session_factory(db_engine: Engine):
    return sessionmaker(bind=db_engine, autoflush=False, expire_on_commit=False)


@pytest.fixture
def db(session_factory) -> Iterator[Session]:
    with session_factory() as session:
        yield session


@pytest.fixture
def groups(db: Session) -> dict[str, ProjectGroup]:
    result: dict[str, ProjectGroup] = {}
    for code in ("fod", "zod", "sod", "cod", "kod"):
        group = ProjectGroup(code=code, display_name=code.upper(), is_active=True)
        db.add(group)
        result[code] = group
    db.commit()
    return result


@pytest.fixture
def settings() -> Settings:
    return Settings(_env_file=None)


@pytest.fixture
def client(session_factory) -> Iterator[TestClient]:
    def override_get_db():
        with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    # Test transport wiring is explicit dependency injection, never a runtime
    # configuration switch or a production authentication bypass.
    principal = Principal("test-user", "test-org", "tester@example.invalid", "Test Operator", frozenset({"ops_admin"}), "test-session")
    app.dependency_overrides[get_principal] = lambda: principal
    app.dependency_overrides[verify_write_request] = lambda: principal
    test_client = TestClient(app)
    try:
        yield test_client
    finally:
        test_client.close()
        app.dependency_overrides.clear()
