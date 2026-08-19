#!/usr/bin/env python3
"""Return success only when the worker's last successful cycle is recent."""

from __future__ import annotations

import os
import time
from pathlib import Path


DEFAULT_HEARTBEAT = "/tmp/fod-worker-heartbeat"
DEFAULT_INTERVAL_SECONDS = 300
DEFAULT_GRACE_SECONDS = 120


def heartbeat_is_fresh(path: Path, maximum_age: int, *, now: float | None = None) -> bool:
    if maximum_age < 1 or not path.is_file():
        return False
    current_time = time.time() if now is None else now
    age = current_time - path.stat().st_mtime
    return 0 <= age <= maximum_age


def main() -> int:
    heartbeat = Path(os.environ.get("WORKER_HEARTBEAT_FILE", DEFAULT_HEARTBEAT))
    interval = int(os.environ.get("WORKER_INTERVAL_SECONDS", str(DEFAULT_INTERVAL_SECONDS)))
    grace = int(os.environ.get("WORKER_HEARTBEAT_GRACE_SECONDS", str(DEFAULT_GRACE_SECONDS)))
    return 0 if heartbeat_is_fresh(heartbeat, interval + grace) else 1


if __name__ == "__main__":
    raise SystemExit(main())
