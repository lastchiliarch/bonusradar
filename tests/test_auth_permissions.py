from __future__ import annotations

import unittest

from tests.support import HarnessTestCase


class AuthPermissionTest(HarnessTestCase):
    def test_user_endpoints_require_session(self) -> None:
        self.h.create_account("alice")
        for path in (
            "/api/account/profile",
            "/api/user/cards",
            "/api/account/activity-matches",
        ):
            response = self.h.client.get(path)
            self.assertEqual(401, response.status_code, path)
            self.assertEqual("AUTH_REQUIRED", response.json()["error_code"])

    def test_anonymous_cannot_pick_identity(self) -> None:
        account = self.h.create_account("victim")
        response = self.h.client.get("/api/user/cards", params={"user_id": account.user_uid})
        self.assertEqual(401, response.status_code)
        self.assertEqual("AUTH_REQUIRED", response.json()["error_code"])

        created = self.h.client.post(
            "/api/user/cards",
            json={"user_id": account.user_uid, "product_code": "hsbc_hk_pulse"},
        )
        self.assertEqual(401, created.status_code)
        self.assertEqual([], self.h.repository.list_all_user_cards(account.user_uid))

    def test_session_owns_the_identity(self) -> None:
        alice = self.h.login_as("alice")
        bob = self.h.create_account("bob")

        own = self.h.client.get("/api/user/cards")
        self.assertEqual(200, own.status_code, own.text)

        mismatch = self.h.client.get("/api/user/cards", params={"user_id": bob.user_uid})
        self.assertEqual(403, mismatch.status_code)
        self.assertEqual("AUTH_USER_MISMATCH", mismatch.json()["error_code"])

        created = self.h.client.post(
            "/api/user/cards",
            json={"user_id": bob.user_uid, "product_code": "hsbc_hk_pulse"},
        )
        self.assertEqual(403, created.status_code)

        body_user_ignored = self.h.client.post(
            "/api/user/cards", json={"product_code": "hsbc_hk_pulse"}
        )
        self.assertEqual(201, body_user_ignored.status_code, body_user_ignored.text)
        self.assertEqual(1, len(self.h.repository.list_all_user_cards(alice)))
        self.assertEqual([], self.h.repository.list_all_user_cards(bob.user_uid))

    def test_admin_surface_is_removed(self) -> None:
        for method, path in (
            ("GET", "/api/admin/activities"),
            ("POST", "/api/admin/activities"),
            ("POST", "/api/admin/auth/login"),
        ):
            response = self.h.client.request(method, path, json={})
            self.assertEqual(404, response.status_code, f"{method} {path}")

        for path in ("/admin", "/admin/login", "/admin/activities/new"):
            response = self.h.client.get(path, follow_redirects=False)
            self.assertEqual(404, response.status_code, path)


if __name__ == "__main__":
    unittest.main()
