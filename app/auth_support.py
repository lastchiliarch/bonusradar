from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import os
import secrets
from urllib.parse import parse_qs, urlparse

from .email_delivery import (
    FakeMagicLinkEmailSender as BaseFakeMagicLinkEmailSender,
    MagicLinkEmailSendResult,
    MagicLinkEmailSender,
    ResendMagicLinkEmailSender,
    TencentCloudSesMagicLinkEmailSender,
    create_magic_link_sender_from_env as create_magic_link_sender_from_delivery_env,
)

DEFAULT_APP_BASE_URL = "https://mail.bonusradars.com"


class FakeMagicLinkEmailSender(BaseFakeMagicLinkEmailSender):
    def last_token(self) -> str:
        if not self.messages:
            raise ValueError("no magic link was sent")
        magic_link = self.messages[-1]["magic_link"] or ""
        query = parse_qs(urlparse(magic_link).query)
        tokens = query.get("token")
        if not tokens:
            raise ValueError("magic link token is missing")
        return tokens[0]


def create_magic_link_sender_from_env() -> MagicLinkEmailSender:
    sender = create_magic_link_sender_from_delivery_env()
    if isinstance(sender, BaseFakeMagicLinkEmailSender) and not isinstance(sender, FakeMagicLinkEmailSender):
        replacement = FakeMagicLinkEmailSender()
        replacement.messages = sender.messages
        return replacement
    return sender


def generate_auth_token() -> str:
    return secrets.token_urlsafe(32)


def hash_auth_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def future_utc_iso_days(days: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).isoformat(timespec="milliseconds")


def future_utc_iso_minutes(minutes: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat(timespec="milliseconds")


def build_magic_link(path: str) -> str:
    base_url = os.getenv("APP_BASE_URL", DEFAULT_APP_BASE_URL).strip().rstrip("/")
    if not base_url:
        return path
    return f"{base_url}/{path.lstrip('/')}"


def default_magic_link_path(token: str) -> str:
    return build_magic_link(f"/auth/email-link/consume?token={token}")
