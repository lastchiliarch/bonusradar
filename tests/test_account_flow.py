from __future__ import annotations

import unittest

from app.models import AccountStatus, UpdateAccountCommand
from tests.support import DEFAULT_PASSWORD, HarnessTestCase


class AccountFlowTest(HarnessTestCase):
    def test_profile_returns_session_account(self) -> None:
        self.h.login_as("alice")
        response = self.h.client.get("/api/account/profile")
        self.assertEqual(200, response.status_code, response.text)
        body = response.json()
        self.assertEqual("alice", body["username"])
        self.assertNotIn("password_hash", body)

    def test_profile_ignores_user_id(self) -> None:
        self.h.login_as("alice")
        other = self.h.create_account("bob")
        response = self.h.client.get("/api/account/profile", params={"user_id": other.user_uid})
        self.assertEqual(200, response.status_code, response.text)
        self.assertEqual("alice", response.json()["username"])

    def test_push_requires_verified_email(self) -> None:
        self.h.create_account("noemail", email=None)
        self.h.login_as("noemail")
        response = self.h.client.patch(
            "/api/account/push-preferences", json={"push_email_enabled": True}
        )
        self.assertEqual(409, response.status_code)
        self.assertIn("bind and verify an email", response.json()["error"])

    def test_push_preferences_update(self) -> None:
        self.h.login_as("alice")
        disabled = self.h.client.patch(
            "/api/account/push-preferences", json={"push_email_enabled": False}
        )
        self.assertEqual(200, disabled.status_code, disabled.text)
        self.assertEqual(0, disabled.json()["push_email_enabled"])

        enabled = self.h.client.patch(
            "/api/account/push-preferences",
            json={"push_email_enabled": True, "push_min_value_amount": 50},
        )
        self.assertEqual(200, enabled.status_code, enabled.text)
        self.assertEqual(1, enabled.json()["push_email_enabled"])
        self.assertEqual(50.0, enabled.json()["push_min_value_amount"])

    def test_bind_email_flow(self) -> None:
        self.h.create_account("binder", email=None)
        self.h.login_as("binder")
        requested = self.h.client.post(
            "/api/account/email/request-bind", json={"email": "Binder@Example.com"}
        )
        self.assertEqual(200, requested.status_code, requested.text)
        self.assertEqual("binder@example.com", requested.json()["pending_email"])

        confirmed = self.h.client.post(
            "/api/account/email/confirm-bind",
            json={"email": "binder@example.com", "code": self.h.last_code("bind_email")},
        )
        self.assertEqual(200, confirmed.status_code, confirmed.text)
        self.assertEqual("binder@example.com", confirmed.json()["email"])
        self.assertEqual(1, confirmed.json()["email_verified"])
        self.assertEqual(1, confirmed.json()["push_email_enabled"])
        self.assertIsNone(confirmed.json()["pending_email"])

    def test_bind_email_rejects_wrong_code(self) -> None:
        self.h.create_account("binder", email=None)
        self.h.login_as("binder")
        self.h.client.post("/api/account/email/request-bind", json={"email": "binder@example.com"})
        response = self.h.client.post(
            "/api/account/email/confirm-bind",
            json={"email": "binder@example.com", "code": "000000"},
        )
        self.assertEqual(400, response.status_code)
        self.assertEqual("EMAIL_CODE_INVALID", response.json()["error_code"])

    def test_bind_email_rejects_email_owned_by_someone_else(self) -> None:
        self.h.create_account("owner", email="taken@example.com")
        self.h.create_account("other", email=None)
        self.h.login_as("other")
        response = self.h.client.post(
            "/api/account/email/request-bind", json={"email": "taken@example.com"}
        )
        self.assertEqual(409, response.status_code)
        self.assertEqual("EMAIL_ALREADY_REGISTERED", response.json()["error_code"])

    def test_removed_endpoints_are_gone(self) -> None:
        self.h.login_as("alice")
        self.assertEqual(404, self.h.client.post("/api/account/reactivate", json={}).status_code)
        self.assertEqual(404, self.h.client.request("DELETE", "/api/account").status_code)
        self.assertEqual(404, self.h.client.post("/api/account/close").status_code)
        self.assertEqual(404, self.h.client.get("/api/auth/me").status_code)


if __name__ == "__main__":
    unittest.main()
