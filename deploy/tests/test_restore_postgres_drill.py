from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "restore-postgres-drill.sh"


def find_bash() -> str | None:
    discovered = shutil.which("bash")
    return discovered if discovered and Path(discovered).is_file() else None


def bash_path(path: Path) -> str:
    return path.resolve().as_posix()


def valid_record() -> str:
    return "\t".join(
        [
            "20260824_0003",
            *(["1"] * 10),
            "5",
            "12",
            "3",
            "1",
            "8",
            "1",
            "1",
            "1",
            "1",
        ]
    )


@unittest.skipUnless(find_bash(), "bash is required for restore drill tests")
class RestorePostgresDrillTests(unittest.TestCase):
    bash = find_bash()

    def run_validation(self, record: str, expected_revision: str = "20260824_0003") -> subprocess.CompletedProcess[str]:
        harness = f"""
source {shlex.quote(bash_path(SCRIPT))}
validate_restore_validation_record {shlex.quote(expected_revision)} {shlex.quote(record)}
"""
        return subprocess.run(
            [self.bash, "-c", harness],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )

    def test_valid_structured_record_is_accepted(self) -> None:
        result = self.run_validation(valid_record())
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_missing_table_revision_invalid_count_and_sentinels_fail(self) -> None:
        cases = {
            "missing table": self._replace_field(valid_record(), 3, "0"),
            "revision": valid_record().replace("20260824_0003", "20260821_0002", 1),
            "invalid count": self._replace_field(valid_record(), 12, "not-a-count"),
            "negative count": self._replace_field(valid_record(), 11, "-1"),
            "missing sentinel": self._replace_field(valid_record(), 17, "0"),
            "duplicate sentinel": self._replace_field(valid_record(), 17, "2"),
            "broken sentinel relation": self._replace_field(valid_record(), 19, "0"),
            "duplicate sentinel relation": self._replace_field(valid_record(), 19, "2"),
        }
        for name, record in cases.items():
            with self.subTest(name=name):
                result = self.run_validation(record)
                self.assertNotEqual(result.returncode, 0)

    def test_fake_psql_receives_single_structured_query_and_required_options(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            calls = Path(directory) / "docker-calls.txt"
            harness = f"""
source {shlex.quote(bash_path(SCRIPT))}
docker() {{
  printf '%s\\n' "$*" > {shlex.quote(bash_path(calls))}
  printf '%s\\n' {shlex.quote(valid_record())}
}}
record=$(collect_restore_validation_record fake-container)
validate_restore_validation_record 20260824_0003 "$record"
"""
            result = subprocess.run(
                [self.bash, "-c", harness],
                check=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            call = calls.read_text(encoding="utf-8")
            self.assertIn("exec fake-container psql", call)
            self.assertIn("ON_ERROR_STOP=1", call)
            self.assertIn("restore_sentinel_event_id=focus-0-scan", call)
            self.assertIn("information_schema.tables", call)
            self.assertIn("INNER JOIN customer_alerts", call)

    def test_command_harness_collect_propagates_fake_psql_failure(self) -> None:
        harness = f"""
source {shlex.quote(bash_path(SCRIPT))}
docker() {{ return 73; }}
collect_restore_validation_record fake-container
"""
        result = subprocess.run(
            [self.bash, "-c", harness],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(result.returncode, 73)

    def test_command_harness_verify_propagates_fake_psql_failure(self) -> None:
        harness = f"""
source {shlex.quote(bash_path(SCRIPT))}
docker() {{ return 73; }}
verify_restored_application fake-container 20260824_0003
"""
        result = subprocess.run(
            [self.bash, "-c", harness],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(result.returncode, 73)

    @staticmethod
    def _replace_field(record: str, index: int, value: str) -> str:
        fields = record.split("\t")
        fields[index] = value
        return "\t".join(fields)


if __name__ == "__main__":
    unittest.main()
