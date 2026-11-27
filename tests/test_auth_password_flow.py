from __future__ import annotations

import unittest

from app.models import AccountStatus
from tests.support import DEFAULT_PASSWORD, HarnessTestCase


class PasswordAuthFlowTest(HarnessTestCase):
    def test_register_creates_active_account_and_session(self) -> None:
        body = self.h.register("alice", DEFAULT_PASSWORD)
        self.assertEqual("alice", body["username"])
        self.assertEqual(int(AccountStatus.ACTIVE), body["status"])
        self.assertNotIn("password_hash", body)
        self.assertEqual(0, body["email_verified"])
        self.assertIsNone(body["email"])
        self.assertEqual(0, body["push_email_enabled"])

        me = self.h.client.get("/api/account/profile")
        self.assertEqual(200, me.status_code, me.text)
        self.assertEqual("alice", me.json()["username"])

    def test_register_accepts_optional_email(self) -> None:
        body = self.h.register("bob", DEFAULT_PASSWORD, email="Bob@Example.com")
        self.assertEqual("bob@example.com", body["email"])
        self.assertEqual(0, body["email_verified"])

    def test_duplicate_username_is_rejected(self) -> None:
        self.h.register("alice")
        response = self.h.client.post(
            "/api/auth/register", json={"username": "alice", "password": DEFAULT_PASSWORD}
        )
        self.assertEqual(409, response.status_code)
        self.assertEqual("USERNAME_TAKEN", response.json()["error_code"])

    def test_duplicate_email_is_rejected(self) -> None:
        self.h.register("alice", DEFAULT_PASSWORD, email="same@example.com")
        response = self.h.client.post(
            "/api/auth/register",
            json={"username": "bob", "password": DEFAULT_PASSWORD, "email": "same@example.com"},
        )
        self.assertEqual(409, response.status_code)
        self.assertEqual("EMAIL_TAKEN", response.json()["error_code"])

    def test_invalid_username_and_weak_password(self) -> None:
        bad_name = self.h.client.post(
            "/api/auth/register", json={"username": "a!", "password": DEFAULT_PASSWORD}
        )
        self.assertEqual(401, bad_name.status_code)
        self.assertEqual("USERNAME_INVALID", bad_name.json()["error_code"])

        weak = self.h.client.post("/api/auth/register", json={"username": "carol", "password": "short"})
        self.assertEqual(401, weak.status_code)
        self.assertEqual("PASSWORD_TOO_SHORT", weak.json()["error_code"])

    def test_login_rejects_wrong_password(self) -> None:
        self.h.register("alice")
        self.h.client.post("/api/auth/logout")
        response = self.h.client.post(
            "/api/auth/login", json={"username": "alice", "password": "wrong-password"}
        )
        self.assertEqual(401, response.status_code)
        self.assertEqual("LOGIN_INVALID", response.json()["error_code"])

    def test_login_rejects_unknown_user(self) -> None:
        response = self.h.client.post(
            "/api/auth/login", json={"username": "nobody", "password": DEFAULT_PASSWORD}
        )
        self.assertEqual(401, response.status_code)

    def test_logout_ends_session(self) -> None:
        self.h.register("alice")
        self.assertEqual(200, self.h.client.get("/api/account/profile").status_code)
        self.h.client.post("/api/auth/logout")
        self.assertEqual(401, self.h.client.get("/api/account/profile").status_code)

    def test_login_is_case_insensitive_on_username(self) -> None:
        self.h.register("Alice")
        self.h.client.post("/api/auth/logout")
        response = self.h.client.post(
            "/api/auth/login", json={"username": "alice", "password": DEFAULT_PASSWORD}
        )
        self.assertEqual(200, response.status_code, response.text)

    def test_suspended_account_cannot_login(self) -> None:
        self.h.create_account("banned", status=int(AccountStatus.SUSPENDED))
        response = self.h.client.post(
            "/api/auth/login", json={"username": "banned", "password": DEFAULT_PASSWORD}
        )
        self.assertEqual(401, response.status_code)
        self.assertEqual("ACCOUNT_UNAVAILABLE", response.json()["error_code"])

    def test_change_password(self) -> None:
        self.h.login_as("alice")
        response = self.h.client.post(
            "/api/account/password",
            json={"current_password": DEFAULT_PASSWORD, "new_password": "NewPassw0rd!"},
        )
        self.assertEqual(200, response.status_code, response.text)

        self.h.client.post("/api/auth/logout")
        old = self.h.client.post(
            "/api/auth/login", json={"username": "alice", "password": DEFAULT_PASSWORD}
        )
        self.assertEqual(401, old.status_code)
        new = self.h.client.post(
            "/api/auth/login", json={"username": "alice", "password": "NewPassw0rd!"}
        )
        self.assertEqual(200, new.status_code, new.text)

    def test_change_password_rejects_wrong_current(self) -> None:
        self.h.login_as("alice")
        response = self.h.client.post(
            "/api/account/password",
            json={"current_password": "nope-nope", "new_password": "NewPassw0rd!"},
        )
        self.assertEqual(401, response.status_code)
        self.assertEqual("PASSWORD_INCORRECT", response.json()["error_code"])


if __name__ == "__main__":
    unittest.main()
