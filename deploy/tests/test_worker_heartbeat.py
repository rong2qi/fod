from __future__ import annotations

import importlib.util
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_worker_heartbeat.py"
SPEC = importlib.util.spec_from_file_location("check_worker_heartbeat", SCRIPT)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class WorkerHeartbeatTests(unittest.TestCase):
    def test_fresh_stale_future_and_missing_files(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            heartbeat = Path(temporary_directory) / "heartbeat.json"
            heartbeat.write_text('{"completed_at":"ok"}', encoding="utf-8")
            now = time.time()

            os.utime(heartbeat, (now - 10, now - 10))
            self.assertTrue(MODULE.heartbeat_is_fresh(heartbeat, 30, now=now))

            os.utime(heartbeat, (now - 31, now - 31))
            self.assertFalse(MODULE.heartbeat_is_fresh(heartbeat, 30, now=now))

            os.utime(heartbeat, (now + 1, now + 1))
            self.assertFalse(MODULE.heartbeat_is_fresh(heartbeat, 30, now=now))
            self.assertFalse(MODULE.heartbeat_is_fresh(heartbeat.with_name("missing"), 30, now=now))

    def test_main_uses_interval_plus_grace(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            heartbeat = Path(temporary_directory) / "heartbeat.json"
            heartbeat.write_text("{}", encoding="utf-8")
            now = time.time()
            os.utime(heartbeat, (now - 19, now - 19))
            environment = {
                "WORKER_HEARTBEAT_FILE": str(heartbeat),
                "WORKER_INTERVAL_SECONDS": "10",
                "WORKER_HEARTBEAT_GRACE_SECONDS": "10",
            }
            with patch.dict(os.environ, environment, clear=False):
                self.assertEqual(MODULE.main(), 0)
                os.utime(heartbeat, (now - 21, now - 21))
                self.assertEqual(MODULE.main(), 1)


if __name__ == "__main__":
    unittest.main()
