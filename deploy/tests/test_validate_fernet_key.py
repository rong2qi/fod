from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from cryptography.fernet import Fernet


ROOT = Path(__file__).resolve().parents[1]
VALIDATOR = ROOT / "scripts" / "validate-fernet-key.py"
PREPARE = ROOT / "scripts" / "prepare-host.sh"


def invoke(value: bytes) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run([sys.executable, str(VALIDATOR)], input=value, capture_output=True, check=False)


def test_fernet_validator_accepts_only_silent_32_byte_urlsafe_key() -> None:
    secret = Fernet.generate_key()
    valid = invoke(secret)
    assert valid.returncode == 0 and valid.stdout == b"" and valid.stderr == b""
    for invalid in (b"", b"not-a-key", b"a" * 44):
        result = invoke(invalid)
        assert result.returncode != 0 and result.stdout == b"" and secret not in result.stderr


def test_prepare_host_passes_secret_only_via_stdin_and_fails_closed_for_legacy_env() -> None:
    source = PREPARE.read_text(encoding="utf-8")
    assert 'printf \'%s\' "$auth_encryption_key" | python3 "$SCRIPT_DIR/validate-fernet-key.py"' in source
    assert 'python3 "$SCRIPT_DIR/validate-fernet-key.py" "$auth_encryption_key"' not in source
    assert 'chmod 0600 "$SECRETS_DIR/fod.env"' in source
    assert 'for required_name in PUBLIC_ORIGIN OIDC_ISSUER_URL OIDC_CLIENT_ID OIDC_CLIENT_SECRET AUTH_ENCRYPTION_KEY' in source
