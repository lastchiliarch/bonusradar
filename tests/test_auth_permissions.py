from __future__ import annotations

import os
import unittest

from fastapi.testclient import TestClient

from app.account_support import FakeEmailSender, InMemoryVerificationCodeStore
from app.admin_service import AdminService
from app.auth_service import AuthService
from app.auth_support import FakeMagicLinkEmailSender
from app.http_app import create_app
from app.models import AccountStatus, CreateAccountCommand, UpdateAccountCommand
from app.service import AccountService, ActivityService, UserCardService
from app.sqlite_repository import create_sqlite_repository
from tests.catalog_fixtures import seed_test_card_catalog


class AuthPermissionAcceptanceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.previous_auth_allow = os.environ.get("AUTH_ALLOW_EXPLICIT_USER_ID")
        os.environ["AUTH_ALLOW_EXPLICIT_USER_ID"] = "true"

        self.repository = create_sqlite_repository()
        seed_test_card_catalog(self.repository)
        self.activity_service = ActivityService(self.repository)
        self.account_service = AccountService(
            self.repository,
            InMemoryVerificationCodeStore(),
            FakeEmailSender(),
        )
        self.user_card_service = UserCardService(self.repository, account_service=self.account_service)
        self.magic_link_sender = FakeMagicLinkEmailSender()
        self.auth_service = AuthService(self.repository, self.repository, self.magic_link_sender)
        self.admin_service = AdminService(self.repository, self.repository, self.repository)
        self.client = TestClient(
            create_app(
                self.activity_service,
                self.user_card_service,
                self.account_service,
                auth_service=self.auth_service,
                admin_service=self.admin_service,
            )
        )

    def tearDown(self) -> None:
        self.client.close()
        self.repository.connection.close()
        if self.previous_auth_allow is None:
            os.environ.pop("AUTH_ALLOW_EXPLICIT_USER_ID", None)
        else:
            os.environ["AUTH_ALLOW_EXPLICIT_USER_ID"] = self.previous_auth_allow

    def test_session_user_can_access_own_resources(self) -> None:
        self._login_user("owner@example.com")

        profile = self.client.get("/api/account/profile")
        self.assertEqual(200, profile.status_code)
        self.assertEqual("owner@example.com", profile.json()["email"])

        created = self.client.post(
            "/api/user/cards",
            json={
                "issuer_bank_code": "cmb_cn",
                "card_product_code": "cmb_classic",
            },
        )
        self.assertEqual(201, created.status_code)

        listing = self.client.get("/api/user/cards")
        self.assertEqual(200, listing.status_code)
        self.assertEqual(1, listing.json()["total"])

        submitted = self.client.post(
            "/api/user/activities",
            json={
                "title": "我的投稿活动",
                "event_type_code": "cashback",
                "issuer_bank_code": "cmb_cn",
                "card_network_code": "visa",
                "start_at": "2026-04-01T00:00:00+08:00",
                "end_at": "2026-04-30T23:59:59+08:00",
            },
        )
        self.assertEqual(201, submitted.status_code)
        self.assertEqual("owner@example.com", self.client.get("/api/account/profile").json()["email"])

        my_submissions = self.client.get("/api/user/activities")
        self.assertEqual(200, my_submissions.status_code)
        self.assertEqual(1, my_submissions.json()["total"])

    def test_direct_publish_user_can_publish_without_admin_access(self) -> None:
        account = self._login_user("publisher@example.com")
        self.repository.update_account(
            account["user_uid"],
            UpdateAccountCommand(activity_submission_permission="direct_publish"),
        )

        created = self.client.post(
            "/api/user/activities",
            json={
                "title": "熟人直发活动",
                "event_type_code": "cashback",
                "issuer_bank_code": "cmb_cn",
                "card_network_code": "visa",
                "start_at": "2026-04-01T00:00:00+08:00",
                "end_at": "2026-04-30T23:59:59+08:00",
            },
        )
        self.assertEqual(201, created.status_code)
        self.assertEqual(130, created.json()["lifecycle_status"])

        admin_action = self.client.post(
            "/api/admin/activities",
            json={
                "title": "不应允许",
                "event_type_code": "cashback",
                "issuer_bank_code": "hsbc_cn",
                "card_network_code": "visa",
                "start_at": "2026-04-01T00:00:00+08:00",
                "end_at": "2026-04-30T23:59:59+08:00",
                "created_by": "admin_001",
            },
        )
        self.assertEqual(401, admin_action.status_code)

    def test_session_user_mismatch_is_forbidden(self) -> None:
        account = self._login_user("owner@example.com")
        outsider = self.repository.create_account(
            CreateAccountCommand(
                user_uid="user_outsider",
                email="outsider@example.com",
                email_verified=1,
                status=int(AccountStatus.ACTIVE),
                push_email_enabled=1,
                push_min_value_amount=None,
                pending_email=None,
                pending_email_verified=0,
            )
        )
        self.assertNotEqual(account["user_uid"], outsider.user_uid)

        profile = self.client.get(f"/api/account/profile?user_id={outsider.user_uid}")
        self.assertEqual(403, profile.status_code)
        self.assertEqual("AUTH_USER_MISMATCH", profile.json()["error_code"])

        cards = self.client.get(f"/api/user/cards?user_id={outsider.user_uid}")
        self.assertEqual(403, cards.status_code)
        self.assertEqual("AUTH_USER_MISMATCH", cards.json()["error_code"])

        submitted = self.client.post(
            "/api/user/activities",
            json={
                "user_id": outsider.user_uid,
                "title": "越权投稿",
                "event_type_code": "cashback",
                "issuer_bank_code": "cmb_cn",
                "card_network_code": "visa",
                "start_at": "2026-04-01T00:00:00+08:00",
                "end_at": "2026-04-30T23:59:59+08:00",
            },
        )
        self.assertEqual(403, submitted.status_code)
        self.assertEqual("AUTH_USER_MISMATCH", submitted.json()["error_code"])

    def test_explicit_user_id_requires_session_when_disabled(self) -> None:
        self.client.close()
        os.environ["AUTH_ALLOW_EXPLICIT_USER_ID"] = "false"
        locked_client = TestClient(
            create_app(
                self.activity_service,
                self.user_card_service,
                self.account_service,
                auth_service=self.auth_service,
                admin_service=self.admin_service,
            )
        )
        try:
            account = self.repository.create_account(
                CreateAccountCommand(
                    user_uid="user_prod_only",
                    email="prodonly@example.com",
                    email_verified=1,
                    status=int(AccountStatus.ACTIVE),
                    push_email_enabled=1,
                    push_min_value_amount=None,
                    pending_email=None,
                    pending_email_verified=0,
                )
            )

            profile = locked_client.get(f"/api/account/profile?user_id={account.user_uid}")
            self.assertEqual(401, profile.status_code)
            self.assertEqual("AUTH_REQUIRED", profile.json()["error_code"])

            listing = locked_client.get(f"/api/user/cards?user_id={account.user_uid}")
            self.assertEqual(401, listing.status_code)
            self.assertEqual("AUTH_REQUIRED", listing.json()["error_code"])

            submission = locked_client.post(
                "/api/user/activities",
                json={
                    "user_id": account.user_uid,
                    "title": "需要登录",
                    "event_type_code": "cashback",
                    "issuer_bank_code": "cmb_cn",
                    "card_network_code": "visa",
                    "start_at": "2026-04-01T00:00:00+08:00",
                    "end_at": "2026-04-30T23:59:59+08:00",
                },
            )
            self.assertEqual(401, submission.status_code)
            self.assertEqual("AUTH_REQUIRED", submission.json()["error_code"])
        finally:
            locked_client.close()
            os.environ["AUTH_ALLOW_EXPLICIT_USER_ID"] = "true"
            self.client = TestClient(
                create_app(
                    self.activity_service,
                    self.user_card_service,
                    self.account_service,
                    auth_service=self.auth_service,
                    admin_service=self.admin_service,
                )
            )

    def test_user_session_cannot_access_admin_routes(self) -> None:
        self._login_user("owner@example.com")

        admin_me = self.client.get("/api/admin/auth/me")
        self.assertEqual(401, admin_me.status_code)
        self.assertEqual("ADMIN_AUTH_REQUIRED", admin_me.json()["error_code"])

        admin_action = self.client.post(
            "/api/admin/activities",
            json={
                "title": "不应允许",
                "event_type_code": "cashback",
                "issuer_bank_code": "hsbc_cn",
                "card_network_code": "visa",
                "start_at": "2026-04-01T00:00:00+08:00",
                "end_at": "2026-04-30T23:59:59+08:00",
                "created_by": "admin_001",
            },
        )
        self.assertEqual(401, admin_action.status_code)
        self.assertEqual("ADMIN_AUTH_REQUIRED", admin_action.json()["error_code"])

    def _login_user(self, email: str) -> dict:
        requested = self.client.post("/api/auth/email-link/request", json={"email": email, "redirect_to": "/account"})
        self.assertEqual(200, requested.status_code)
        token = self.magic_link_sender.last_token()
        consumed = self.client.get(f"/auth/email-link/consume?token={token}", follow_redirects=False)
        self.assertEqual(302, consumed.status_code)
        profile = self.client.get("/api/account/profile")
        self.assertEqual(200, profile.status_code)
        return profile.json()
