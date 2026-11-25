from __future__ import annotations

import subprocess
import tempfile
import unittest
from html.parser import HTMLParser

from fastapi.testclient import TestClient

from app.account_support import FakeEmailSender, InMemoryVerificationCodeStore
from app.admin_service import AdminService
from app.auth_service import AuthService
from app.auth_support import FakeMagicLinkEmailSender
from app.http_app import create_app
from app.service import AccountService, ActivityService, UserCardService
from app.sqlite_repository import create_sqlite_repository
from tests.catalog_fixtures import seed_test_card_catalog


class LinkCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "a":
            return
        attributes = dict(attrs)
        href = attributes.get("href")
        if href:
            self.links.append(href)


class AdminAuthAcceptanceTest(unittest.TestCase):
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
        self.admin_magic_link_sender = FakeMagicLinkEmailSender()
        self.admin_service = AdminService(self.repository, self.repository, self.repository, self.admin_magic_link_sender)
        self.auth_service = AuthService(self.repository, self.repository, FakeMagicLinkEmailSender())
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

    def test_admin_api_and_pages_require_admin_session(self) -> None:
        api_response = self.client.post(
            "/api/admin/activities",
            json={
                "title": "需要管理员权限",
                "event_type_code": "cashback",
                "issuer_bank_code": "hsbc_cn",
                "card_network_code": "visa",
                "start_at": "2026-04-01T00:00:00+08:00",
                "end_at": "2026-04-30T23:59:59+08:00",
                "created_by": "admin_001",
            },
        )
        self.assertEqual(401, api_response.status_code)
        self.assertEqual("ADMIN_AUTH_REQUIRED", api_response.json()["error_code"])

        page_response = self.client.get("/admin/activities/new", follow_redirects=False)
        self.assertEqual(302, page_response.status_code)
        self.assertEqual("/admin/login", page_response.headers["location"])

        for path in (
            "/admin",
            "/admin/activities/new",
            "/admin/activities/manage",
            "/admin/accounts/manage",
            "/admin/card-catalog/manage",
            "/admin/user-cards/new",
            "/admin/user-cards/manage",
            "/admin/user-cards/detail",
        ):
            protected = self.client.get(path, follow_redirects=False)
            self.assertEqual(302, protected.status_code)
            self.assertEqual("/admin/login", protected.headers["location"])

    def test_create_admin_login_and_access_admin_routes(self) -> None:
        self.admin_service.create_admin("admin@example.com", "AdminPass123!")

        denied = self.client.post(
            "/api/admin/auth/login",
            json={"email": "admin@example.com", "password": "wrong-password"},
        )
        self.assertEqual(401, denied.status_code)
        self.assertEqual("ADMIN_LOGIN_INVALID", denied.json()["error_code"])

        login = self.client.post(
            "/api/admin/auth/login",
            json={"email": "admin@example.com", "password": "AdminPass123!"},
        )
        self.assertEqual(200, login.status_code)
        self.assertEqual("admin@example.com", login.json()["email"])
        self.assertIn("bonusraders_admin_session=", login.headers.get("set-cookie", ""))

        me = self.client.get("/api/admin/auth/me")
        self.assertEqual(200, me.status_code)
        self.assertEqual("admin@example.com", me.json()["email"])

        page = self.client.get("/admin/activities/new")
        self.assertEqual(200, page.status_code)
        self.assertIn("新增活动", page.text)

        activity = self.client.post(
            "/api/admin/activities",
            json={
                "title": "管理员已登录",
                "event_type_code": "cashback",
                "issuer_bank_code": "hsbc_cn",
                "card_network_code": "visa",
                "start_at": "2026-04-01T00:00:00+08:00",
                "end_at": "2026-04-30T23:59:59+08:00",
                "created_by": "admin_001",
            },
        )
        self.assertEqual(201, activity.status_code)

    def test_admin_navigation_links_are_reachable_after_login(self) -> None:
        self.admin_service.create_admin("admin@example.com", "AdminPass123!")
        login = self.client.post(
            "/api/admin/auth/login",
            json={"email": "admin@example.com", "password": "AdminPass123!"},
        )
        self.assertEqual(200, login.status_code)

        admin_home = self.client.get("/admin")
        self.assertEqual(200, admin_home.status_code)
        self.assertIn('id="admin-quick-links"', admin_home.text)
        self.assertIn("快捷入口", admin_home.text)
        self.assertIn("用户投稿权限", admin_home.text)
        home_links = self._extract_links(admin_home.text)
        for path in (
            "/",
            "/register",
            "/account",
            "/admin/activities/new",
            "/admin/activities/manage",
            "/admin/accounts/manage",
            "/admin/user-cards/new",
            "/admin/user-cards/manage",
            "/admin/user-cards/detail",
        ):
            self.assertIn(path, home_links)
            response = self.client.get(path, follow_redirects=False)
            self.assertEqual(200, response.status_code)

        create_page = self.client.get("/admin/activities/new")
        self.assertIn('id="activity-form"', create_page.text)

        manage_page = self.client.get("/admin/activities/manage")
        self.assertIn('id="filter-form"', manage_page.text)
        self.assertIn('id="review-form"', manage_page.text)

        account_manage = self.client.get("/admin/accounts/manage")
        self.assertIn('id="account-permission-search-form"', account_manage.text)

        card_catalog_manage = self.client.get("/admin/card-catalog/manage")
        self.assertIn('id="card-issuer-form"', card_catalog_manage.text)
        self.assertIn('id="card-product-form"', card_catalog_manage.text)
        self.assertIn('id="card-alias-form"', card_catalog_manage.text)
        self.assertIn('id="card-candidate-list"', card_catalog_manage.text)

        user_card_form = self.client.get("/admin/user-cards/new")
        self.assertIn('id="user-card-form"', user_card_form.text)

        user_card_manage = self.client.get("/admin/user-cards/manage")
        self.assertIn('id="user-card-filter-form"', user_card_manage.text)

        user_card_detail = self.client.get("/admin/user-cards/detail")
        self.assertIn('id="user-card-detail-form"', user_card_detail.text)

        admin_login_page = self.client.get("/admin/login")
        self.assertEqual(200, admin_login_page.status_code)
        self.assertIn('id="admin-login-form"', admin_login_page.text)

    def test_admin_pages_station_links_are_reachable_after_login(self) -> None:
        self.admin_service.create_admin("admin@example.com", "AdminPass123!")
        login = self.client.post(
            "/api/admin/auth/login",
            json={"email": "admin@example.com", "password": "AdminPass123!"},
        )
        self.assertEqual(200, login.status_code)

        seeds = [
            "/admin",
            "/admin/activities/new",
            "/admin/activities/manage",
            "/admin/accounts/manage",
            "/admin/card-catalog/manage",
            "/admin/user-cards/new",
            "/admin/user-cards/manage",
            "/admin/user-cards/detail",
        ]
        discovered_links: set[str] = set()
        for path in seeds:
            response = self.client.get(path)
            self.assertEqual(200, response.status_code)
            discovered_links.update(self._site_links(response.text))

        self.assertIn("/", discovered_links)
        self.assertIn("/register", discovered_links)
        self.assertIn("/account", discovered_links)
        self.assertIn("/admin/activities/new", discovered_links)
        self.assertIn("/admin/activities/manage", discovered_links)
        self.assertIn("/admin/accounts/manage", discovered_links)
        self.assertIn("/admin/card-catalog/manage", discovered_links)
        self.assertIn("/admin/user-cards/new", discovered_links)
        self.assertIn("/admin/user-cards/manage", discovered_links)
        self.assertIn("/admin/user-cards/detail", discovered_links)

        for path in sorted(discovered_links):
            response = self.client.get(path, follow_redirects=False)
            self.assertEqual(200, response.status_code, path)

    def test_admin_magic_link_request_is_generic_and_only_sends_for_existing_admin(self) -> None:
        missing = self.client.post(
            "/api/admin/auth/email-link/request",
            json={"email": "missing-admin@example.com", "redirect_to": "/admin/activities/manage"},
        )
        self.assertEqual(200, missing.status_code)
        self.assertEqual({"ok": True, "message": "if the account exists, link sent"}, missing.json())
        self.assertEqual([], self.admin_magic_link_sender.messages)

        self.admin_service.create_admin("admin@example.com", "AdminPass123!")
        existing = self.client.post(
            "/api/admin/auth/email-link/request",
            json={"email": "admin@example.com", "redirect_to": "/admin/activities/manage"},
        )
        self.assertEqual(200, existing.status_code)
        self.assertEqual("if the account exists, link sent", existing.json()["message"])
        self.assertIn("https://mail.bonusradars.com/auth/admin/email-link/consume?token=", existing.json()["debug_magic_link"])
        self.assertEqual(1, len(self.admin_magic_link_sender.messages))
        sent = self.admin_magic_link_sender.messages[-1]
        self.assertEqual("admin@example.com", sent["email"])
        self.assertEqual("https://mail.bonusradars.com/admin/activities/manage", sent["redirect_to"])
        self.assertIn("https://mail.bonusradars.com/auth/admin/email-link/consume?token=", sent["magic_link"])

    def test_admin_magic_link_consume_sets_admin_session(self) -> None:
        self.admin_service.create_admin("admin@example.com", "AdminPass123!")
        requested = self.client.post(
            "/api/admin/auth/email-link/request",
            json={"email": "admin@example.com", "redirect_to": "/admin/activities/manage"},
        )
        self.assertEqual(200, requested.status_code)

        token = self.admin_magic_link_sender.last_token()
        consumed = self.client.get(f"/auth/admin/email-link/consume?token={token}", follow_redirects=False)
        self.assertEqual(302, consumed.status_code)
        self.assertEqual("/admin/activities/manage", consumed.headers["location"])
        self.assertIn("bonusraders_admin_session=", consumed.headers.get("set-cookie", ""))

        me = self.client.get("/api/admin/auth/me")
        self.assertEqual(200, me.status_code)
        self.assertEqual("admin@example.com", me.json()["email"])

    def test_admin_logout_revokes_current_session(self) -> None:
        self.admin_service.create_admin("admin@example.com", "AdminPass123!")
        login = self.client.post(
            "/api/admin/auth/login",
            json={"email": "admin@example.com", "password": "AdminPass123!"},
        )
        self.assertEqual(200, login.status_code)

        before = self.client.get("/api/admin/auth/me")
        self.assertEqual(200, before.status_code)

        logout = self.client.post("/api/admin/auth/logout")
        self.assertEqual(200, logout.status_code)
        self.assertEqual({"ok": True, "message": "logged out"}, logout.json())
        self.assertIn("bonusraders_admin_session=", logout.headers.get("set-cookie", ""))

        after = self.client.get("/api/admin/auth/me")
        self.assertEqual(401, after.status_code)
        self.assertEqual("ADMIN_AUTH_REQUIRED", after.json()["error_code"])

        protected = self.client.post(
            "/api/admin/activities",
            json={
                "title": "需要管理员权限",
                "event_type_code": "cashback",
                "issuer_bank_code": "hsbc_cn",
                "card_network_code": "visa",
                "start_at": "2026-04-01T00:00:00+08:00",
                "end_at": "2026-04-30T23:59:59+08:00",
                "created_by": "admin_001",
            },
        )
        self.assertEqual(401, protected.status_code)
        self.assertEqual("ADMIN_AUTH_REQUIRED", protected.json()["error_code"])

    def test_user_and_admin_sessions_can_coexist_in_same_browser(self) -> None:
        self.admin_service.create_admin("admin@example.com", "AdminPass123!")
        admin_login = self.client.post(
            "/api/admin/auth/login",
            json={"email": "admin@example.com", "password": "AdminPass123!"},
        )
        self.assertEqual(200, admin_login.status_code)

        self.client.post("/api/auth/email-link/request", json={"email": "user@example.com"})
        sender = self.auth_service.magic_link_sender
        user_token = sender.last_token()
        consumed = self.client.get(f"/auth/email-link/consume?token={user_token}", follow_redirects=False)
        self.assertEqual(302, consumed.status_code)

        user_profile = self.client.get("/api/account/profile")
        self.assertEqual(200, user_profile.status_code)
        self.assertEqual("user@example.com", user_profile.json()["email"])

        admin_me = self.client.get("/api/admin/auth/me")
        self.assertEqual(200, admin_me.status_code)
        self.assertEqual("admin@example.com", admin_me.json()["email"])

    def test_create_admin_cli_creates_account(self) -> None:
        with tempfile.NamedTemporaryFile(suffix=".db") as database_file:
            result = subprocess.run(
                [
                    ".venv/bin/python",
                    "-m",
                    "app.main",
                    "create-admin",
                    "--db",
                    database_file.name,
                    "--email",
                    "cli-admin@example.com",
                    "--password",
                    "AdminPass123!",
                ],
                cwd="/Users/siconghuang/src/bonusradar",
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(0, result.returncode, msg=result.stderr)
            self.assertIn("created", result.stdout)

            repository = create_sqlite_repository(database_file.name)
            try:
                row = repository.connection.execute(
                    "SELECT email, status FROM admin_users WHERE email = ?",
                    ("cli-admin@example.com",),
                ).fetchone()
                self.assertIsNotNone(row)
                self.assertEqual("cli-admin@example.com", row["email"])
                self.assertEqual("active", row["status"])
            finally:
                repository.connection.close()

    def _extract_links(self, html: str) -> list[str]:
        parser = LinkCollector()
        parser.feed(html)
        return parser.links

    def _site_links(self, html: str) -> set[str]:
        return {
            href
            for href in self._extract_links(html)
            if href.startswith("/")
            and not href.startswith("/static/")
            and not href.startswith("/uploads/")
        }
