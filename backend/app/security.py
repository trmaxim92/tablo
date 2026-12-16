from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from datetime import datetime, timezone

_API_KEY_PREFIX = "avio_"
ADMIN_TOKEN_TTL_SECONDS = 12 * 60 * 60


def generate_api_key() -> str:
    """Генерирует новый случайный ключ приватного API."""
    return _API_KEY_PREFIX + secrets.token_urlsafe(24)


def api_key_prefix(raw_key: str) -> str:
    """Короткий префикс ключа для отображения в списке."""
    return raw_key[:12]


def hash_api_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def verify_password(candidate: str, expected: str) -> bool:
    return hmac.compare_digest(candidate.encode("utf-8"), expected.encode("utf-8"))


def _admin_signature(admin_password: str, expires_at: int) -> str:
    message = f"avio-admin:{expires_at}".encode()
    return hmac.new(admin_password.encode("utf-8"), message, hashlib.sha256).hexdigest()


def create_admin_token(
    admin_password: str,
    ttl_seconds: int = ADMIN_TOKEN_TTL_SECONDS,
) -> tuple[str, datetime]:
    expires_at = int(time.time()) + ttl_seconds
    signature = _admin_signature(admin_password, expires_at)
    token = f"{expires_at}.{signature}"
    expires_dt = datetime.fromtimestamp(expires_at, tz=timezone.utc)
    return token, expires_dt


def verify_admin_token(token: str, admin_password: str) -> bool:
    if not admin_password:
        return False
    expires_raw, _, signature = token.partition(".")
    if not expires_raw or not signature:
        return False
    try:
        expires_at = int(expires_raw)
    except ValueError:
        return False
    if expires_at <= int(time.time()):
        return False
    expected = _admin_signature(admin_password, expires_at)
    return hmac.compare_digest(signature.encode("utf-8"), expected.encode("utf-8"))
