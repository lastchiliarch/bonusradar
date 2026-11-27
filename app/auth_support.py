from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import os
import secrets

DEFAULT_APP_BASE_URL = "https://mail.bonusradars.com"


def generate_auth_token() -> str:
    return secrets.token_urlsafe(32)


def hash_auth_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def future_utc_datetime(*, days: int = 0, minutes: int = 0) -> datetime:
    return (datetime.now(timezone.utc) + timedelta(days=days, minutes=minutes)).replace(microsecond=0)


def build_absolute_url(path: str) -> str:
    base_url = os.getenv("APP_BASE_URL", DEFAULT_APP_BASE_URL).strip().rstrip("/")
    if not base_url:
        return path
    return f"{base_url}/{path.lstrip('/')}"
