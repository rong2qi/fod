#!/usr/bin/env python3
"""Validate a Fernet-shaped key from stdin without ever echoing it."""
from __future__ import annotations

import base64
import binascii
import sys


def main() -> int:
    key = sys.stdin.buffer.read().strip()
    try:
        decoded = base64.urlsafe_b64decode(key)
    except (ValueError, binascii.Error):
        return 1
    return 0 if len(decoded) == 32 and len(key) == 44 else 1


if __name__ == "__main__":
    raise SystemExit(main())
