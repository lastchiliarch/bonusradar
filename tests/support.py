from __future__ import annotations

import base64
import unittest

from fastapi.testclient import TestClient

from app.account_support import FakeEmailSender, InMemoryVerificationCodeStore
from app.auth_service import AuthService
from app.card_catalog_seed import seed_card_catalog
from app.http_app import create_app
from app.memory_repository import MemoryRepository
from app.models import (
    AccountStatus,
    CreateAccountCommand,
    CreateActivityCommand,
    CreateUserCardCommand,
    LifecycleStatus,
    VerificationStatus,
    parse_datetime,
    utc_now,
)
from app.security import hash_password
from app.service import (
    AccountService,
    ActivityService,
    CardCatalogService,
    ResendWebhookService,
    UserCardService,
)

WEBHOOK_SECRET = "whsec_" + base64.b64encode(b"test-webhook-secret").decode("utf-8")
DEFAULT_PASSWORD = "Passw0rd!"
_NO_EMAIL = object()


class Harness:
    """Wires every service on top of the in-memory repository.

    There are only two storage backends: MySQL and this mock. Tests always use the
    mock so they run without any database.
    """

    def __init__(self) -> None:
        self.repository = MemoryRepository()
        seed_card_catalog(self.repository)
        self.email_sender = FakeEmailSender()
        self.code_store = InMemoryVerificationCodeStore()
        self.account_service = AccountService(self.repository, self.code_store, self.email_sender)
        self.auth_service = AuthService(self.repository, self.repository)
        self.activity_service = ActivityService(self.repository, catalog_repository=self.repository)
        self.catalog_service = CardCatalogService(self.repository)
        self.user_card_service = UserCardService(
            self.repository,
            catalog_repository=self.repository,
            activity_repository=self.repository,
            account_service=self.account_service,
        )
        self.webhook_service = ResendWebhookService(self.repository, WEBHOOK_SECRET)
        self.app = create_app(
            self.activity_service,
            user_card_service=self.user_card_service,
            account_service=self.account_service,
            resend_webhook_service=self.webhook_service,
            auth_service=self.auth_service,
                card_catalog_service=self.catalog_service,
        )
        self.client = TestClient(self.app)

    def close(self) -> None:
        self.client.close()

    # -- fixtures -------------------------------------------------------

    def create_account(
        self,
        username: str = "alice",
        *,
        password: str = DEFAULT_PASSWORD,
        email: object = _NO_EMAIL,
        email_verified: int = 1,
        status: int = int(AccountStatus.ACTIVE),
    ):
        if email is _NO_EMAIL:
            email = f"{username}@example.com"
        if email is None:
            email_verified = 0
        return self.repository.create_account(
            CreateAccountCommand(
                user_uid=self.user_uid(username),
                username=username,
                password_hash=hash_password(password),
                email=email,
                email_verified=email_verified,
                status=status,
                push_email_enabled=1 if (email_verified and status == int(AccountStatus.ACTIVE)) else 0,
                push_min_value_amount=None,
                pending_email=None,
                pending_email_verified=0,
            )
        )

    def bind_card(self, user_id: str, product_code: str = "hsbc_hk_pulse", **kwargs):
        return self.repository.create_user_card(
            CreateUserCardCommand(
                user_id=user_id,
                product_code=product_code,
                nickname=kwargs.get("nickname"),
            )
        )

    def create_activity_payload(self, **overrides) -> dict:
        payload = {
            "title": "汇丰 Pulse 消费返现",
            "summary": "刷卡满 1000 返 100",
            "activity_type": "bank",
            "event_type_code": "cashback",
            "issuer_bank_code": "hsbc_hk",
            "value_score": 4,
            "urgency_level_code": "soon",
            "card_codes": ["hsbc_hk_pulse"],
            "start_at": "2026-01-01T00:00:00Z",
            "end_at": "2026-12-31T00:00:00Z",
            "created_by": "admin",
            "submission_source": "admin",
        }
        payload.update(overrides)
        return payload

    def create_activity(self, **overrides):
        """直接落库建一条待审活动（只给测试/数据构造用，产品侧已无投稿审核）。"""

        payload = self.create_activity_payload(**overrides)
        command = CreateActivityCommand(
            title=payload["title"],
            summary=payload.get("summary"),
            content=payload.get("content"),
            source_url=payload.get("source_url"),
            deep_link=payload.get("deep_link"),
            landing_page_url=payload.get("landing_page_url"),
            image_url=payload.get("image_url"),
            image_asset_id=payload.get("image_asset_id"),
            activity_type=payload.get("activity_type") or "bank",
            event_type_code=payload.get("event_type_code") or "cashback",
            issuer_bank_code=payload.get("issuer_bank_code") or "unknown",
            issuer_bank_name=payload.get("issuer_bank_name"),
            country_code=payload.get("country_code"),
            region_code=payload.get("region_code"),
            card_network_code=payload.get("card_network_code"),
            card_type_restriction=payload.get("card_type_restriction"),
            card_level_requirement=payload.get("card_level_requirement"),
            source_type=payload.get("source_type"),
            reward_detail=payload.get("reward_detail"),
            estimated_value_amount=payload.get("estimated_value_amount"),
            participation_condition=payload.get("participation_condition"),
            participation_steps=payload.get("participation_steps"),
            risk_tip=payload.get("risk_tip"),
            value_score=payload.get("value_score"),
            urgency_level_code=payload.get("urgency_level_code") or "normal",
            tags=payload.get("tags"),
            card_codes=payload.get("card_codes") or [],
            submission_source=payload.get("submission_source") or "admin",
            start_at=parse_datetime(payload.get("start_at")) or utc_now(),
            end_at=parse_datetime(payload.get("end_at")) or utc_now(),
            created_by=payload.get("created_by") or "admin",
        )
        return self.repository.create_activity(command)

    def create_online_activity(self, **overrides):
        activity = self.create_activity(**overrides)
        return self.repository.update_status(
            activity_id=activity.id,
            lifecycle_status=int(LifecycleStatus.ONLINE),
            verification_status=int(VerificationStatus.VALID),
            review_note=None,
            reviewed_by="admin",
            published_at=utc_now(),
            offline_at=None,
            deleted_at=None,
            updated_at=utc_now(),
        )

    def last_code(self, scene: str = "bind_email") -> str:
        for message in reversed(self.email_sender.messages):
            if message["scene"] == scene:
                return message["code"]
        raise AssertionError(f"no verification code sent for scene {scene}")

    def register(self, username: str = "newuser", password: str = DEFAULT_PASSWORD, email: str | None = None):
        response = self.client.post(
            "/api/auth/register",
            json={"username": username, "password": password, **({"email": email} if email else {})},
        )
        assert response.status_code == 201, response.text
        return response.json()

    def login(self, username: str = "alice", password: str = DEFAULT_PASSWORD):
        response = self.client.post(
            "/api/auth/login", json={"username": username, "password": password}
        )
        assert response.status_code == 200, response.text
        return response.json()["user_uid"]

    def login_as(
        self,
        username: str = "alice",
        *,
        password: str = DEFAULT_PASSWORD,
        email: object = _NO_EMAIL,
        email_verified: int = 1,
        status: int = int(AccountStatus.ACTIVE),
    ):
        """Create the account if needed, then log in through the real endpoint."""

        account = self.repository.get_account_by_username(username)
        if account is None:
            account = self.create_account(
                username,
                password=password,
                email=email,
                email_verified=email_verified,
                status=status,
            )
        return self.login(account.username, password)

    @staticmethod
    def user_uid(username: str) -> str:
        safe = "".join(character if character.isalnum() else "_" for character in username.lower())
        return f"user_{safe}"[:58]


class HarnessTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.h = Harness()

    def tearDown(self) -> None:
        self.h.close()
