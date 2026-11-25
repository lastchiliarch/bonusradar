from __future__ import annotations

import unittest
from html.parser import HTMLParser
from urllib.parse import urlencode

from fastapi.testclient import TestClient

from app.account_support import FakeEmailSender, InMemoryVerificationCodeStore
from app.auth_service import AuthService
from app.auth_support import FakeMagicLinkEmailSender
from app.http_app import create_app
from app.service import AccountService, ActivityService, UserCardService
from app.sqlite_repository import create_sqlite_repository
from tests.catalog_fixtures import seed_test_card_catalog


class SequenceCodeGenerator:
    def __init__(self, codes: list[str]) -> None:
        self.codes = codes
        self.index = 0

    def __call__(self) -> str:
        code = self.codes[self.index]
        self.index += 1
        return code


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


class AccountAcceptanceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.repository = create_sqlite_repository()
        seed_test_card_catalog(self.repository)
        self.activity_service = ActivityService(self.repository)
        self.code_store = InMemoryVerificationCodeStore()
        self.email_sender = FakeEmailSender()
        self.account_service = AccountService(
            self.repository,
            self.code_store,
            self.email_sender,
            code_generator=SequenceCodeGenerator(
                [
                    "111111",
                    "222222",
                    "333333",
                    "444444",
                    "555555",
                    "666666",
                    "777777",
                    "888888",
                    "999999",
                ]
            ),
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

    def test_register_flow_email_validation_and_activation_gate(self) -> None:
        invalid = self._request(
            "POST",
            "/api/auth/register/request-code",
            {"email": "foo@gamil.com"},
            expected_status=400,
        )
        self.assertEqual("EMAIL_DOMAIN_TYPO", invalid["body"]["error_code"])
        self.assertEqual("gmail.com", invalid["body"]["suggestion"])

        created = self._request("POST", "/api/auth/register/request-code", {"email": "User@Example.com"})
        self.assertEqual("user@example.com", created["body"]["email"])
        user_id = created["body"]["user_uid"]
        self.assertEqual("pending_verification", created["body"]["status_label"])
        self.assertEqual({"email": "user@example.com", "scene": "register", "code": "111111"}, self.email_sender.messages[-1])
        email_log = self.repository.connection.execute(
            "SELECT provider, scene, recipient_email, status FROM email_send_logs ORDER BY id DESC LIMIT 1"
        ).fetchone()
        self.assertIsNotNone(email_log)
        self.assertEqual("fake", email_log["provider"])
        self.assertEqual("register", email_log["scene"])
        self.assertEqual("user@example.com", email_log["recipient_email"])
        self.assertEqual("sent", email_log["status"])

        blocked_card = self._request(
            "POST",
            "/api/user/cards",
            {
                "user_id": user_id,
                "issuer_bank_code": "cmb_cn",
                "card_product_code": "cmb_classic",
            },
            expected_status=409,
        )
        self.assertIn("account is not active", blocked_card["body"]["error"])

        verified = self._request(
            "POST",
            "/api/auth/register/verify",
            {"email": "user@example.com", "code": "111111"},
        )
        self.assertEqual("active", verified["body"]["status_label"])
        self.assertEqual(1, verified["body"]["push_email_enabled"])

        created_card = self._request(
            "POST",
            "/api/user/cards",
            {
                "user_id": user_id,
                "issuer_bank_code": "cmb_cn",
                "card_product_code": "cmb_classic",
            },
            expected_status=201,
        )
        self.assertEqual(201, created_card["status"])

    def test_verify_register_code_also_creates_session(self) -> None:
        self._request("POST", "/api/auth/register/request-code", {"email": "session-after-register@example.com"})
        response = self.client.post(
            "/api/auth/register/verify",
            json={"email": "session-after-register@example.com", "code": "111111"},
        )
        self.assertEqual(200, response.status_code, response.json())
        self.assertIn("bonusraders_session=", response.headers.get("set-cookie", ""))

        me = self._request("GET", "/api/auth/me")
        self.assertEqual(200, me["status"])
        self.assertEqual("session-after-register@example.com", me["body"]["email"])
        self.assertEqual("active", me["body"]["status_label"])

    def test_account_frontend_pages_and_assets_are_served(self) -> None:
        home_page = self.client.get("/")
        self.assertEqual(200, home_page.status_code)
        self.assertIn("Bonusraders 首页", home_page.text)
        self.assertIn("先看值得追的活动，再决定下一步动作", home_page.text)
        self.assertIn('href="/cards/new"', home_page.text)
        self.assertIn('id="home-recommend-list"', home_page.text)
        self.assertIn('id="home-personal-list"', home_page.text)
        self.assertIn('/static/home.js?v=20260408e', home_page.text)
        self.assertIn('/static/admin-common.js?v=20260408e', home_page.text)

        register_page = self.client.get("/register")
        self.assertEqual(200, register_page.status_code)
        self.assertIn("登录和注册都放在同一个入口里", register_page.text)
        self.assertIn('id="register-request-form"', register_page.text)
        self.assertIn('id="register-verify-form"', register_page.text)
        self.assertIn('id="magic-link-request-form"', register_page.text)
        self.assertIn('/static/register.js?v=20260408h', register_page.text)
        self.assertIn('/static/admin-common.js?v=20260408h', register_page.text)

        account_page = self.client.get("/account")
        self.assertEqual(200, account_page.status_code)
        self.assertIn("在这里管理账户、卡片和下一步去向", account_page.text)
        self.assertIn('id="account-profile-form"', account_page.text)
        self.assertIn('id="request-email-change-form"', account_page.text)
        self.assertIn('id="logout-account-btn"', account_page.text)
        self.assertIn('id="account-card-list"', account_page.text)
        self.assertIn('id="account-activity-summary"', account_page.text)
        self.assertIn('id="account-match-list"', account_page.text)
        self.assertIn('name="push_min_value_amount"', account_page.text)
        self.assertIn("按我的持卡匹配到的活动", account_page.text)
        self.assertIn("现在可以直接在这里修改别名、地区、卡组织、卡等级，也可以删除不再持有的卡。", account_page.text)
        self.assertIn('/static/account.js?v=20260408e', account_page.text)
        self.assertIn('/static/admin-common.js?v=20260408e', account_page.text)

        cards_page = self.client.get("/cards/new")
        self.assertEqual(200, cards_page.status_code)
        self.assertIn("添加我的卡", cards_page.text)
        self.assertIn('id="self-card-form"', cards_page.text)
        self.assertIn("发卡行 *", cards_page.text)
        self.assertIn("卡产品 *", cards_page.text)
        self.assertIn('placeholder="输入发卡行"', cards_page.text)
        self.assertIn('placeholder="输入卡产品"', cards_page.text)
        self.assertNotIn("发卡行编码", cards_page.text)
        self.assertNotIn("卡产品编码", cards_page.text)
        self.assertIn('id="self-card-activity-link"', cards_page.text)
        self.assertIn('id="self-card-return-link"', cards_page.text)
        self.assertIn('/static/user-card-self-service.js?v=20260408e', cards_page.text)
        self.assertIn('/static/admin-common.js?v=20260408e', cards_page.text)

        activities_page = self.client.get("/activities")
        self.assertEqual(200, activities_page.status_code)
        self.assertIn("完整公开活动列表", activities_page.text)
        self.assertIn('id="public-activity-list"', activities_page.text)
        self.assertIn('id="public-activity-filter-summary"', activities_page.text)
        self.assertIn('id="public-activity-prev-btn"', activities_page.text)
        self.assertIn('/static/activity-list.js?v=20260408e', activities_page.text)
        self.assertIn('/static/admin-common.js?v=20260408e', activities_page.text)

        submit_page = self.client.get("/activities/submit")
        self.assertEqual(200, submit_page.status_code)
        self.assertIn("把你发现的羊毛机会提交给管理员审核", submit_page.text)
        self.assertIn('id="activity-submit-form"', submit_page.text)
        self.assertIn('id="submit-bank-input"', submit_page.text)
        self.assertIn('id="submit-product-input"', submit_page.text)
        self.assertIn('id="submit-quick-fill-btn"', submit_page.text)
        self.assertIn('id="submit-image-file-input"', submit_page.text)
        self.assertIn('id="activity-submit-list"', submit_page.text)
        self.assertIn('/static/activity-submit.js?v=20260414a', submit_page.text)
        self.assertIn('/static/admin-common.js?v=20260414a', submit_page.text)

        detail_page = self.client.get("/activities/1")
        self.assertEqual(200, detail_page.status_code)
        self.assertIn('id="detail-add-card-link"', detail_page.text)
        self.assertIn('id="public-card-match-panel"', detail_page.text)
        self.assertIn('/static/activity-detail.js?v=20260408e', detail_page.text)
        self.assertIn('/static/admin-common.js?v=20260408e', detail_page.text)

        register_asset = self.client.get("/static/register.js")
        self.assertEqual(200, register_asset.status_code)
        self.assertIn("handleRequestRegisterCode", register_asset.text)
        self.assertIn("handleMagicLinkRequest", register_asset.text)
        self.assertIn("persistAccountContext", register_asset.text)
        self.assertIn("/cards/new", register_asset.text)
        self.assertIn("当前环境不会真的发邮件，请直接点击下面的调试登录链接。", register_asset.text)
        self.assertNotIn("cardwool_account_context", register_asset.text)
        self.assertNotIn('const ACCOUNT_STORAGE_KEY = "bonusraders_account_context";', register_asset.text)

        account_asset = self.client.get("/static/account.js")
        self.assertEqual(200, account_asset.status_code)
        self.assertIn("loadProfile", account_asset.text)
        self.assertIn("handleRequestEmailChange", account_asset.text)
        self.assertIn("handleDeleteAccount", account_asset.text)
        self.assertIn("handleLogout", account_asset.text)
        self.assertIn("loadMyCards", account_asset.text)
        self.assertIn("loadMatchedActivities", account_asset.text)
        self.assertIn("renderMatchedActivities", account_asset.text)
        self.assertIn("buildActivityManageLink", account_asset.text)
        self.assertIn("handleUpdateCard", account_asset.text)
        self.assertIn("handleDeleteCard", account_asset.text)
        self.assertIn("account-card-edit-btn", account_asset.text)
        self.assertNotIn("cardwool_account_context", account_asset.text)
        self.assertNotIn('localStorage.removeItem(ACCOUNT_STORAGE_KEY);', account_asset.text)

        common_asset = self.client.get("/static/admin-common.js")
        self.assertEqual(200, common_asset.status_code)
        self.assertIn('window.location.pathname === "/register"', common_asset.text)

        cards_asset = self.client.get("/static/user-card-self-service.js")
        self.assertEqual(200, cards_asset.status_code)
        self.assertIn("loadCurrentUser", cards_asset.text)
        self.assertIn("renderStoredUserState", cards_asset.text)
        self.assertIn("payload.user_id = selfCardState.currentUser.user_uid", cards_asset.text)
        self.assertIn("handleSubmit", cards_asset.text)
        self.assertIn("buildActivityManageLink", cards_asset.text)

        home_asset = self.client.get("/static/home.js")
        self.assertEqual(200, home_asset.status_code)
        self.assertIn("loadFeaturedActivities()", home_asset.text)
        self.assertIn("loadPersonalData()", home_asset.text)
        self.assertIn("renderPersonalArea()", home_asset.text)
        self.assertIn("欢迎回来，接着把你感兴趣的活动推进下去", home_asset.text)
        self.assertIn("先快速浏览公开活动，再决定要不要登录", home_asset.text)

        activities_asset = self.client.get("/static/activity-list.js")
        self.assertEqual(200, activities_asset.status_code)
        self.assertIn("loadActivities", activities_asset.text)
        self.assertIn("buildActivityDetailLink", activities_asset.text)
        self.assertIn("renderPagination", activities_asset.text)
        self.assertIn("renderFilterSummary", activities_asset.text)
        self.assertIn("activityListState.currentAccount = await loadCurrentAccount();", activities_asset.text)
        self.assertIn("function buildSecondaryAction(activity)", activities_asset.text)
        self.assertIn("已登录，直接查看详情", activities_asset.text)
        self.assertIn("登录后看完整内容", activities_asset.text)

        submit_asset = self.client.get("/static/activity-submit.js")
        self.assertEqual(200, submit_asset.status_code)
        self.assertIn("handleSubmitActivity", submit_asset.text)
        self.assertIn("loadMySubmissions", submit_asset.text)
        self.assertNotIn("handleBankChange", submit_asset.text)
        self.assertNotIn("fillProductOptions", submit_asset.text)
        self.assertNotIn("submit-bank-select", submit_asset.text)
        self.assertIn("/api/user/activities", submit_asset.text)
        self.assertIn("/api/activity-drafts/parse", submit_asset.text)
        self.assertIn("/api/user/uploads/images", submit_asset.text)
        self.assertIn("activity-submit-user-badge", submit_asset.text)
        self.assertIn("estimated_value_amount", submit_asset.text)

        activity_detail_asset = self.client.get("/static/activity-detail.js")
        self.assertEqual(200, activity_detail_asset.status_code)
        self.assertIn("function detailFallback(activity, value, authedFallback = \"-\")", activity_detail_asset.text)
        self.assertIn("return activity.has_full_access ? authedFallback : \"登录后查看\";", activity_detail_asset.text)
        self.assertIn("const rewardText = detailFallback(activity, activity.reward_detail);", activity_detail_asset.text)
        self.assertIn("document.getElementById(\"public-risk\").textContent = detailFallback(activity, activity.risk_tip);", activity_detail_asset.text)

        activity_manage_asset = self.client.get("/static/activity-manage.js")
        self.assertEqual(200, activity_manage_asset.status_code)
        self.assertIn("renderFilterSummary", activity_manage_asset.text)
        self.assertIn("labelForFilterKey", activity_manage_asset.text)

        card_catalog_asset = self.client.get("/static/card-catalog-manage.js")
        self.assertEqual(200, card_catalog_asset.status_code)
        self.assertIn("loadCardCatalog", card_catalog_asset.text)
        self.assertIn("/api/admin/card-catalog/issuers", card_catalog_asset.text)
        self.assertIn("/api/admin/card-catalog/products", card_catalog_asset.text)
        self.assertIn("/api/admin/card-catalog/aliases", card_catalog_asset.text)
        self.assertIn("/api/admin/card-catalog/candidates", card_catalog_asset.text)
        self.assertIn("handleResolveCandidate", card_catalog_asset.text)

        activity_create_asset = self.client.get("/static/activity-create.js")
        self.assertEqual(200, activity_create_asset.status_code)
        self.assertIn("syncClaimReminderFields", activity_create_asset.text)
        self.assertIn("claim-reminder-enabled-input", activity_create_asset.text)
        self.assertIn("handleQuickFill", activity_create_asset.text)

        activity_manage_page = self.client.get("/admin/activities/manage", follow_redirects=False)
        self.assertEqual(302, activity_manage_page.status_code)
        self.assertEqual("/admin/login", activity_manage_page.headers["location"])

        card_catalog_page = self.client.get("/admin/card-catalog/manage", follow_redirects=False)
        self.assertEqual(302, card_catalog_page.status_code)
        self.assertEqual("/admin/login", card_catalog_page.headers["location"])

        admin_page = self.client.get("/admin", follow_redirects=False)
        self.assertEqual(302, admin_page.status_code)
        self.assertEqual("/admin/login", admin_page.headers["location"])

    def test_public_page_links_and_user_flow_can_be_followed_without_dead_end(self) -> None:
        activity = self.activity_service.create_activity(
            {
                "title": "公开页链路回归活动",
                "summary": "用于验证页面链接和登录回跳",
                "content": "登录后应能继续查看详情并录卡。",
                "event_type_code": "cashback",
                "issuer_bank_code": "hsbc_hk",
                "card_network_code": "mastercard",
                "card_product_code": "hsbc_pulse_hk",
                "reward_detail": "满 400 减 40",
                "participation_condition": "港卡也可参与",
                "participation_steps": "报名后消费",
                "risk_tip": "名额有限",
                "country_code": "CN",
                "start_at": "2026-04-01T00:00:00+08:00",
                "end_at": "2026-04-30T23:59:59+08:00",
                "created_by": "admin_link",
            }
        )
        self.activity_service.review_activity(activity.id, {"reviewed_by": "reviewer", "is_valid": True})
        self.activity_service.publish_activity(activity.id, "ops")

        home_links = self._extract_links(self.client.get("/").text)
        for path in ("/register", "/account", "/cards/new", "/activities", "/activities/submit"):
            self.assertIn(path, home_links)
            self.assertEqual(200, self.client.get(path).status_code)

        detail_page = self.client.get(f"/activities/{activity.id}")
        self.assertEqual(200, detail_page.status_code)
        detail_links = self._extract_links(detail_page.text)
        self.assertIn("/register", detail_links)
        self.assertIn("/cards/new", detail_links)
        self.assertIn("/account", detail_links)
        self.assertIn("/activities", detail_links)

        register_from_detail = self.client.get(f"/register?next=%2Factivities%2F{activity.id}")
        self.assertEqual(200, register_from_detail.status_code)
        cards_from_detail = self.client.get(f"/cards/new?next=%2Factivities%2F{activity.id}")
        self.assertEqual(200, cards_from_detail.status_code)

        requested = self._request(
            "POST",
            "/api/auth/email-link/request",
            {"email": "754520135@qq.com", "redirect_to": f"/activities/{activity.id}"},
        )
        token = requested["body"]["debug_magic_link"].split("token=")[1]

        consumed = self.client.get(f"/auth/email-link/consume?token={token}", follow_redirects=False)
        self.assertEqual(302, consumed.status_code)
        self.assertEqual(f"/activities/{activity.id}", consumed.headers["location"])

        current_account = self.client.get("/api/auth/me")
        self.assertEqual(200, current_account.status_code)
        self.assertEqual("754520135@qq.com", current_account.json()["email"])

        created_card = self.client.post(
            "/api/user/cards",
            json={
                "issuer_bank_code": "hsbc_hk",
                "card_network_code": "mastercard",
                "card_product_code": "hsbc_pulse_hk",
                "region_code": "HK",
                "card_type_code": "credit",
                "alias": "香港汇丰 pulse",
            },
        )
        self.assertEqual(201, created_card.status_code)

        profile = self.client.get("/api/account/profile")
        self.assertEqual(200, profile.status_code)
        self.assertEqual("754520135@qq.com", profile.json()["email"])

        matches = self.client.get("/api/account/activity-matches")
        self.assertEqual(200, matches.status_code)
        self.assertEqual(1, matches.json()["total"])
        self.assertEqual(activity.id, matches.json()["items"][0]["activity"]["id"])

        account_page_links = self._extract_links(self.client.get("/account").text)
        self.assertIn("/cards/new", account_page_links)
        self.assertIn("/activities", account_page_links)

        cards_page_links = self._extract_links(self.client.get(f"/cards/new?next=%2Factivities%2F{activity.id}").text)
        self.assertIn("/register", cards_page_links)
        self.assertIn("/account", cards_page_links)

    def test_public_pages_station_links_are_reachable(self) -> None:
        activity = self.activity_service.create_activity(
            {
                "title": "页面链接巡检活动",
                "summary": "用于验证公开页面站内链接",
                "content": "活动详情页的链接也应该可达。",
                "event_type_code": "cashback",
                "issuer_bank_code": "hsbc_hk",
                "card_network_code": "mastercard",
                "card_product_code": "hsbc_pulse_hk",
                "reward_detail": "满 400 减 40",
                "country_code": "CN",
                "start_at": "2026-04-01T00:00:00+08:00",
                "end_at": "2026-04-30T23:59:59+08:00",
                "created_by": "public_link_audit",
            }
        )
        self.activity_service.review_activity(activity.id, {"reviewed_by": "reviewer", "is_valid": True})
        self.activity_service.publish_activity(activity.id, "ops")

        seeds = [
            "/",
            "/register",
            "/account",
            "/cards/new",
            "/activities",
            f"/activities/{activity.id}",
        ]
        discovered_links: set[str] = set()
        for path in seeds:
            response = self.client.get(path)
            self.assertEqual(200, response.status_code)
            discovered_links.update(self._site_links(response.text))

        self.assertIn("/register", discovered_links)
        self.assertIn("/account", discovered_links)
        self.assertIn("/cards/new", discovered_links)
        self.assertIn("/activities", discovered_links)

        for path in sorted(discovered_links):
            response = self.client.get(path, follow_redirects=False)
            self.assertIn(response.status_code, {200, 302}, path)
            if path.startswith("/admin"):
                self.assertEqual("/admin/login", response.headers["location"])
            else:
                self.assertNotEqual(404, response.status_code, path)

    def test_register_code_rate_limit_and_wrong_code_locking(self) -> None:
        created = self._request("POST", "/api/auth/register/request-code", {"email": "rate@example.com"})
        self.assertEqual("pending_verification", created["body"]["status_label"])

        limited = self._request(
            "POST",
            "/api/auth/register/request-code",
            {"email": "rate@example.com"},
            expected_status=429,
        )
        self.assertEqual("EMAIL_SEND_RATE_LIMITED", limited["body"]["error_code"])

        for index in range(4):
            wrong = self._request(
                "POST",
                "/api/auth/register/verify",
                {"email": "rate@example.com", "code": f"00000{index}"},
                expected_status=400,
            )
            self.assertEqual("EMAIL_CODE_INVALID", wrong["body"]["error_code"])

        locked = self._request(
            "POST",
            "/api/auth/register/verify",
            {"email": "rate@example.com", "code": "123123"},
            expected_status=400,
        )
        self.assertEqual("EMAIL_CODE_LOCKED", locked["body"]["error_code"])

    def test_change_email_and_profile(self) -> None:
        account = self._register_and_activate("base@example.com", "111111")
        user_id = account["user_uid"]

        typo = self._request(
            "POST",
            "/api/account/email/request-change",
            {"user_id": user_id, "new_email": "new_mail@hotnail.com"},
            expected_status=400,
        )
        self.assertEqual("EMAIL_DOMAIN_TYPO", typo["body"]["error_code"])

        requested = self._request(
            "POST",
            "/api/account/email/request-change",
            {"user_id": user_id, "new_email": "next@example.com"},
        )
        self.assertEqual("next@example.com", requested["body"]["pending_email"])
        self.assertEqual({"email": "next@example.com", "scene": "change_email", "code": "222222"}, self.email_sender.messages[-1])

        confirmed = self._request(
            "POST",
            "/api/account/email/confirm-change",
            {"user_id": user_id, "new_email": "next@example.com", "code": "222222"},
        )
        self.assertEqual("next@example.com", confirmed["body"]["email"])
        self.assertIsNone(confirmed["body"]["pending_email"])

        profile = self._request("GET", f"/api/account/profile?user_id={user_id}")
        self.assertEqual("next@example.com", profile["body"]["email"])

    def test_push_preferences_close_reactivate_and_delete_account(self) -> None:
        pending = self._request("POST", "/api/auth/register/request-code", {"email": "closeme@example.com"})
        user_id = pending["body"]["user_uid"]

        cannot_enable_pending = self._request(
            "PATCH",
            "/api/account/push-preferences",
            {"user_id": user_id, "push_email_enabled": True},
            expected_status=409,
        )
        self.assertIn("only active account", cannot_enable_pending["body"]["error"])

        self._request(
            "POST",
            "/api/auth/register/verify",
            {"email": "closeme@example.com", "code": "111111"},
        )

        disabled = self._request(
            "PATCH",
            "/api/account/push-preferences",
            {"user_id": user_id, "push_email_enabled": False, "push_min_value_amount": 5},
        )
        self.assertEqual(0, disabled["body"]["push_email_enabled"])
        self.assertEqual(5.0, disabled["body"]["push_min_value_amount"])

        closed = self._request("POST", "/api/account/close", {"user_id": user_id})
        self.assertEqual("closed", closed["body"]["status_label"])

        blocked_card = self._request(
            "POST",
            "/api/user/cards",
            {"user_id": user_id, "issuer_bank_code": "cmb_cn", "card_product_code": "cmb_classic"},
            expected_status=409,
        )
        self.assertIn("account is not active", blocked_card["body"]["error"])

        self._request("POST", "/api/account/reactivate/request-code", {"user_id": user_id})
        reactivated = self._request(
            "POST",
            "/api/account/reactivate/verify",
            {"user_id": user_id, "code": "222222"},
        )
        self.assertEqual("active", reactivated["body"]["status_label"])

        self._request("POST", "/api/account/delete/request-code", {"user_id": user_id})
        deleted = self._request(
            "DELETE",
            "/api/account",
            {"user_id": user_id, "code": "333333"},
        )
        self.assertEqual("deleted", deleted["body"]["status_label"])

        profile = self._request("GET", f"/api/account/profile?user_id={user_id}", expected_status=404)
        self.assertEqual(404, profile["status"])

    def test_account_can_list_matched_online_activities(self) -> None:
        account = self._register_and_activate("matcher@example.com", "111111")
        user_id = account["user_uid"]

        self._request(
            "POST",
            "/api/user/cards",
            {
                "user_id": user_id,
                "issuer_bank_code": "hsbc_cn",
                "country_code": "CN",
                "region_code": "SH",
                "card_network_code": "visa",
                "card_product_code": "hsbc_travel",
                "card_level_code": "signature",
                "card_type_code": "credit",
                "alias": "我的汇丰旅行卡",
            },
            expected_status=201,
        )

        exact = self.activity_service.create_activity(
            {
                "title": "汇丰旅行卡春季返现",
                "summary": "指定卡消费返现",
                "event_type_code": "cashback",
                "issuer_bank_code": "hsbc_cn",
                "card_network_code": "visa",
                "card_product_code": "hsbc_travel",
                "card_level_requirement": "platinum",
                "card_type_restriction": "credit",
                "country_code": "CN",
                "region_code": "SH",
                "value_score": 5,
                "start_at": "2026-04-01T00:00:00+08:00",
                "end_at": "2026-04-30T23:59:59+08:00",
                "created_by": "admin_matcher",
            }
        )
        broad = self.activity_service.create_activity(
            {
                "title": "汇丰 Visa 通用礼遇",
                "summary": "只要是汇丰 Visa 信用卡即可",
                "event_type_code": "travel",
                "issuer_bank_code": "hsbc_cn",
                "card_network_code": "visa",
                "card_type_restriction": "credit",
                "country_code": "CN",
                "value_score": 4,
                "start_at": "2026-04-01T00:00:00+08:00",
                "end_at": "2026-04-30T23:59:59+08:00",
                "created_by": "admin_matcher",
            }
        )
        wrong_bank = self.activity_service.create_activity(
            {
                "title": "招行专属活动",
                "summary": "别的银行不应命中",
                "event_type_code": "cashback",
                "issuer_bank_code": "cmb_cn",
                "card_network_code": "visa",
                "card_type_restriction": "credit",
                "start_at": "2026-04-01T00:00:00+08:00",
                "end_at": "2026-04-30T23:59:59+08:00",
                "created_by": "admin_matcher",
            }
        )
        wrong_level = self.activity_service.create_activity(
            {
                "title": "需要无限卡的活动",
                "summary": "卡等级不足时不应命中",
                "activity_type": "bank",
                "event_type_code": "travel",
                "issuer_bank_code": "hsbc_cn",
                "card_network_code": "visa",
                "card_level_requirement": "infinite",
                "card_type_restriction": "credit",
                "start_at": "2026-04-01T00:00:00+08:00",
                "end_at": "2026-04-30T23:59:59+08:00",
                "created_by": "admin_matcher",
            }
        )
        wrong_type = self.activity_service.create_activity(
            {
                "title": "酒店会员日活动",
                "summary": "非银行卡活动不应命中",
                "activity_type": "hotel",
                "event_type_code": "travel",
                "issuer_bank_code": "hsbc_cn",
                "card_network_code": "visa",
                "card_type_restriction": "credit",
                "country_code": "CN",
                "region_code": "SH",
                "start_at": "2026-04-01T00:00:00+08:00",
                "end_at": "2026-04-30T23:59:59+08:00",
                "created_by": "admin_matcher",
            }
        )
        for activity in (exact, broad, wrong_bank, wrong_level, wrong_type):
            self.activity_service.review_activity(activity.id, {"reviewed_by": "reviewer", "is_valid": True})
            self.activity_service.publish_activity(activity.id, "ops")

        matched = self._request("GET", f"/api/account/activity-matches?user_id={user_id}")
        self.assertEqual(200, matched["status"])
        self.assertEqual(2, matched["body"]["total"])
        self.assertEqual(1, matched["body"]["user_card_total"])

        items = matched["body"]["items"]
        self.assertEqual("汇丰旅行卡春季返现", items[0]["activity"]["title"])
        self.assertEqual("汇丰 Visa 通用礼遇", items[1]["activity"]["title"])
        self.assertTrue(all(item["activity"]["activity_type"] == "bank" for item in items))
        self.assertEqual("我的汇丰旅行卡", items[0]["matched_cards"][0]["alias"])
        self.assertIn("具体卡产品命中", items[0]["match_reasons"])
        self.assertIn("地区命中", items[0]["match_reasons"])
        self.assertGreater(items[0]["match_score"], items[1]["match_score"])
        materialized = self.repository.connection.execute(
            """
            SELECT activity_id, eligible, failed_constraint_codes_json, passed_constraint_codes_json
            FROM user_activity_matches
            WHERE user_id = ?
            ORDER BY activity_id
            """,
            (user_id,),
        ).fetchall()
        self.assertEqual(4, len(materialized))
        eligible_rows = [row for row in materialized if row["eligible"] == 1]
        self.assertEqual(2, len(eligible_rows))
        failed_rows = [row for row in materialized if row["eligible"] == 0]
        self.assertEqual(2, len(failed_rows))
        self.assertTrue(any("issuer_entity_required" in (row["failed_constraint_codes_json"] or "") for row in failed_rows))
        self.assertTrue(any("card_level_min_required" in (row["failed_constraint_codes_json"] or "") for row in failed_rows))

    def test_matching_prefers_more_specific_activity_and_uses_country_fallback_recall(self) -> None:
        account = self._register_and_activate("rank@example.com", "111111")
        user_id = account["user_uid"]

        card = self._request(
            "POST",
            "/api/user/cards",
            {
                "user_id": user_id,
                "issuer_bank_code": "hsbc_cn",
                "country_code": "CN",
                "card_network_code": "visa",
                "card_product_code": "hsbc_travel",
                "card_type_code": "credit",
                "card_level_code": "signature",
            },
            expected_status=201,
        )
        card_id = card["body"]["id"]
        card_recall_pairs = [
            (row["key_type"], row["key_value"])
            for row in self.repository.connection.execute(
                "SELECT key_type, key_value FROM user_entity_recall_keys WHERE user_entity_id = ? ORDER BY key_type, key_value",
                (card_id,),
            ).fetchall()
        ]
        self.assertIn(("country", "CN"), card_recall_pairs)
        self.assertNotIn(("region", "CN-SH"), card_recall_pairs)

        generic = self.activity_service.create_activity(
            {
                "title": "汇丰境内信用卡消费奖励",
                "event_type_code": "cashback",
                "issuer_bank_code": "hsbc_cn",
                "card_network_code": "visa",
                "country_code": "CN",
                "card_type_restriction": "credit",
                "urgency_level_code": "normal",
                "start_at": "2026-04-01T00:00:00+08:00",
                "end_at": "2026-04-30T23:59:59+08:00",
                "created_by": "admin_001",
            }
        )
        specific = self.activity_service.create_activity(
            {
                "title": "汇丰 Travel 卡境内消费奖励",
                "event_type_code": "cashback",
                "issuer_bank_code": "hsbc_cn",
                "card_network_code": "visa",
                "card_product_code": "hsbc_travel",
                "country_code": "CN",
                "card_type_restriction": "credit",
                "card_level_requirement": "platinum",
                "urgency_level_code": "urgent",
                "start_at": "2026-04-01T00:00:00+08:00",
                "end_at": "2026-04-30T23:59:59+08:00",
                "created_by": "admin_001",
            }
        )
        for activity in (generic, specific):
            self.activity_service.review_activity(activity.id, {"reviewed_by": "reviewer", "is_valid": True})
            self.activity_service.publish_activity(activity.id, "admin_001")

        match_response = self._request(
            "GET",
            "/api/account/activity-matches?" + urlencode({"user_id": user_id}),
        )
        self.assertEqual(200, match_response["status"])
        items = match_response["body"]["items"]
        self.assertEqual(2, len(items))
        self.assertEqual(specific.id, items[0]["activity"]["id"])
        self.assertGreater(items[0]["match_score"], items[1]["match_score"])

        activity_recall_pairs = [
            (row["key_type"], row["key_value"])
            for row in self.repository.connection.execute(
                "SELECT key_type, key_value FROM activity_recall_keys WHERE activity_id = ? ORDER BY key_type, key_value",
                (specific.id,),
            ).fetchall()
        ]
        self.assertIn(("country", "CN"), activity_recall_pairs)
        self.assertNotIn(("region", "CN"), activity_recall_pairs)

    def test_manual_bank_and_product_names_are_normalized_before_matching(self) -> None:
        account = self._register_and_activate("normalized-match@example.com", "111111")
        user_id = account["user_uid"]

        created_card = self._request(
            "POST",
            "/api/user/cards",
            {
                "user_id": user_id,
                "issuer_bank_code": "香港汇丰",
                "region_code": "HK",
                "card_network_code": "Mastercard",
                "card_product_code": "汇丰 Pulse",
                "card_type_code": "credit",
                "card_level_code": "world",
                "alias": "手输 Pulse",
            },
            expected_status=201,
        )
        self.assertEqual("hsbc_hk", created_card["body"]["issuer_bank_code"])
        self.assertEqual("mastercard", created_card["body"]["card_network_code"])
        self.assertEqual("汇丰 Pulse", created_card["body"]["card_product_code"])
        self.assertEqual("hsbc_pulse_hk", created_card["body"]["card_code"])

        activity = self.activity_service.create_activity(
            {
                "title": "Pulse 手输名称归一化命中",
                "event_type_code": "cashback",
                "issuer_bank_code": "香港汇丰",
                "card_network_code": "Mastercard",
                "card_product_code": "汇丰 Pulse",
                "card_type_restriction": "credit",
                "region_code": "HK",
                "start_at": "2026-04-01T00:00:00+08:00",
                "end_at": "2026-04-30T23:59:59+08:00",
                "created_by": "admin_matcher",
            }
        )
        self.assertEqual("hsbc_hk", activity.issuer_bank_code)
        self.assertEqual("mastercard", activity.card_network_code)
        self.assertEqual("hsbc_pulse_hk", activity.card_product_code)
        self.activity_service.review_activity(activity.id, {"reviewed_by": "reviewer", "is_valid": True})
        self.activity_service.publish_activity(activity.id, "ops")

        matched = self._request("GET", f"/api/account/activity-matches?user_id={user_id}")
        self.assertEqual(1, matched["body"]["total"])
        item = matched["body"]["items"][0]
        self.assertEqual("Pulse 手输名称归一化命中", item["activity"]["title"])
        self.assertEqual("手输 Pulse", item["matched_cards"][0]["alias"])
        self.assertIn("发卡行命中", item["match_reasons"])
        self.assertIn("具体卡产品命中", item["match_reasons"])

    def test_end_to_end_hk_hsbc_pulse_card_matches_cn_activity_and_sends_email(self) -> None:
        account = self._register_and_activate("754520135@qq.com", "111111")
        user_id = account["user_uid"]

        created_card = self._request(
            "POST",
            "/api/user/cards",
            {
                "user_id": user_id,
                "issuer_bank_code": "hsbc_hk",
                "region_code": "HK",
                "card_network_code": "mastercard",
                "card_product_code": "hsbc_pulse_hk",
                "card_type_code": "credit",
                "alias": "香港汇丰 pulse",
            },
            expected_status=201,
        )
        card_id = created_card["body"]["id"]
        card_row = self.repository.fetch_user_card_row(card_id, user_id)
        self.assertIsNotNone(card_row)
        self.assertEqual("CN", card_row["country_code"])
        self.assertEqual("HK", card_row["region_code"])

        activity = self.activity_service.create_activity(
            {
                "title": "汇丰 Pulse 满 400 减 40",
                "summary": "香港汇丰 Pulse 在中国大陆消费可参与",
                "event_type_code": "cashback",
                "issuer_bank_code": "hsbc_hk",
                "card_network_code": "mastercard",
                "card_product_code": "hsbc_pulse_hk",
                "card_type_restriction": "credit",
                "country_code": "CN",
                "reward_detail": "满400-40",
                "start_at": "2026-04-01T00:00:00+08:00",
                "end_at": "2026-04-30T23:59:59+08:00",
                "created_by": "admin_matcher",
            }
        )
        self.activity_service.review_activity(activity.id, {"reviewed_by": "reviewer", "is_valid": True})
        self.activity_service.publish_activity(activity.id, "ops")

        matched = self._request("GET", f"/api/account/activity-matches?user_id={user_id}")
        self.assertEqual(200, matched["status"])
        self.assertEqual(1, matched["body"]["total"])
        self.assertEqual(activity.id, matched["body"]["items"][0]["activity"]["id"])
        self.assertEqual("汇丰 Pulse 满 400 减 40", matched["body"]["items"][0]["activity"]["title"])

        notified = self._request(
            "POST",
            "/api/account/activity-matches/notify",
            {"user_id": user_id},
        )
        self.assertEqual(200, notified["status"])
        self.assertTrue(notified["body"]["sent"])
        self.assertEqual(1, notified["body"]["matched_total"])
        self.assertEqual("754520135@qq.com", notified["body"]["recipient_email"])

        self.assertEqual(1, len(self.email_sender.activity_messages))
        email_payload = self.email_sender.activity_messages[0]
        self.assertEqual("754520135@qq.com", email_payload["email"])
        self.assertIn("汇丰 Pulse 满 400 减 40", email_payload["text"])
        self.assertIn("满400-40", email_payload["text"])
        self.assertIn("香港汇丰 pulse", email_payload["text"])

        email_log = self.repository.connection.execute(
            """
            SELECT scene, recipient_email, status, subject
            FROM email_send_logs
            WHERE recipient_email = ?
            ORDER BY id DESC
            LIMIT 1
            """,
            ("754520135@qq.com",),
        ).fetchone()
        self.assertIsNotNone(email_log)
        self.assertEqual("activity_match", email_log["scene"])
        self.assertEqual("sent", email_log["status"])
        self.assertIn("命中 1 个可参与活动", email_log["subject"])

    def test_register_rejects_duplicate_active_email_and_allows_company_domain(self) -> None:
        first = self._request("POST", "/api/auth/register/request-code", {"email": "user@company-example.com"})
        self.assertEqual("user@company-example.com", first["body"]["email"])

        self._request(
            "POST",
            "/api/auth/register/verify",
            {"email": "user@company-example.com", "code": "111111"},
        )

        duplicate = self._request(
            "POST",
            "/api/auth/register/request-code",
            {"email": "user@company-example.com"},
            expected_status=409,
        )
        self.assertEqual("EMAIL_ALREADY_REGISTERED", duplicate["body"]["error_code"])

    def test_request_id_is_returned_and_can_be_propagated(self) -> None:
        requested = self.client.post(
            "/api/auth/register/request-code",
            json={"email": "trace@example.com"},
            headers={"X-Request-Id": "req_test_123"},
        )
        self.assertEqual(200, requested.status_code)
        self.assertEqual("req_test_123", requested.headers["X-Request-Id"])

        auto_generated = self.client.post(
            "/api/auth/register/request-code",
            json={"email": "trace2@example.com"},
        )
        self.assertEqual(200, auto_generated.status_code)
        self.assertTrue(auto_generated.headers["X-Request-Id"].startswith("req_"))

    def _register_and_activate(self, email: str, code: str) -> dict:
        self._request("POST", "/api/auth/register/request-code", {"email": email})
        verified = self._request(
            "POST",
            "/api/auth/register/verify",
            {"email": email.lower(), "code": code},
        )
        return verified["body"]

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

    def _request(self, method: str, path: str, payload: dict | None = None, expected_status: int = 200) -> dict:
        if method == "GET":
            response = self.client.get(path)
        elif method == "POST":
            response = self.client.post(path, json=payload)
        elif method == "PATCH":
            response = self.client.patch(path, json=payload)
        elif method == "DELETE":
            response = self.client.request("DELETE", path, json=payload)
        else:
            raise AssertionError(f"unsupported method {method}")
        body = response.json()
        self.assertEqual(expected_status, response.status_code, body)
        return {"status": response.status_code, "body": body}
