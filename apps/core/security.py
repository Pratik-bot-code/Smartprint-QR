from __future__ import annotations

import hashlib
import hmac
import secrets
from typing import Optional


def generate_secure_token(nbytes: int = 32) -> str:
    """Return a URL-safe cryptographically strong random token."""
    return secrets.token_urlsafe(nbytes)


def hash_token(raw_token: str) -> str:
    """Return a deterministic SHA-256 hex digest for storing tokens at rest."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def verify_hashed_token(raw_token: str, stored_hash: str) -> bool:
    """Compare a raw token against a stored SHA-256 hex digest in constant time."""
    if not raw_token or not stored_hash:
        return False
    return hmac.compare_digest(hash_token(raw_token), stored_hash)


def get_client_ip(request) -> Optional[str]:
    """Extract client IP safely (respects X-Forwarded-For behind trusted proxy)."""
    if request is None:
        return None
    xff = request.META.get("HTTP_X_FORWARDED_FOR")
    if xff:
        return xff.split(",")[0].strip()[:45]
    remote = request.META.get("REMOTE_ADDR")
    return remote[:45] if remote else None
