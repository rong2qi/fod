#!/usr/bin/env python3
"""Install or remove the FOD-managed route without rewriting other Caddy rules."""

from __future__ import annotations

import argparse
import re
import stat
from pathlib import Path


BEGIN = "# BEGIN FOD MANAGED ROUTES"
END = "# END FOD MANAGED ROUTES"
DEFAULT_FALLBACK = "http://127.0.0.1:8081"


def managed_pattern() -> re.Pattern[str]:
    return re.compile(
        rf"^[ \t]*{re.escape(BEGIN)}.*?^[ \t]*{re.escape(END)}[ \t]*\r?\n(?:[ \t]*\r?\n)?",
        re.MULTILINE | re.DOTALL,
    )


def remove_managed(source: str) -> tuple[str, bool]:
    updated, count = managed_pattern().subn("", source)
    if count > 1:
        raise ValueError("more than one FOD managed route block was found")
    return updated, count == 1


def build_block(password_hash: str, username: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", username):
        raise ValueError("basic-auth username contains unsupported characters")
    if not password_hash.startswith("$2") or len(password_hash) < 50:
        raise ValueError("basic-auth hash does not look like a bcrypt hash")
    return f"""    {BEGIN}
    @fod_without_trailing_slash path /fod
    redir @fod_without_trailing_slash /fod/ 308

    handle_path /fod/* {{
        basic_auth {{
            {username} {password_hash}
        }}

        reverse_proxy http://127.0.0.1:4321 {{
            header_up -Authorization
            header_up X-Forwarded-Prefix /fod
        }}
    }}
    {END}

"""


def in_place_write(path: Path, content: str, original_mode: int) -> None:
    """Keep the inode because Docker bind-mounts this exact host file."""
    import os

    with path.open("r+", encoding="utf-8", newline="") as handle:
        handle.seek(0)
        handle.write(content)
        handle.truncate()
        handle.flush()
        os.fsync(handle.fileno())
    os.chmod(path, stat.S_IMODE(original_mode))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--caddyfile", required=True, type=Path)
    parser.add_argument("--mode", required=True, choices=("install", "remove", "restore"))
    parser.add_argument("--hash-file", type=Path)
    parser.add_argument("--restore-file", type=Path)
    parser.add_argument("--username", default="fod-admin")
    parser.add_argument("--fallback", default=DEFAULT_FALLBACK)
    args = parser.parse_args()

    path = args.caddyfile.resolve(strict=True)
    original_stat = path.stat()
    source = path.read_text(encoding="utf-8")

    if args.mode == "restore":
        if args.restore_file is None:
            raise ValueError("--restore-file is required for restore mode")
        restored = args.restore_file.read_text(encoding="utf-8")
        in_place_write(path, restored, original_stat.st_mode)
        print(f"Restored Caddyfile content from {args.restore_file}")
        return 0

    clean_source, had_block = remove_managed(source)

    if args.mode == "remove":
        if not had_block:
            print("FOD managed route is already absent")
            return 0
        in_place_write(path, clean_source, original_stat.st_mode)
        print("Removed FOD managed route")
        return 0

    if not args.fallback or "\n" in args.fallback or "\r" in args.fallback:
        raise ValueError("fallback must be a non-empty single-line URL")
    fallback_directive = f"reverse_proxy {args.fallback}"
    if clean_source.count(fallback_directive) != 1:
        raise ValueError(
            f"expected exactly one preserved fallback containing {fallback_directive!r}; refusing to edit"
        )
    if args.hash_file is None:
        raise ValueError("--hash-file is required for install mode")
    password_hash = args.hash_file.read_text(encoding="utf-8").strip()
    block = build_block(password_hash, args.username)
    fallback_index = clean_source.index(fallback_directive)
    line_start = clean_source.rfind("\n", 0, fallback_index) + 1
    updated = clean_source[:line_start] + block + clean_source[line_start:]
    in_place_write(path, updated, original_stat.st_mode)
    print("Installed FOD managed route" if not had_block else "Updated FOD managed route")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
