from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def find_bash() -> str | None:
    candidates = []
    if os.name == "nt":
        candidates.extend(
            [
                Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git" / "bin" / "bash.exe",
                Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git" / "usr" / "bin" / "bash.exe",
            ]
        )
    discovered = shutil.which("bash")
    if discovered:
        candidates.append(Path(discovered))
    return next((str(path) for path in candidates if path.is_file()), None)


def bash_path(path: Path) -> str:
    resolved = path.resolve()
    # Git Bash accepts drive-qualified forward-slash paths. Keeping the drive
    # form also lets the Windows sandbox resolve the writable workspace.
    return resolved.as_posix()


@unittest.skipUnless(find_bash(), "bash is required for rollback behavior tests")
class ReleaseRollbackBehaviorTests(unittest.TestCase):
    bash = find_bash()

    def run_harness(self, source_script: Path, body: str, root: Path) -> tuple[subprocess.CompletedProcess[str], str]:
        for release in ("old", "new"):
            release_root = root / "releases" / release
            (release_root / "deploy" / "scripts").mkdir(parents=True, exist_ok=True)
            (release_root / "docker-compose.yml").touch()
            (release_root / "deploy" / "scripts" / "caddy-route.sh").touch()
        (root / "secrets").mkdir(parents=True, exist_ok=True)
        harness = f"""
export PATH=/usr/bin:/bin:$PATH
export FOD_ROOT={shlex.quote(bash_path(root))}
source {shlex.quote(bash_path(source_script))}
compose_for() {{ printf 'compose %s\n' "$*"; return 0; }}
wait_for_app() {{ printf 'wait %s\n' "$*"; return 0; }}
switch_current_link() {{ printf 'switch %s\n' "$1"; return 0; }}
restore_previous_pointer() {{ printf 'restore-previous\n'; return 0; }}
bash() {{ printf 'bash %s\n' "$*"; return 0; }}
systemctl() {{ printf 'systemctl %s\n' "$*"; return 0; }}
rm() {{ printf 'rm %s\n' "$*"; return 0; }}
{body}
"""
        result = subprocess.run(
            [self.bash, "-c", harness],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        return result, result.stdout

    def test_failed_first_release_removes_only_new_route_and_stack(self) -> None:
        with tempfile.TemporaryDirectory(dir=SCRIPTS.parents[1]) as directory:
            root = Path(directory)
            body = """
old_release=''
release_dir="$RELEASES_DIR/new"
RELEASE_ID=new
current_switched=1
new_stack_started=1
caddy_installed=1
backup_timer_touched=1
realpath() { printf '%s\n' "$release_dir"; }
rollback_on_error 23
"""
            result, calls = self.run_harness(SCRIPTS / "deploy-release.sh", body, root)
            self.assertEqual(result.returncode, 23, result.stderr)
            self.assertIn("caddy-route.sh remove", calls)
            self.assertIn("compose", calls)
            self.assertIn("down", calls)
            self.assertNotIn("caddy-route.sh install", calls)

    def test_failed_update_restores_old_stack_and_route(self) -> None:
        with tempfile.TemporaryDirectory(dir=SCRIPTS.parents[1]) as directory:
            root = Path(directory)
            body = """
old_release="$RELEASES_DIR/old"
release_dir="$RELEASES_DIR/new"
RELEASE_ID=new
current_switched=1
new_stack_started=1
caddy_installed=1
rollback_on_error 24
"""
            result, calls = self.run_harness(SCRIPTS / "deploy-release.sh", body, root)
            self.assertEqual(result.returncode, 24, result.stderr)
            self.assertIn("switch", calls)
            self.assertIn("/old", calls)
            self.assertIn("up --detach --no-build", calls)
            self.assertIn("caddy-route.sh install", calls)
            self.assertNotIn("caddy-route.sh remove", calls)

    def test_failed_explicit_rollback_restores_original_containers(self) -> None:
        with tempfile.TemporaryDirectory(dir=SCRIPTS.parents[1]) as directory:
            root = Path(directory)
            body = """
current="$RELEASES_DIR/old"
current_tag=old
target="$RELEASES_DIR/new"
target_tag=new
rollback_started=1
target_stack_started=1
target_route_installed=1
restore_original_on_error 25
"""
            result, calls = self.run_harness(SCRIPTS / "rollback-release.sh", body, root)
            self.assertEqual(result.returncode, 25, result.stderr)
            self.assertIn("switch", calls)
            self.assertIn("/old", calls)
            self.assertIn("up --detach --no-build", calls)
            self.assertIn("caddy-route.sh install", calls)


if __name__ == "__main__":
    unittest.main()
