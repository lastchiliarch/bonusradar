from __future__ import annotations

import unittest

from fastapi.testclient import TestClient

from app.account_support import FakeEmailSender, InMemoryVerificationCodeStore
from app.auth_service import AuthService
from app.auth_support import FakeMagicLinkEmailSender
from app.http_app import create_app
from app.models import AccountStatus, CreateAccountCommand
from app.service import AccountService, ActivityService, UserCardService
from app.sqlite_repository import create_sqlite_repository
from tests.catalog_fixtures import seed_test_card_catalog


class AuthMagicLinkAcceptanceTest(unittest.TestCase):
    def setUp(self) -> None:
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
        self.client = TestClient(
            create_app(
                self.activity_service,
                self.user_card_service,
                self.account_service,
                auth_service=self.auth_service,
            )
        )

    def tearDown(self) -> None:
        self.client.close()
        self.repository.connection.close()

    def test_request_magic_link_creates_challenge_and_sends_email(self) -> None:
        response = self.client.post(
            "/api/auth/email-link/request",
            json={"email": "User@Example.com", "redirect_to": "/activities/123"},
        )
        self.assertEqual(200, response.status_code)
        self.assertEqual("magic link sent", response.json()["message"])
        self.assertIn("https://mail.bonusradars.com/auth/email-link/consume?token=", response.json()["debug_magic_link"])

        self.assertEqual(1, len(self.magic_link_sender.messages))
        sent = self.magic_link_sender.messages[-1]
        self.assertEqual("user@example.com", sent["email"])
        self.assertEqual("https://mail.bonusradars.com/activities/123", sent["redirect_to"])
        self.assertIn("https://mail.bonusradars.com/auth/email-link/consume?token=", sent["magic_link"])

        row = self.repository.connection.execute(
            """
            SELECT email, intent, redirect_to, email_send_log_id, consumed_at
            FROM auth_challenges
            ORDER BY id DESC
            LIMIT 1
            """
        ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual("user@example.com", row["email"])
        self.assertEqual("auth", row["intent"])
        self.assertEqual("/activities/123", row["redirect_to"])
        self.assertIsNotNone(row["email_send_log_id"])
        self.assertIsNone(row["consumed_at"])

    def test_consume_magic_link_auto_registers_sets_cookie_and_uses_session(self) -> None:
        self.client.post(
            "/api/auth/email-link/request",
            json={"email": "newuser@example.com", "redirect_to": "/account"},
        )
        token = self.magic_link_sender.last_token()

        consumed = self.client.get(f"/auth/email-link/consume?token={token}", follow_redirects=False)
        self.assertEqual(302, consumed.status_code)
        self.assertEqual("/account", consumed.headers["location"])
        self.assertIn("bonusraders_session=", consumed.headers.get("set-cookie", ""))

        profile = self.client.get("/api/account/profile")
        self.assertEqual(200, profile.status_code)
        profile_body = profile.json()
        self.assertEqual("newuser@example.com", profile_body["email"])
        self.assertEqual("active", profile_body["status_label"])

        created_card = self.client.post(
            "/api/user/cards",
            json={
                "issuer_bank_code": "cmb_cn",
                "card_product_code": "cmb_classic",
            },
        )
        self.assertEqual(201, created_card.status_code)
        self.assertEqual(profile_body["user_uid"], created_card.json()["user_id"])

        listing = self.client.get("/api/user/cards")
        self.assertEqual(200, listing.status_code)
        self.assertEqual(1, listing.json()["total"])

    def test_auth_me_returns_current_session_account(self) -> None:
        self.client.post(
            "/api/auth/email-link/request",
            json={"email": "session-user@example.com", "redirect_to": "/account"},
        )
        token = self.magic_link_sender.last_token()
        consumed = self.client.get(f"/auth/email-link/consume?token={token}", follow_redirects=False)
        self.assertEqual(302, consumed.status_code)

        me = self.client.get("/api/auth/me")
        self.assertEqual(200, me.status_code)
        self.assertEqual("session-user@example.com", me.json()["email"])
        self.assertEqual("active", me.json()["status_label"])

    def test_auth_me_requires_valid_session(self) -> None:
        response = self.client.get("/api/auth/me")
        self.assertEqual(401, response.status_code)
        self.assertEqual("AUTH_REQUIRED", response.json()["error_code"])

    def test_user_logout_revokes_current_session(self) -> None:
        self.client.post(
            "/api/auth/email-link/request",
            json={"email": "logout-user@example.com", "redirect_to": "/account"},
        )
        token = self.magic_link_sender.last_token()
        consumed = self.client.get(f"/auth/email-link/consume?token={token}", follow_redirects=False)
        self.assertEqual(302, consumed.status_code)

        before = self.client.get("/api/auth/me")
        self.assertEqual(200, before.status_code)

        logout = self.client.post("/api/auth/logout")
        self.assertEqual(200, logout.status_code)
        self.assertEqual({"ok": True, "message": "logged out"}, logout.json())
        self.assertIn("bonusraders_session=", logout.headers.get("set-cookie", ""))

        after = self.client.get("/api/auth/me")
        self.assertEqual(401, after.status_code)
        self.assertEqual("AUTH_REQUIRED", after.json()["error_code"])

        protected = self.client.get("/api/account/profile")
        self.assertEqual(400, protected.status_code)

    def test_magic_link_cannot_be_consumed_twice(self) -> None:
        self.client.post("/api/auth/email-link/request", json={"email": "repeat@example.com"})
        token = self.magic_link_sender.last_token()

        first = self.client.get(f"/auth/email-link/consume?token={token}", follow_redirects=False)
        self.assertEqual(302, first.status_code)

        second = self.client.get(f"/auth/email-link/consume?token={token}", follow_redirects=False)
        self.assertEqual(400, second.status_code)
        self.assertEqual("AUTH_CHALLENGE_CONSUMED", second.json()["error_code"])

    def test_expired_magic_link_is_rejected(self) -> None:
        self.client.post("/api/auth/email-link/request", json={"email": "expired@example.com"})
        token = self.magic_link_sender.last_token()
        self.repository.connection.execute(
            "UPDATE auth_challenges SET expires_at = '2000-01-01T00:00:00+00:00' WHERE email = ?",
            ("expired@example.com",),
        )
        self.repository.connection.commit()

        response = self.client.get(f"/auth/email-link/consume?token={token}", follow_redirects=False)
        self.assertEqual(400, response.status_code)
        self.assertEqual("AUTH_CHALLENGE_EXPIRED", response.json()["error_code"])

    def test_session_and_explicit_user_id_mismatch_is_forbidden(self) -> None:
        self.client.post("/api/auth/email-link/request", json={"email": "owner@example.com"})
        owner_token = self.magic_link_sender.last_token()
        self.client.get(f"/auth/email-link/consume?token={owner_token}", follow_redirects=False)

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
        response = self.client.get(f"/api/account/profile?user_id={outsider.user_uid}")
        self.assertEqual(403, response.status_code)
        self.assertEqual("AUTH_USER_MISMATCH", response.json()["error_code"])
