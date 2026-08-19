from __future__ import annotations

import json
import logging
import signal
import time
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy.orm import Session

from .config import Settings, get_settings
from .database import Base, SessionLocal, engine
from .seed import seed_demo_data
from .services.worker_jobs import run_worker_cycle


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key in ("alerts_created", "snapshots_written"):
            if hasattr(record, key):
                payload[key] = getattr(record, key)
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(level: str) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=level.upper(), handlers=[handler], force=True)


def write_worker_heartbeat(path: Path, result: dict[str, int]) -> None:
    """Atomically publish the most recent successful worker cycle."""

    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = path.with_name(f".{path.name}.tmp")
    payload = {
        "completed_at": datetime.now(timezone.utc).isoformat(),
        **result,
    }
    temporary_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    temporary_path.replace(path)


def run_cycle_with_heartbeat(db: Session, settings: Settings) -> dict[str, int]:
    result = run_worker_cycle(db, settings)
    write_worker_heartbeat(settings.worker_heartbeat_file, result)
    return result


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    if settings.auto_create_schema:
        Base.metadata.create_all(bind=engine)
    if settings.seed_on_start:
        with SessionLocal() as db:
            seed_demo_data(db, settings.timezone)

    stopping = False

    def stop(_signum: int, _frame: object) -> None:
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    while not stopping:
        try:
            with SessionLocal() as db:
                result = run_cycle_with_heartbeat(db, settings)
                logging.getLogger(__name__).info("worker_cycle", extra=result)
        except Exception:
            logging.getLogger(__name__).exception("worker_cycle_failed")
        if settings.worker_run_once:
            break
        deadline = time.monotonic() + settings.worker_interval_seconds
        while not stopping and time.monotonic() < deadline:
            time.sleep(min(1.0, max(0.0, deadline - time.monotonic())))


if __name__ == "__main__":
    main()
