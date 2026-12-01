"""idhash: the matching rule both companies agree on before the project starts.

1. Normalize the email (trim spaces, lower case).
2. HMAC-SHA256 of the normalized email with a secret key shared by the two companies only.

The clean room receives the hex digest, never the email and never the key.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from pathlib import Path

KEY_BYTES = 32


def normalize(email: str) -> str:
    """Trim and lower-case. Real projects agree on more rules (e.g. dots in Gmail addresses)."""
    return email.strip().lower()


def pseudonymize(emails, key: bytes, normalized: bool = True) -> list[str]:
    """HMAC-SHA256 hex digest of every email (64 hex characters)."""
    if len(key) < 16:
        raise ValueError("key too short: use at least 16 random bytes")
    prep = normalize if normalized else (lambda e: e)
    return [hmac.new(key, prep(e).encode("utf-8"), hashlib.sha256).hexdigest() for e in emails]


def load_or_create_key(path: str | Path) -> bytes:
    """Shared secret for one project. Created once and given to both parties out of band."""
    path = Path(path)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(secrets.token_bytes(KEY_BYTES))
    return path.read_bytes()
