from __future__ import annotations

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class DeploySafetyStaticTests(unittest.TestCase):
    def test_deploy_trap_backup_and_switch_order(self) -> None:
        source = (ROOT / "scripts" / "deploy-release.sh").read_text(encoding="utf-8")
        trap = source.index("trap rollback_on_error ERR")
        create_release = source.index('install -d -m 0750 "$release_dir"')
        backup = source.index('bash "$release_dir/deploy/scripts/backup-postgres.sh"')
        switch = source.index('switch_current_link "$release_dir"')
        start = source.index("new_stack_started=1")
        self.assertLess(trap, create_release)
        self.assertLess(backup, switch)
        self.assertLess(switch, start)

    def test_first_and_update_failure_paths_are_distinct(self) -> None:
        source = (ROOT / "scripts" / "deploy-release.sh").read_text(encoding="utf-8")
        update_branch = source.index('if [[ -n "$old_release" && -d "$old_release" ]]')
        first_branch = source.index("# A failed first release must remove only the route it introduced")
        self.assertLess(update_branch, first_branch)
        self.assertIn('bash "$old_release/deploy/scripts/caddy-route.sh" install', source)
        self.assertIn('bash "$release_dir/deploy/scripts/caddy-route.sh" remove', source)

    def test_explicit_rollback_restores_original_stack(self) -> None:
        source = (ROOT / "scripts" / "rollback-release.sh").read_text(encoding="utf-8")
        recovery = source[source.index("restore_original_on_error()") : source.index("main()")]
        self.assertIn('switch_current_link "$current"', recovery)
        self.assertIn('bring_up_release "$current" "$current_tag"', recovery)
        self.assertIn('bash "$current/deploy/scripts/caddy-route.sh" install', recovery)

    def test_normal_tls_checks_never_disable_verification(self) -> None:
        for relative in ("scripts/deploy-release.sh", "scripts/verify-deployment.sh"):
            source = (ROOT / relative).read_text(encoding="utf-8")
            self.assertNotIn("--insecure", source)

    def test_private_access_never_places_password_on_command_line(self) -> None:
        scripts = [
            ROOT / "scripts" / "prepare-host.sh",
            ROOT / "scripts" / "rotate-basic-auth.sh",
            ROOT / "scripts" / "configure-private-access.sh",
        ]
        combined = "\n".join(path.read_text(encoding="utf-8") for path in scripts)
        configure = scripts[-1].read_text(encoding="utf-8")
        self.assertNotIn("--plaintext", combined)
        self.assertIn('read -r -s -p "Dashboard password', configure)
        self.assertIn('docker exec -i "$caddy_container" caddy hash-password', configure)
        self.assertIn('install -m 0600 "$stage_dir/$secret_name"', configure)
        self.assertNotIn("BASIC_AUTH_PASSWORD=%s", combined)

    def test_public_tree_excludes_private_server_identity(self) -> None:
        repository_root = ROOT.parent
        # Keep the private value itself out of the public tree while retaining
        # a regression check for accidental reintroduction.
        forbidden = ".".join(("54", "46", "95", "112"))
        for path in repository_root.rglob("*"):
            if not path.is_file() or ".git" in path.parts or ".venv" in path.parts:
                continue
            if path.suffix in {".pyc", ".dump"}:
                continue
            try:
                content = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            self.assertNotIn(forbidden, content, str(path))

    def test_worker_health_uses_successful_cycle_heartbeat(self) -> None:
        compose = (ROOT.parent / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertIn("/srv/fod/check_worker_heartbeat.py", compose)
        self.assertNotIn("kill -0 1", compose)

    def test_loopback_port_has_a_non_internal_edge_network(self) -> None:
        compose = (ROOT.parent / "docker-compose.yml").read_text(encoding="utf-8")
        app = compose[compose.index("  fod-app:") : compose.index("  fod-worker:")]
        networks = compose[compose.index("networks:\n", compose.index("  fod-worker:")) :]
        self.assertIn('"127.0.0.1:4321:8000"', app)
        self.assertIn("      - fod-internal", app)
        self.assertIn("      - fod-edge", app)
        self.assertIn("  fod-internal:\n    name: fod-internal\n    internal: true", networks)
        self.assertIn("  fod-edge:\n    name: fod-edge", networks)

    def test_backup_and_recovery_tools_are_wired(self) -> None:
        backup = (ROOT / "scripts" / "backup-postgres.sh").read_text(encoding="utf-8")
        verify = (ROOT / "scripts" / "verify-deployment.sh").read_text(encoding="utf-8")
        restart = (ROOT / "scripts" / "test-restart-recovery.sh").read_text(encoding="utf-8")
        drill = (ROOT / "scripts" / "restore-postgres-drill.sh").read_text(encoding="utf-8")
        self.assertIn("pg_restore --list", backup)
        self.assertIn("/api/v1/dashboard/overview", verify)
        self.assertIn("/api/v1/alerts", verify)
        self.assertIn("restart fod-worker", restart)
        self.assertIn("--network none", drill)
        self.assertNotIn("--publish", drill)


if __name__ == "__main__":
    unittest.main()
