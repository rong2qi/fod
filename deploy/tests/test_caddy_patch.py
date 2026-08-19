from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "caddy_patch.py"
HASH = "$2a$14$" + ("A" * 53)
ORIGINAL = """{
  default_sni 203.0.113.10
}

203.0.113.10 {
  header {
    X-Content-Type-Options \"nosniff\"
  }

  reverse_proxy http://127.0.0.1:8081 {
    header_up -Authorization
  }
}
"""


class CaddyPatchTests(unittest.TestCase):
    def run_patch(self, *arguments: str, expect_success: bool = True) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(
            [sys.executable, str(SCRIPT), *arguments],
            check=False,
            capture_output=True,
            text=True,
        )
        if expect_success and result.returncode != 0:
            self.fail(f"patch command failed:\nstdout={result.stdout}\nstderr={result.stderr}")
        return result

    def test_install_update_remove_preserves_fallback_and_inode(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            caddyfile = root / "Caddyfile"
            hash_file = root / "basic-auth.hash"
            caddyfile.write_text(ORIGINAL, encoding="utf-8")
            hash_file.write_text(HASH + "\n", encoding="utf-8")
            original_inode = caddyfile.stat().st_ino

            common = (
                "--caddyfile",
                str(caddyfile),
                "--mode",
                "install",
                "--hash-file",
                str(hash_file),
            )
            self.run_patch(*common)
            installed = caddyfile.read_text(encoding="utf-8")
            self.assertEqual(caddyfile.stat().st_ino, original_inode)
            self.assertEqual(installed.count("# BEGIN FOD MANAGED ROUTES"), 1)
            self.assertEqual(installed.count("reverse_proxy http://127.0.0.1:8081"), 1)
            self.assertIn("handle_path /fod/*", installed)
            self.assertIn(HASH, installed)

            self.run_patch(*common)
            self.assertEqual(
                caddyfile.read_text(encoding="utf-8").count("# BEGIN FOD MANAGED ROUTES"),
                1,
            )

            self.run_patch("--caddyfile", str(caddyfile), "--mode", "remove")
            self.assertEqual(caddyfile.stat().st_ino, original_inode)
            self.assertEqual(caddyfile.read_text(encoding="utf-8"), ORIGINAL)

    def test_refuses_to_install_without_the_known_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            caddyfile = root / "Caddyfile"
            hash_file = root / "basic-auth.hash"
            unsafe = "example.com { respond \"hello\" }\n"
            caddyfile.write_text(unsafe, encoding="utf-8")
            hash_file.write_text(HASH, encoding="utf-8")

            result = self.run_patch(
                "--caddyfile",
                str(caddyfile),
                "--mode",
                "install",
                "--hash-file",
                str(hash_file),
                expect_success=False,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(caddyfile.read_text(encoding="utf-8"), unsafe)

    def test_accepts_an_explicit_existing_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            caddyfile = root / "Caddyfile"
            hash_file = root / "basic-auth.hash"
            custom = ORIGINAL.replace("http://127.0.0.1:8081", "http://127.0.0.1:9090")
            caddyfile.write_text(custom, encoding="utf-8")
            hash_file.write_text(HASH, encoding="utf-8")

            self.run_patch(
                "--caddyfile",
                str(caddyfile),
                "--mode",
                "install",
                "--hash-file",
                str(hash_file),
                "--fallback",
                "http://127.0.0.1:9090",
            )
            installed = caddyfile.read_text(encoding="utf-8")
            self.assertIn("reverse_proxy http://127.0.0.1:9090", installed)
            self.assertIn("handle_path /fod/*", installed)

    def test_restore_is_in_place_and_exact(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            caddyfile = root / "Caddyfile"
            backup = root / "Caddyfile.backup"
            caddyfile.write_text("broken\n", encoding="utf-8")
            backup.write_text(ORIGINAL, encoding="utf-8")
            original_inode = caddyfile.stat().st_ino

            self.run_patch(
                "--caddyfile",
                str(caddyfile),
                "--mode",
                "restore",
                "--restore-file",
                str(backup),
            )
            self.assertEqual(caddyfile.stat().st_ino, original_inode)
            self.assertEqual(caddyfile.read_text(encoding="utf-8"), ORIGINAL)


if __name__ == "__main__":
    unittest.main()
