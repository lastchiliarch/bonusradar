from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from html.parser import HTMLParser
from uuid import uuid4
from urllib.parse import urlencode

from fastapi.testclient import TestClient

from app.account_support import FakeEmailSender, InMemoryVerificationCodeStore
from app.admin_service import AdminService
from app.auth_service import AuthService
from app.auth_support import FakeMagicLinkEmailSender
from app.http_app import create_app
from app.models import AccountStatus, CreateAccountCommand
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


class WoolActivityAcceptanceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.repository = create_sqlite_repository()
        seed_test_card_catalog(self.repository)
        self.service = ActivityService(self.repository)
        self.account_service = AccountService(
            self.repository,
            InMemoryVerificationCodeStore(),
            FakeEmailSender(),
        )
        self.user_card_service = UserCardService(self.repository, account_service=self.account_service)
        self.magic_link_sender = FakeMagicLinkEmailSender()
        self.auth_service = AuthService(self.repository, self.repository, self.magic_link_sender)
        self.admin_service = AdminService(self.repository, self.repository, self.repository)
        self.admin_service.create_admin("admin@example.com", "AdminPass123!")
        self.client = TestClient(
            create_app(
                self.service,
                self.user_card_service,
                self.account_service,
                auth_service=self.auth_service,
                admin_service=self.admin_service,
            )
        )

    def tearDown(self) -> None:
        self.client.close()
        self.repository.connection.close()

    def test_admin_activity_acceptance_flow(self) -> None:
        self._admin_login()
        health = self._request("GET", "/health")
        self.assertEqual(200, health["status"])
        self.assertEqual("ok", health["body"]["status"])

        create_payload = {
            "title": "汇丰春季消费返现",
            "summary": "周末消费返现 10%",
            "content": "绑定卡后报名即可参加",
            "source_url": "https://example.com/activity",
            "source_type": "bank_app",
            "source_note": "App 首页 banner",
            "deep_link": "hsbc://promo/2026-spring",
            "landing_page_url": "https://example.com/activity/landing",
            "event_type_code": "cashback",
            "issuer_bank_code": "hsbc_cn",
            "issuer_bank_name": "汇丰中国",
            "card_network_code": "visa",
            "card_network_name": "Visa",
            "card_product_code": "hsbc_travel_signature",
            "card_product_name": "Travel Signature",
            "card_level_requirement": "platinum",
            "card_type_restriction": "credit",
            "country_code": "CN",
            "region_code": "SH",
            "reward_detail": "单用户封顶 200 元",
            "estimated_value_amount": 200.0,
            "claim_reminder_enabled": True,
            "claim_delay_days": 45,
            "claim_release_time": "10:00",
            "claim_note": "报名后第45天上午10点可领奖，提前5分钟提醒",
            "participation_condition": "自然月消费满 3000 元",
            "participation_steps": "报名后刷卡三笔",
            "risk_tip": "名额有限",
            "value_score": 5,
            "urgency_level_code": "urgent",
            "tags": "返现,周末,汇丰",
            "start_at": "2026-04-01T00:00:00+08:00",
            "end_at": "2026-04-30T23:59:59+08:00",
            "created_by": "admin_001",
        }
        created = self._request("POST", "/api/admin/activities", create_payload)
        self.assertEqual(201, created["status"])
        activity_id = created["body"]["id"]
        self.assertEqual(110, created["body"]["lifecycle_status"])
        self.assertEqual(10, created["body"]["verification_status"])
        self.assertEqual("bank", created["body"]["activity_type"])

        db_row = self.repository.fetch_activity_row(activity_id)
        self.assertIsNotNone(db_row)
        self.assertEqual(create_payload["title"], db_row["title"])
        self.assertEqual("bank", db_row["activity_type"])
        self.assertEqual(create_payload["issuer_bank_code"], db_row["issuer_bank_code"])
        self.assertEqual(create_payload["card_network_code"], db_row["card_network_code"])
        self.assertEqual(create_payload["issuer_bank_name"], db_row["issuer_bank_name"])
        self.assertEqual(create_payload["value_score"], db_row["value_score"])
        self.assertEqual(create_payload["estimated_value_amount"], db_row["estimated_value_amount"])
        self.assertEqual(create_payload["card_type_restriction"], db_row["card_type_restriction"])
        self.assertEqual(create_payload["card_type_restriction"], db_row["card_type_constraint"])
        self.assertEqual(create_payload["card_level_requirement"], db_row["card_level_min"])
        self.assertEqual(create_payload["urgency_level_code"], db_row["urgency_level_code"])
        self.assertEqual(1, created["body"]["claim_reminder_enabled"])
        self.assertEqual(45, created["body"]["claim_delay_days"])
        self.assertEqual("10:00", created["body"]["claim_release_time"])
        self.assertEqual("2026-05-16T09:55+08:00", created["body"]["claim_notify_at"])
        self.assertEqual("2026-05-16T10:00+08:00", created["body"]["claim_starts_at"])
        self.assertEqual(create_payload["claim_note"], created["body"]["claim_note"])
        self.assertEqual(create_payload["issuer_bank_code"], db_row["issuer_entity"])
        self.assertEqual("hsbc", db_row["issuer_group"])
        self.assertEqual(create_payload["card_network_code"], db_row["card_network"])
        self.assertEqual(create_payload["card_product_code"], db_row["card_product"])
        self.assertEqual("normalized", db_row["normalization_status"])
        self.assertIsNotNone(db_row["raw_data"])
        self.assertEqual(110, db_row["lifecycle_status"])
        self.assertEqual(10, db_row["verification_status"])
        recall_keys = self.repository.connection.execute(
            "SELECT key_type, key_value FROM activity_recall_keys WHERE activity_id = ? ORDER BY key_type, key_value",
            (activity_id,),
        ).fetchall()
        self.assertTrue(recall_keys)
        recall_pairs = [(row["key_type"], row["key_value"]) for row in recall_keys]
        self.assertIn(("activity_type", "bank"), recall_pairs)
        self.assertIn(("issuer_entity", "hsbc_cn"), recall_pairs)
        self.assertIn(("issuer_group", "hsbc"), recall_pairs)
        self.assertIn(("card_network", "visa"), recall_pairs)
        self.assertIn(("card_product", "hsbc_travel_signature"), recall_pairs)
        self.assertIn(("region", "SH"), recall_pairs)
        self.assertNotIn(("country", "CN"), recall_pairs)

        updated = self._request(
            "PUT",
            f"/api/admin/activities/{activity_id}",
            {"card_network_code": "mastercard"},
        )
        self.assertEqual(200, updated["status"])
        self.assertEqual("mastercard", updated["body"]["card_network_code"])
        db_row = self.repository.fetch_activity_row(activity_id)
        self.assertEqual("mastercard", db_row["card_network_code"])

        reviewed = self._request(
            "POST",
            f"/api/admin/activities/{activity_id}/review",
            {
                "reviewed_by": "admin_reviewer",
                "review_note": "活动路径验证有效",
                "is_valid": True,
            },
        )
        self.assertEqual(200, reviewed["status"])
        self.assertEqual(120, reviewed["body"]["lifecycle_status"])
        self.assertEqual(20, reviewed["body"]["verification_status"])

        published = self._request(
            "POST",
            f"/api/admin/activities/{activity_id}/publish",
            {"operator_user_id": "admin_ops"},
        )
        self.assertEqual(200, published["status"])
        self.assertEqual(130, published["body"]["lifecycle_status"])
        db_row = self.repository.fetch_activity_row(activity_id)
        self.assertEqual(130, db_row["lifecycle_status"])
        self.assertEqual(published["body"]["updated_at"], db_row["updated_at"])

        offline = self._request(
            "POST",
            f"/api/admin/activities/{activity_id}/offline",
            {"operator_user_id": "admin_ops", "reason": "活动名额用尽"},
        )
        self.assertEqual(200, offline["status"])
        self.assertEqual(140, offline["body"]["lifecycle_status"])
        db_row = self.repository.fetch_activity_row(activity_id)
        self.assertEqual(140, db_row["lifecycle_status"])

    def test_admin_frontend_page_is_served(self) -> None:
        redirect = self.client.get("/admin/activities/new", follow_redirects=False)
        self.assertEqual(302, redirect.status_code)
        self.assertEqual("/admin/login", redirect.headers["location"])

        home_page = self._request("GET", "/")
        self.assertEqual(200, home_page["status"])
        self.assertIn("Bonusraders 首页", home_page["text"])
        self.assertIn("/cards/new", home_page["text"])
        self.assertIn("/activities", home_page["text"])
        self.assertIn("推荐下一步", home_page["text"])

        self._admin_login()
        page = self._request("GET", "/admin")
        self.assertEqual(200, page["status"])
        self.assertIn("管理导航", page["text"])
        self.assertIn("用户卡管理", page["text"])
        self.assertIn('id="admin-quick-links"', page["text"])
        self.assertIn("快捷入口", page["text"])
        self.assertIn("用户投稿权限", page["text"])
        self.assertIn("/admin/activities/new", page["text"])
        self.assertIn("/admin/activities/manage", page["text"])
        self.assertIn("/admin/accounts/manage", page["text"])
        self.assertIn("/admin/card-catalog/manage", page["text"])
        self.assertIn("/admin/user-cards/new", page["text"])
        self.assertIn("/admin/user-cards/manage", page["text"])
        self.assertIn("/admin/user-cards/detail", page["text"])
        self.assertIn("/register", page["text"])
        self.assertIn("/account", page["text"])

        activity_create_page = self._request("GET", "/admin/activities/new")
        self.assertEqual(200, activity_create_page["status"])
        self.assertIn("新增活动", activity_create_page["text"])
        self.assertIn('id="activity-form"', activity_create_page["text"])
        self.assertIn('id="activity-type-select"', activity_create_page["text"])
        self.assertIn('id="event-type-select"', activity_create_page["text"])
        self.assertIn('name="issuer_bank_code"', activity_create_page["text"])
        self.assertIn('id="activity-network-select"', activity_create_page["text"])
        self.assertIn('name="card_product_code"', activity_create_page["text"])
        self.assertNotIn('id="activity-bank-select"', activity_create_page["text"])
        self.assertNotIn('id="activity-product-select"', activity_create_page["text"])
        self.assertIn("活动适用国家", activity_create_page["text"])

        card_catalog_page = self._request("GET", "/admin/card-catalog/manage")
        self.assertEqual(200, card_catalog_page["status"])
        self.assertIn("卡字典管理", card_catalog_page["text"])
        self.assertIn('id="card-issuer-form"', card_catalog_page["text"])
        self.assertIn('id="card-product-form"', card_catalog_page["text"])
        self.assertIn('id="card-alias-form"', card_catalog_page["text"])
        self.assertIn('id="card-candidate-list"', card_catalog_page["text"])
        self.assertIn('/static/card-catalog-manage.js?v=20260410a', card_catalog_page["text"])
        self.assertIn("活动适用地区", activity_create_page["text"])
        self.assertNotIn("卡产品名称", activity_create_page["text"])
        self.assertIn('name="estimated_value_amount"', activity_create_page["text"])
        self.assertIn('id="claim-reminder-enabled-input"', activity_create_page["text"])
        self.assertIn('id="claim-reminder-fields"', activity_create_page["text"])

        activity_manage_page = self._request("GET", "/admin/activities/manage")
        self.assertEqual(200, activity_manage_page["status"])
        self.assertIn("筛选与状态操作", activity_manage_page["text"])
        self.assertIn('id="filter-form"', activity_manage_page["text"])

        account_manage_page = self._request("GET", "/admin/accounts/manage")
        self.assertEqual(200, account_manage_page["status"])
        self.assertIn("用户投稿权限管理", account_manage_page["text"])
        self.assertIn('id="account-permission-search-form"', account_manage_page["text"])

        user_card_form_page = self._request("GET", "/admin/user-cards/new")
        self.assertEqual(200, user_card_form_page["status"])
        self.assertIn("录入用户持卡信息", user_card_form_page["text"])
        self.assertIn('id="user-card-form"', user_card_form_page["text"])
        self.assertIn('id="user-card-bank-input"', user_card_form_page["text"])
        self.assertIn('id="user-card-network-select"', user_card_form_page["text"])
        self.assertIn('id="user-card-product-input"', user_card_form_page["text"])
        self.assertNotIn("卡号后四位", user_card_form_page["text"])
        self.assertNotIn("发卡行名称", user_card_form_page["text"])
        self.assertNotIn("卡组织名称", user_card_form_page["text"])
        self.assertNotIn("卡产品名称", user_card_form_page["text"])
        self.assertNotIn("卡等级名称", user_card_form_page["text"])

        user_card_manage_page = self._request("GET", "/admin/user-cards/manage")
        self.assertEqual(200, user_card_manage_page["status"])
        self.assertIn("查看并删除用户持卡", user_card_manage_page["text"])
        self.assertIn('id="user-card-filter-form"', user_card_manage_page["text"])

        user_card_detail_page = self._request("GET", "/admin/user-cards/detail")
        self.assertEqual(200, user_card_detail_page["status"])
        self.assertIn("查看当前选中卡片", user_card_detail_page["text"])
        self.assertIn('id="user-card-detail-form"', user_card_detail_page["text"])
        self.assertNotIn("卡号后四位", user_card_detail_page["text"])

        common_asset = self._request("GET", "/static/admin-common.js")
        self.assertEqual(200, common_asset["status"])
        self.assertIn("fetchJson", common_asset["text"])
        self.assertIn("normalizeBasicPayload", common_asset["text"])
        self.assertIn("applyActivityDraft", common_asset["text"])
        self.assertIn("loadUserCardMetadata", common_asset["text"])
        self.assertIn("levels_by_network", common_asset["text"])

        activity_create_asset = self._request("GET", "/static/activity-create.js")
        self.assertEqual(200, activity_create_asset["status"])
        self.assertIn("handleCreateActivity", activity_create_asset["text"])
        self.assertIn("loadUserCardMetadata", activity_create_asset["text"])
        self.assertIn("syncNetworkDerivedFields", activity_create_asset["text"])
        self.assertIn("fillLevelOptions", activity_create_asset["text"])
        self.assertIn("handleQuickFill", activity_create_asset["text"])
        self.assertNotIn("syncProductOptions", activity_create_asset["text"])
        self.assertNotIn("syncBankDerivedFields", activity_create_asset["text"])

        activity_manage_asset = self._request("GET", "/static/activity-manage.js")
        self.assertEqual(200, activity_manage_asset["status"])
        self.assertIn("loadActivities", activity_manage_asset["text"])
        self.assertIn("handleReview", activity_manage_asset["text"])

        account_manage_asset = self._request("GET", "/static/account-permission-manage.js")
        self.assertEqual(200, account_manage_asset["status"])
        self.assertIn("loadAccounts", account_manage_asset["text"])
        self.assertIn("updatePermission", account_manage_asset["text"])

        user_card_form_asset = self._request("GET", "/static/user-card-form.js")
        self.assertEqual(200, user_card_form_asset["status"])
        self.assertIn("loadCardForEdit", user_card_form_asset["text"])
        self.assertIn("/api/user/cards/", user_card_form_asset["text"])
        self.assertIn("user-card-network-select", user_card_form_asset["text"])
        self.assertIn("fillLevelOptions", user_card_form_asset["text"])
        self.assertNotIn("handleBankChange", user_card_form_asset["text"])

        user_card_manage_asset = self._request("GET", "/static/user-card-manage.js")
        self.assertEqual(200, user_card_manage_asset["status"])
        self.assertIn("loadUserCards", user_card_manage_asset["text"])
        self.assertIn("查看详情", user_card_manage_asset["text"])
        self.assertIn("findUserCardLevelLabel", user_card_manage_asset["text"])

        user_card_detail_asset = self._request("GET", "/static/user-card-detail.js")
        self.assertEqual(200, user_card_detail_asset["status"])
        self.assertIn("loadUserCardDetail", user_card_detail_asset["text"])
        self.assertIn("findOptionLabel", user_card_detail_asset["text"])

        style = self._request("GET", "/static/admin.css")
        self.assertEqual(200, style["status"])
        self.assertIn(".top-nav", style["text"])
        self.assertIn(".top-nav-mark", style["text"])
        self.assertIn(".top-nav-links a.active", style["text"])
        self.assertIn(".single-page-shell", style["text"])
        self.assertIn(".quick-link-grid", style["text"])
        self.assertIn(".quick-link-card", style["text"])

        metadata = self._request("GET", "/api/meta/activity-options")
        self.assertEqual(200, metadata["status"])
        self.assertTrue(metadata["body"]["activity_types"])
        self.assertTrue(metadata["body"]["event_types"])
        self.assertTrue(metadata["body"]["urgency_levels"])
        self.assertEqual("bank", metadata["body"]["activity_types"][0]["code"])
        self.assertEqual("cashback", metadata["body"]["event_types"][0]["code"])
        activity_level_codes = [item["code"] for item in metadata["body"]["card_levels"]]
        activity_type_codes = [item["code"] for item in metadata["body"]["card_types"]]
        self.assertIn("platinum", activity_level_codes)
        self.assertNotIn("platinum_plus", activity_level_codes)
        self.assertNotIn("unrestricted", activity_level_codes)
        self.assertIn("credit", activity_type_codes)
        self.assertNotIn("any", activity_type_codes)

        user_card_metadata = self._request("GET", "/api/meta/user-card-options")
        self.assertEqual(200, user_card_metadata["status"])
        self.assertTrue(user_card_metadata["body"]["banks"])
        self.assertTrue(user_card_metadata["body"]["networks"])
        self.assertTrue(user_card_metadata["body"]["products"])
        self.assertTrue(user_card_metadata["body"]["levels_by_network"]["unionpay"])
        self.assertNotIn(
            "world",
            [item["code"] for item in user_card_metadata["body"]["levels_by_network"]["unionpay"]],
        )

    def test_admin_create_review_publish_then_user_match_and_notify_full_flow(self) -> None:
        admin_login_page = self.client.get("/admin/login")
        self.assertEqual(200, admin_login_page.status_code)
        self.assertIn('id="admin-login-form"', admin_login_page.text)

        self._admin_login()

        admin_home = self.client.get("/admin")
        self.assertEqual(200, admin_home.status_code)
        admin_home_links = self._extract_links(admin_home.text)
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
            self.assertIn(path, admin_home_links)
            response = self.client.get(path, follow_redirects=False)
            expected_status = 200 if path.startswith("/admin") or path in {"/", "/register", "/account"} else 200
            self.assertEqual(expected_status, response.status_code)

        create_page = self.client.get("/admin/activities/new")
        self.assertEqual(200, create_page.status_code)
        create_links = self._extract_links(create_page.text)
        self.assertIn("/admin/activities/manage", create_links)
        self.assertIn("/admin/accounts/manage", create_links)
        self.assertIn("/account", create_links)

        create_payload = {
            "title": "汇丰 Pulse 满400减40 页面全链路回归",
            "summary": "管理员录入后，普通用户应能在账户页命中",
            "content": "用于串联管理员录入、审核发布、用户匹配和邮件通知。",
            "source_url": "https://example.com/hsbc-pulse-cn",
            "source_type": "bank_app",
            "event_type_code": "cashback",
            "activity_type": "bank",
            "issuer_bank_code": "hsbc_hk",
            "card_network_code": "mastercard",
            "card_product_code": "hsbc_pulse_hk",
            "card_type_restriction": "credit",
            "country_code": "CN",
            "reward_detail": "满400-40",
            "participation_condition": "香港汇丰 Pulse 刷卡参与",
            "participation_steps": "报名后消费",
            "risk_tip": "数量有限",
            "start_at": "2026-04-01T00:00:00+08:00",
            "end_at": "2026-04-30T23:59:59+08:00",
            "created_by": "admin_full_flow",
        }
        created = self.client.post("/api/admin/activities", json=create_payload)
        self.assertEqual(201, created.status_code)
        activity_id = created.json()["id"]

        manage_page = self.client.get(f"/admin/activities/manage?activity_id={activity_id}")
        self.assertEqual(200, manage_page.status_code)
        manage_links = self._extract_links(manage_page.text)
        self.assertIn("/admin/activities/new", manage_links)
        self.assertIn("/account", manage_links)

        reviewed = self.client.post(
            f"/api/admin/activities/{activity_id}/review",
            json={"reviewed_by": "admin_reviewer", "review_note": "回归通过", "is_valid": True},
        )
        self.assertEqual(200, reviewed.status_code)
        published = self.client.post(
            f"/api/admin/activities/{activity_id}/publish",
            json={"operator_user_id": "admin_ops"},
        )
        self.assertEqual(200, published.status_code)

        public_detail = self.client.get(f"/activities/{activity_id}")
        self.assertEqual(200, public_detail.status_code)
        public_links = self._extract_links(public_detail.text)
        self.assertIn("/register", public_links)
        self.assertIn("/cards/new", public_links)
        self.assertIn("/account", public_links)

        magic_requested = self.client.post(
            "/api/auth/email-link/request",
            json={"email": "754520135@qq.com", "redirect_to": f"/activities/{activity_id}"},
        )
        self.assertEqual(200, magic_requested.status_code)
        token = self.magic_link_sender.last_token()
        magic_consumed = self.client.get(f"/auth/email-link/consume?token={token}", follow_redirects=False)
        self.assertEqual(302, magic_consumed.status_code)
        self.assertEqual(f"/activities/{activity_id}", magic_consumed.headers["location"])

        current_user = self.client.get("/api/auth/me")
        self.assertEqual(200, current_user.status_code)
        self.assertEqual("754520135@qq.com", current_user.json()["email"])

        cards_page = self.client.get(f"/cards/new?next=%2Factivities%2F{activity_id}")
        self.assertEqual(200, cards_page.status_code)
        cards_links = self._extract_links(cards_page.text)
        self.assertIn("/register", cards_links)
        self.assertIn("/account", cards_links)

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
        self.assertEqual(activity_id, matches.json()["items"][0]["activity"]["id"])
        self.assertEqual("汇丰 Pulse 满400减40 页面全链路回归", matches.json()["items"][0]["activity"]["title"])

        notified = self.client.post("/api/account/activity-matches/notify", json={})
        self.assertEqual(200, notified.status_code)
        self.assertTrue(notified.json()["sent"])
        self.assertEqual("754520135@qq.com", notified.json()["recipient_email"])

        # 持卡自动推送 1 封 + 手动 notify 1 封 = 2 封
        self.assertEqual(2, len(self.account_service.email_sender.activity_messages))
        # 手动 notify 的邮件是最后一封，内容包含活动标题和卡片别名
        email_payload = self.account_service.email_sender.activity_messages[-1]
        self.assertIn("汇丰 Pulse 满400减40 页面全链路回归", email_payload["text"])
        self.assertIn("香港汇丰 pulse", email_payload["text"])

        account_page = self.client.get("/account")
        self.assertEqual(200, account_page.status_code)
        account_links = self._extract_links(account_page.text)
        self.assertIn("/cards/new", account_links)
        self.assertIn("/activities", account_links)

    def test_list_activities_supports_filters_and_pagination(self) -> None:
        self._admin_login()
        activity_ids = []
        for payload in (
            {
                "title": "汇丰周末返现",
                "summary": "高价值返现活动",
                "event_type_code": "cashback",
                "issuer_bank_code": "hsbc_cn",
                "card_network_code": "visa",
                "value_score": 5,
                "urgency_level_code": "urgent",
                "tags": "返现,热门",
                "start_at": "2026-04-01T00:00:00+08:00",
                "end_at": "2026-04-30T23:59:59+08:00",
                "created_by": "admin_a",
            },
            {
                "title": "招行刷卡抽奖",
                "summary": "限量抽奖",
                "event_type_code": "lottery",
                "issuer_bank_code": "cmb_cn",
                "card_network_code": "unionpay",
                "value_score": 3,
                "urgency_level_code": "flash",
                "tags": "抽奖,限量",
                "start_at": "2026-04-01T00:00:00+08:00",
                "end_at": "2026-04-30T23:59:59+08:00",
                "created_by": "admin_b",
            },
            {
                "title": "汇丰积分兑换礼遇",
                "summary": "积分加赠",
                "event_type_code": "points",
                "issuer_bank_code": "hsbc_cn",
                "card_network_code": "mastercard",
                "value_score": 4,
                "urgency_level_code": "soon",
                "tags": "积分,汇丰",
                "start_at": "2026-04-01T00:00:00+08:00",
                "end_at": "2026-04-30T23:59:59+08:00",
                "created_by": "admin_a",
            },
        ):
            created = self._request("POST", "/api/admin/activities", payload)
            activity_ids.append(created["body"]["id"])

        self._request(
            "POST",
            f"/api/admin/activities/{activity_ids[0]}/review",
            {"reviewed_by": "reviewer", "review_note": "有效", "is_valid": True},
        )
        self._request(
            "POST",
            f"/api/admin/activities/{activity_ids[0]}/publish",
            {"operator_user_id": "ops"},
        )
        self._request(
            "POST",
            f"/api/admin/activities/{activity_ids[1]}/review",
            {"reviewed_by": "reviewer", "review_note": "无效", "is_valid": False},
        )

        filtered = self._request(
            "GET",
            "/api/admin/activities?" + urlencode(
                {
                    "issuer_bank_code": "hsbc_cn",
                    "lifecycle_status": "130",
                    "verification_status": "20",
                    "page": "1",
                    "page_size": "10",
                }
            ),
        )
        self.assertEqual(200, filtered["status"])
        self.assertEqual(1, filtered["body"]["total"])
        self.assertEqual("汇丰周末返现", filtered["body"]["items"][0]["title"])

        paged = self._request(
            "GET",
            "/api/admin/activities?" + urlencode({"created_by": "admin_a", "page": "1", "page_size": "1"}),
        )
        self.assertEqual(200, paged["status"])
        self.assertEqual(2, paged["body"]["total"])
        self.assertEqual(1, len(paged["body"]["items"]))

        keyword_filtered = self._request(
            "GET",
            "/api/admin/activities?" + urlencode({"keyword": "抽奖", "page": "1", "page_size": "10"}),
        )
        self.assertEqual(200, keyword_filtered["status"])
        self.assertEqual(1, keyword_filtered["body"]["total"])
        self.assertEqual("招行刷卡抽奖", keyword_filtered["body"]["items"][0]["title"])

    def test_image_upload_and_public_detail_page(self) -> None:
        self._admin_login()
        image_bytes = b"\x89PNG\r\n\x1a\nbonus-radar-test-image"
        upload = self._multipart_request(
            "/api/admin/uploads/images",
            "file",
            f"{uuid4().hex}.png",
            "image/png",
            image_bytes,
        )
        self.assertEqual(201, upload["status"])
        self.assertIn("/api/files/", upload["body"]["image_url"])
        self.assertIn("/api/files/", upload["body"]["image_download_url"])
        self.assertEqual(hashlib.md5(image_bytes).hexdigest(), upload["body"]["md5_hex"])
        self.assertEqual(len(image_bytes), upload["body"]["size_bytes"])

        created = self._request(
            "POST",
            "/api/admin/activities",
            {
                "title": "带图片活动",
                "event_type_code": "cashback",
                "issuer_bank_code": "hsbc_cn",
                "card_network_code": "visa",
                "start_at": "2026-04-01T00:00:00+08:00",
                "end_at": "2026-04-30T23:59:59+08:00",
                "created_by": "admin_001",
                "image_url": upload["body"]["image_url"],
                "image_asset_id": upload["body"]["image_asset_id"],
            },
        )
        activity_id = created["body"]["id"]

        detail_page = self._request("GET", f"/activities/{activity_id}")
        self.assertEqual(200, detail_page["status"])
        self.assertIn("活动详情", detail_page["text"])
        self.assertIn("登录后查看完整羊毛详情", detail_page["text"])
        self.assertIn('id="public-login-gate"', detail_page["text"])
        self.assertIn("/register", detail_page["text"])

        detail_api = self._request("GET", f"/api/activities/{activity_id}")
        self.assertEqual(200, detail_api["status"])
        self.assertEqual(upload["body"]["image_asset_id"], detail_api["body"]["image_asset_id"])
        self.assertIn("/api/files/", detail_api["body"]["image_url"])
        self.assertIn("/api/files/", detail_api["body"]["image_preview_url"])
        self.assertIn("/api/files/", detail_api["body"]["image_download_url"])

        image_asset = self._request("GET", detail_api["body"]["image_download_url"])
        self.assertEqual(200, image_asset["status"])
        self.assertEqual(image_bytes, image_asset["response"].content)
        self.assertEqual(len(image_bytes), len(image_asset["response"].content))
        self.assertEqual(hashlib.md5(image_bytes).hexdigest(), hashlib.md5(image_asset["response"].content).hexdigest())

    def test_sqlite_repository_creates_current_card_schema(self) -> None:
        with tempfile.NamedTemporaryFile(suffix=".db") as database_file:
            migrated_repository = create_sqlite_repository(database_file.name)
            try:
                migrated_service = ActivityService(migrated_repository)
                created = migrated_service.create_activity(
                    {
                        "title": "旧库迁移后的活动",
                        "event_type_code": "cashback",
                        "issuer_bank_code": "hsbc_hk",
                        "card_network_code": "mastercard",
                        "card_product_code": "hsbc_pulse_hk",
                        "card_type_restriction": "credit",
                        "country_code": "CN",
                        "start_at": "2026-04-01T00:00:00+08:00",
                        "end_at": "2026-04-30T23:59:59+08:00",
                        "created_by": "admin_migrate",
                    }
                )
                row = migrated_repository.fetch_activity_row(created.id)
                self.assertIsNotNone(row)
                self.assertEqual("bank", row["activity_type"])
                self.assertEqual("hsbc_hk", row["issuer_entity"])
                self.assertEqual("hsbc", row["issuer_group"])
                self.assertEqual("mastercard", row["card_network"])
                self.assertEqual("hsbc_pulse_hk", row["card_product"])
                migrated_columns = {
                    column[1]
                    for column in migrated_repository.connection.execute("PRAGMA table_info(wool_activities)").fetchall()
                }
                self.assertIn("activity_type", migrated_columns)
                self.assertIn("issuer_group", migrated_columns)
                self.assertIn("normalization_status", migrated_columns)
                user_card_columns = {
                    column[1]
                    for column in migrated_repository.connection.execute("PRAGMA table_info(user_cards)").fetchall()
                }
                self.assertIn("card_code", user_card_columns)
                self.assertNotIn("issuer_bank_code", user_card_columns)
                self.assertNotIn("card_product_code", user_card_columns)
                card_columns = {
                    column[1]
                    for column in migrated_repository.connection.execute("PRAGMA table_info(cards)").fetchall()
                }
                self.assertIn("issuer_code", card_columns)
                self.assertIn("country_code", card_columns)
                self.assertIn("region_code", card_columns)
                self.assertIn("card_level_code", card_columns)
                self.assertIn("card_type_code", card_columns)
            finally:
                migrated_repository.connection.close()

    def test_activity_unrestricted_card_rules_are_stored_as_null(self) -> None:
        activity = self.service.create_activity(
            {
                "title": "不限卡规则活动",
                "event_type_code": "cashback",
                "issuer_bank_code": "hsbc_cn",
                "card_network_code": "visa",
                "start_at": "2026-04-01T00:00:00+08:00",
                "end_at": "2026-04-30T23:59:59+08:00",
                "created_by": "admin_001",
            }
        )

        db_row = self.repository.fetch_activity_row(activity.id)
        self.assertIsNone(activity.card_level_requirement)
        self.assertIsNone(activity.card_type_restriction)
        self.assertIsNone(db_row["card_level_requirement"])
        self.assertIsNone(db_row["card_type_restriction"])
        self.assertIsNone(db_row["card_level_min"])
        self.assertIsNone(db_row["card_type_constraint"])
        self.assertEqual("不限卡等级", activity.to_dict()["card_level_requirement_label"])
        self.assertEqual("不限卡种", activity.to_dict()["card_type_restriction_label"])

    def test_admin_can_mark_activity_invalid(self) -> None:
        self._admin_login()
        created = self._request(
            "POST",
            "/api/admin/activities",
            {
                "title": "测试无效活动",
                "event_type_code": "lottery",
                "issuer_bank_code": "cmb_cn",
                "card_network_code": "unionpay",
                "start_at": "2026-04-01T00:00:00+08:00",
                "end_at": "2026-04-30T23:59:59+08:00",
                "created_by": "admin_001",
            },
        )
        activity_id = created["body"]["id"]
        reviewed = self._request(
            "POST",
            f"/api/admin/activities/{activity_id}/review",
            {
                "reviewed_by": "admin_reviewer",
                "review_note": "活动链接失效",
                "is_valid": False,
            },
        )
        self.assertEqual(200, reviewed["status"])
        self.assertEqual(150, reviewed["body"]["lifecycle_status"])
        self.assertEqual(30, reviewed["body"]["verification_status"])

        publish_attempt = self._request(
            "POST",
            f"/api/admin/activities/{activity_id}/publish",
            {"operator_user_id": "admin_ops"},
            expected_status=409,
        )
        self.assertEqual(409, publish_attempt["status"])

    def test_public_activity_api_is_tiered_by_auth_state(self) -> None:
        self._admin_login()
        created = self._request(
            "POST",
            "/api/admin/activities",
            {
                "title": "游客可见的春季活动",
                "summary": "公开摘要：周末境外消费返现预告",
                "content": "完整内容：报名后通过指定深链进入活动页并完成三笔消费。",
                "source_url": "https://example.com/activity",
                "source_type": "bank_app",
                "source_note": "App 首页 banner",
                "deep_link": "hsbc://promo/detail",
                "landing_page_url": "https://example.com/landing",
                "image_url": "/uploads/demo.png",
                "event_type_code": "cashback",
                "issuer_bank_code": "hsbc_cn",
                "issuer_bank_name": "汇丰中国",
                "card_network_code": "visa",
                "card_network_name": "Visa",
                "card_product_code": "hsbc_travel_signature",
                "card_product_name": "Travel Signature",
                "card_level_requirement": "platinum",
                "card_type_restriction": "credit",
                "reward_detail": "封顶返现 200 元",
                "participation_condition": "自然月消费满 3000 元",
                "participation_steps": "报名后刷卡三笔",
                "risk_tip": "名额有限，满额即止",
                "urgency_level_code": "urgent",
                "tags": "返现,周末,汇丰",
                "start_at": "2026-04-01T00:00:00+08:00",
                "end_at": "2026-04-30T23:59:59+08:00",
                "created_by": "admin_001",
            },
        )
        activity_id = created["body"]["id"]

        anonymous = self._request("GET", f"/api/activities/{activity_id}")
        self.assertEqual(200, anonymous["status"])
        self.assertEqual("游客可见的春季活动", anonymous["body"]["title"])
        self.assertEqual("公开摘要：周末境外消费返现预告", anonymous["body"]["summary"])
        self.assertEqual("/uploads/demo.png", anonymous["body"]["image_url"])
        self.assertEqual(False, anonymous["body"]["has_full_access"])
        self.assertIsNone(anonymous["body"]["content"])
        self.assertIsNone(anonymous["body"]["deep_link"])
        self.assertIsNone(anonymous["body"]["landing_page_url"])
        self.assertIsNone(anonymous["body"]["participation_condition"])
        self.assertIsNone(anonymous["body"]["participation_steps"])
        self.assertIsNone(anonymous["body"]["risk_tip"])
        self.assertEqual("登录后查看", anonymous["body"]["card_type_restriction_label"])

        self._user_magic_login("reader@example.com")
        authed = self._request("GET", f"/api/activities/{activity_id}")
        self.assertEqual(200, authed["status"])
        self.assertEqual(True, authed["body"]["has_full_access"])
        self.assertEqual("完整内容：报名后通过指定深链进入活动页并完成三笔消费。", authed["body"]["content"])
        self.assertEqual("hsbc://promo/detail", authed["body"]["deep_link"])
        self.assertEqual("自然月消费满 3000 元", authed["body"]["participation_condition"])
        self.assertEqual("报名后刷卡三笔", authed["body"]["participation_steps"])
        self.assertEqual("名额有限，满额即止", authed["body"]["risk_tip"])

        closed = self._request("POST", "/api/account/close", {})
        self.assertEqual(200, closed["status"])
        locked = self._request("GET", f"/api/activities/{activity_id}")
        self.assertEqual(200, locked["status"])
        self.assertEqual(False, locked["body"]["has_full_access"])
        self.assertIsNone(locked["body"]["deep_link"])
        self.assertIsNone(locked["body"]["participation_condition"])

    def test_public_activity_list_only_returns_online_activities(self) -> None:
        self._admin_login()
        published = self._request(
            "POST",
            "/api/admin/activities",
            {
                "title": "公开在线活动",
                "summary": "用户侧应该能看到",
                "event_type_code": "cashback",
                "issuer_bank_code": "hsbc_cn",
                "card_network_code": "visa",
                "start_at": "2026-04-01T00:00:00+08:00",
                "end_at": "2026-04-30T23:59:59+08:00",
                "created_by": "admin_001",
            },
        )
        published_id = published["body"]["id"]
        self._request(
            "POST",
            f"/api/admin/activities/{published_id}/review",
            {"reviewed_by": "admin_reviewer", "review_note": "ok", "is_valid": True},
        )
        self._request(
            "POST",
            f"/api/admin/activities/{published_id}/publish",
            {"operator_user_id": "admin_ops"},
        )

        hidden = self._request(
            "POST",
            "/api/admin/activities",
            {
                "title": "草稿活动",
                "summary": "用户侧不应看到",
                "event_type_code": "cashback",
                "issuer_bank_code": "cmb_cn",
                "card_network_code": "mastercard",
                "start_at": "2026-04-01T00:00:00+08:00",
                "end_at": "2026-04-30T23:59:59+08:00",
                "created_by": "admin_001",
            },
        )
        self.assertEqual(201, hidden["status"])

        listing = self._request("GET", "/api/activities")
        self.assertEqual(200, listing["status"])
        self.assertEqual(1, listing["body"]["total"])
        self.assertEqual(published_id, listing["body"]["items"][0]["id"])
        self.assertEqual("公开在线活动", listing["body"]["items"][0]["title"])
        self.assertEqual(False, listing["body"]["items"][0]["has_full_access"])
        self.assertEqual("bank", listing["body"]["items"][0]["activity_type"])

    def test_admin_can_create_non_bank_activity_type(self) -> None:
        self._admin_login()
        created = self._request(
            "POST",
            "/api/admin/activities",
            {
                "title": "酒店会员双倍积分",
                "activity_type": "hotel",
                "event_type_code": "points",
                "issuer_bank_code": "marriott",
                "card_network_code": "visa",
                "start_at": "2026-04-01T00:00:00+08:00",
                "end_at": "2026-04-30T23:59:59+08:00",
                "created_by": "admin_001",
            },
        )
        self.assertEqual(201, created["status"])
        self.assertEqual("hotel", created["body"]["activity_type"])
        db_row = self.repository.fetch_activity_row(created["body"]["id"])
        self.assertEqual("hotel", db_row["activity_type"])

    def test_admin_card_catalog_aliases_drive_user_card_and_activity_matching(self) -> None:
        account = self.repository.create_account(
            CreateAccountCommand(
                user_uid="catalog_user",
                email="catalog-match@example.com",
                email_verified=1,
                status=int(AccountStatus.ACTIVE),
                push_email_enabled=1,
                push_min_value_amount=None,
                activity_submission_permission="submit_only",
                pending_email=None,
                pending_email_verified=0,
            )
        )
        self._admin_login()

        invalid_alias = self._request(
            "POST",
            "/api/admin/card-catalog/aliases",
            {"target_type": "issuer", "target_code": "missing_issuer", "alias_text": "不存在银行"},
            expected_status=400,
        )
        self.assertEqual("issuer target_code does not exist", invalid_alias["body"]["error"])

        issuer = self._request(
            "POST",
            "/api/admin/card-catalog/issuers",
            {"code": "digital_hk", "display_name": "数码银行香港", "region_code": "HK"},
            expected_status=201,
        )
        self.assertEqual("digital_hk", issuer["body"]["code"])
        product = self._request(
            "POST",
            "/api/admin/card-catalog/products",
            {
                "code": "digital_premium",
                "issuer_code": "digital_hk",
                "display_name": "数码 Premium 信用卡",
                "network_code": "visa",
            },
            expected_status=201,
        )
        self.assertEqual("digital_premium", product["body"]["code"])
        self._request(
            "POST",
            "/api/admin/card-catalog/aliases",
            {"target_type": "issuer", "target_code": "digital_hk", "alias_text": "数码银行"},
            expected_status=201,
        )
        self._request(
            "POST",
            "/api/admin/card-catalog/aliases",
            {"target_type": "product", "target_code": "digital_premium", "alias_text": "数码 Premium"},
            expected_status=201,
        )

        metadata = self._request("GET", "/api/admin/card-catalog", expected_status=200)
        self.assertIn("digital_hk", [item["code"] for item in metadata["body"]["banks"]])
        self.assertIn("digital_premium", [item["code"] for item in metadata["body"]["products"]])

        self.client.cookies.clear()
        card = self._request(
            "POST",
            "/api/user/cards",
            {
                "user_id": account.user_uid,
                "issuer_bank_code": "数码银行",
                "region_code": "HK",
                "card_network_code": "Visa",
                "card_product_code": "数码 Premium",
                "card_type_code": "credit",
                "card_level_code": "signature",
                "alias": "我的数码卡",
            },
            expected_status=201,
        )
        self.assertEqual("digital_hk", card["body"]["issuer_bank_code"])
        self.assertEqual("数码 Premium", card["body"]["card_product_code"])

        activity = self.service.create_activity(
            {
                "title": "数码 Premium 周末返现",
                "event_type_code": "cashback",
                "issuer_bank_code": "数码银行",
                "card_network_code": "Visa",
                "card_product_code": "数码 Premium",
                "card_type_restriction": "credit",
                "region_code": "HK",
                "start_at": "2026-04-01T00:00:00+08:00",
                "end_at": "2026-04-30T23:59:59+08:00",
                "created_by": "admin_catalog",
            }
        )
        self.assertEqual("digital_hk", activity.issuer_bank_code)
        self.assertEqual("digital_premium", activity.card_product_code)
        self.service.review_activity(activity.id, {"reviewed_by": "reviewer", "is_valid": True})
        self.service.publish_activity(activity.id, "ops")

        matched = self._request("GET", f"/api/account/activity-matches?user_id={account.user_uid}", expected_status=200)
        self.assertEqual(1, matched["body"]["total"])
        self.assertEqual("数码 Premium 周末返现", matched["body"]["items"][0]["activity"]["title"])

    def test_admin_resolves_card_catalog_candidates_into_aliases(self) -> None:
        account = self.repository.create_account(
            CreateAccountCommand(
                user_uid="candidate_user",
                email="candidate-match@example.com",
                email_verified=1,
                status=int(AccountStatus.ACTIVE),
                push_email_enabled=1,
                push_min_value_amount=None,
                activity_submission_permission="submit_only",
                pending_email=None,
                pending_email_verified=0,
            )
        )

        self._request(
            "POST",
            "/api/user/cards",
            {
                "user_id": account.user_uid,
                "issuer_bank_code": "未来银行",
                "region_code": "HK",
                "card_network_code": "Visa",
                "card_product_code": "未来神卡",
                "card_type_code": "credit",
                "card_level_code": "signature",
                "alias": "候选卡",
            },
            expected_status=201,
        )
        self.service.create_activity(
            {
                "title": "未来神卡返现",
                "event_type_code": "cashback",
                "issuer_bank_code": "未来银行",
                "card_network_code": "Visa",
                "card_product_code": "未来神卡",
                "card_type_restriction": "credit",
                "region_code": "HK",
                "start_at": "2026-04-01T00:00:00+08:00",
                "end_at": "2026-04-30T23:59:59+08:00",
                "created_by": "candidate_source",
            }
        )

        self._admin_login()
        candidates = self._request("GET", "/api/admin/card-catalog/candidates", expected_status=200)
        pending = candidates["body"]["items"]
        issuer_candidate = next(item for item in pending if item["target_type"] == "issuer" and item["input_text"] == "未来银行")
        product_candidate = next(item for item in pending if item["target_type"] == "product" and item["input_text"] == "未来神卡")
        self.assertEqual("pending", issuer_candidate["status"])
        self.assertEqual(2, issuer_candidate["occurrence_count"])
        self.assertEqual(2, product_candidate["occurrence_count"])

        self._request(
            "POST",
            "/api/admin/card-catalog/issuers",
            {"code": "future_hk", "display_name": "未来银行香港", "region_code": "HK"},
            expected_status=201,
        )
        self._request(
            "POST",
            "/api/admin/card-catalog/products",
            {
                "code": "future_signature",
                "issuer_code": "future_hk",
                "display_name": "未来神卡 Signature",
                "network_code": "visa",
            },
            expected_status=201,
        )
        resolved_issuer = self._request(
            "POST",
            f"/api/admin/card-catalog/candidates/{issuer_candidate['id']}/resolve",
            {"target_code": "future_hk"},
            expected_status=200,
        )
        resolved_product = self._request(
            "POST",
            f"/api/admin/card-catalog/candidates/{product_candidate['id']}/resolve",
            {"target_code": "future_signature"},
            expected_status=200,
        )
        self.assertEqual("resolved", resolved_issuer["body"]["candidate"]["status"])
        self.assertEqual("未来银行", resolved_issuer["body"]["alias"]["alias_text"])
        self.assertEqual("future_hk", resolved_issuer["body"]["alias"]["target_code"])
        self.assertEqual("resolved", resolved_product["body"]["candidate"]["status"])

        resolved_list = self._request(
            "GET",
            "/api/admin/card-catalog/candidates?status=resolved",
            expected_status=200,
        )
        self.assertIn(issuer_candidate["id"], [item["id"] for item in resolved_list["body"]["items"]])

        ignored = self._request(
            "POST",
            f"/api/admin/card-catalog/candidates/{issuer_candidate['id']}/ignore",
            {"reason": "already handled"},
            expected_status=400,
        )
        self.assertEqual("candidate is not pending", ignored["body"]["error"])

        self.client.cookies.clear()
        normalized_card = self._request(
            "POST",
            "/api/user/cards",
            {
                "user_id": account.user_uid,
                "issuer_bank_code": "未来银行",
                "region_code": "HK",
                "card_network_code": "Visa",
                "card_product_code": "未来神卡",
                "card_type_code": "credit",
                "card_level_code": "signature",
                "alias": "未来标准卡",
            },
            expected_status=201,
        )
        self.assertEqual("future_hk", normalized_card["body"]["issuer_bank_code"])
        self.assertEqual("未来神卡", normalized_card["body"]["card_product_code"])

        activity = self.service.create_activity(
            {
                "title": "未来标准活动",
                "event_type_code": "cashback",
                "issuer_bank_code": "未来银行",
                "card_network_code": "Visa",
                "card_product_code": "未来神卡",
                "card_type_restriction": "credit",
                "region_code": "HK",
                "start_at": "2026-04-01T00:00:00+08:00",
                "end_at": "2026-04-30T23:59:59+08:00",
                "created_by": "candidate_resolved",
            }
        )
        self.assertEqual("future_hk", activity.issuer_bank_code)
        self.assertEqual("future_signature", activity.card_product_code)
        self.service.review_activity(activity.id, {"reviewed_by": "reviewer", "is_valid": True})
        self.service.publish_activity(activity.id, "ops")

        matched = self._request("GET", f"/api/account/activity-matches?user_id={account.user_uid}", expected_status=200)
        self.assertGreaterEqual(matched["body"]["total"], 1)
        self.assertIn("未来标准活动", [item["activity"]["title"] for item in matched["body"]["items"]])

    def _request(
        self,
        method: str,
        path: str,
        payload: dict | None = None,
        expected_status: int | None = None,
    ) -> dict:
        response = self.client.request(method, path, json=payload)
        status = response.status_code
        raw_text = response.text
        content_type = response.headers.get("Content-Type", "")
        if "application/json" in content_type:
            body = json.loads(raw_text)
        else:
            body = None
        if expected_status is not None:
            self.assertEqual(expected_status, status)
        return {"status": status, "body": body, "text": raw_text, "response": response}

    def _multipart_request(
        self,
        path: str,
        field_name: str,
        filename: str,
        content_type: str,
        file_content: bytes,
    ) -> dict:
        response = self.client.post(
            path,
            files={field_name: (filename, file_content, content_type)},
        )
        return {
            "status": response.status_code,
            "body": response.json(),
        }

    def _admin_login(self) -> None:
        response = self.client.post(
            "/api/admin/auth/login",
            json={"email": "admin@example.com", "password": "AdminPass123!"},
        )
        self.assertEqual(200, response.status_code)

    def _user_magic_login(self, email: str) -> None:
        requested = self.client.post("/api/auth/email-link/request", json={"email": email, "redirect_to": "/account"})
        self.assertEqual(200, requested.status_code)
        token = self.magic_link_sender.last_token()
        consumed = self.client.get(f"/auth/email-link/consume?token={token}", follow_redirects=False)
        self.assertEqual(302, consumed.status_code)

    def _extract_links(self, html: str) -> list[str]:
        parser = LinkCollector()
        parser.feed(html)
        return parser.links


class PushDispatchAcceptanceTest(unittest.TestCase):
    """
    活动推送发送流程验收测试。

    覆盖场景：
    - 正常推送路径：持有匹配卡的用户收到邮件
    - 区域不匹配的 ineligible match 不推送
    - 推送关闭的用户被跳过
    - 重复推送幂等（UNIQUE 约束保证不重发）
    - 全量推送（不指定 activity_id）
    - 离线活动不推送
    - 邮件内容断言：主题和正文包含活动标题和卡片信息
    - 数据库记录正确写入
    - 多用户场景：只有 eligible 用户被推送
    - admin 鉴权校验
    """

    def setUp(self) -> None:
        self.email_sender = FakeEmailSender()
        self.repository = create_sqlite_repository()
        seed_test_card_catalog(self.repository)
        self.service = ActivityService(self.repository)
        self.account_service = AccountService(
            self.repository,
            InMemoryVerificationCodeStore(),
            self.email_sender,
        )
        self.user_card_service = UserCardService(
            self.repository, account_service=self.account_service, activity_repository=self.repository
        )
        self.magic_link_sender = FakeMagicLinkEmailSender()
        self.auth_service = AuthService(self.repository, self.repository, self.magic_link_sender)
        self.admin_service = AdminService(self.repository, self.repository, self.repository)
        self.admin_service.create_admin("admin@example.com", "AdminPass123!")
        self.client = TestClient(
            create_app(
                self.service,
                self.user_card_service,
                self.account_service,
                auth_service=self.auth_service,
                admin_service=self.admin_service,
            )
        )

    def tearDown(self) -> None:
        self.client.close()
        self.repository.connection.close()

    # ── helpers ──────────────────────────────────────────────────────────────

    def _admin_login(self) -> None:
        res = self.client.post(
            "/api/admin/auth/login",
            json={"email": "admin@example.com", "password": "AdminPass123!"},
        )
        self.assertEqual(200, res.status_code)

    def _create_activity(self, *, title: str, issuer_bank_code: str, card_network_code: str,
                         card_product_code: str, country_code: str | None = None,
                         region_code: str | None = None,
                         estimated_value_amount: float | None = 50.0) -> int:
        """Create an activity in PENDING_REVIEW state and return its id."""
        payload: dict = {
            "title": title,
            "event_type_code": "cashback",
            "issuer_bank_code": issuer_bank_code,
            "card_network_code": card_network_code,
            "card_product_code": card_product_code,
            "card_type_restriction": "credit",
            "reward_detail": "返现50元",
            "estimated_value_amount": estimated_value_amount,
            "start_at": "2026-04-01T00:00:00+08:00",
            "end_at": "2026-04-30T23:59:59+08:00",
            "created_by": "admin_001",
        }
        if country_code:
            payload["country_code"] = country_code
        if region_code:
            payload["region_code"] = region_code
        created = self.client.post("/api/admin/activities", json=payload)
        self.assertEqual(201, created.status_code)
        return created.json()["id"]

    def _publish_activity(self, activity_id: int) -> None:
        self.client.post(
            f"/api/admin/activities/{activity_id}/review",
            json={"reviewed_by": "reviewer", "review_note": "ok", "is_valid": True},
        )
        self.client.post(
            f"/api/admin/activities/{activity_id}/publish",
            json={"operator_user_id": "ops"},
        )

    def _register_with_card(self, email: str, *, issuer_bank_code: str, card_network_code: str,
                            card_product_code: str, region_code: str, alias: str = "测试卡") -> None:
        """Register a new user via magic-link and add one user card."""
        req = self.client.post("/api/auth/email-link/request", json={"email": email, "redirect_to": "/account"})
        self.assertEqual(200, req.status_code)
        token = self.magic_link_sender.last_token()
        consumed = self.client.get(f"/auth/email-link/consume?token={token}", follow_redirects=False)
        self.assertEqual(302, consumed.status_code)
        self.client.post(
            "/api/user/cards",
            json={
                "issuer_bank_code": issuer_bank_code,
                "card_network_code": card_network_code,
                "card_product_code": card_product_code,
                "region_code": region_code,
                "card_type_code": "credit",
                "alias": alias,
            },
        )

    def _login_user(self, email: str) -> dict:
        req = self.client.post("/api/auth/email-link/request", json={"email": email, "redirect_to": "/account"})
        self.assertEqual(200, req.status_code)
        token = self.magic_link_sender.last_token()
        consumed = self.client.get(f"/auth/email-link/consume?token={token}", follow_redirects=False)
        self.assertEqual(302, consumed.status_code)
        profile = self.client.get("/api/account/profile")
        self.assertEqual(200, profile.status_code)
        return profile.json()

    def _dispatch(self, activity_id: int | None = None) -> dict:
        body = {}
        if activity_id is not None:
            body["activity_id"] = activity_id
        res = self.client.post("/api/admin/push-notifications/dispatch", json=body)
        self.assertEqual(200, res.status_code)
        return res.json()

    # ── tests ─────────────────────────────────────────────────────────────────

    def test_eligible_match_receives_push_email(self) -> None:
        """HK Pulse 卡持有人命中在线活动 → 持卡时立即自动推送；再次 dispatch 幂等返回 0。"""
        self._admin_login()
        activity_id = self._create_activity(
            title="汇丰 Pulse 满400减40",
            issuer_bank_code="hsbc_hk",
            card_network_code="unionpay",
            card_product_code="hsbc_pulse_hk",
            country_code="CN",
        )
        self._publish_activity(activity_id)

        before = len(self.email_sender.activity_messages)
        # 持卡动作本身触发自动推送
        self._register_with_card(
            "pulse_user@example.com",
            issuer_bank_code="hsbc_hk",
            card_network_code="unionpay",
            card_product_code="hsbc_pulse_hk",
            region_code="HK",
            alias="香港汇丰 Pulse",
        )
        self.assertEqual(before + 1, len(self.email_sender.activity_messages))

        # 手动再次 dispatch → 0（幂等）
        self._admin_login()
        result = self._dispatch(activity_id)
        self.assertEqual(0, result["dispatched"])
        self.assertEqual(0, result["failed"])
        self.assertEqual(before + 1, len(self.email_sender.activity_messages))

    def test_ineligible_match_not_pushed(self) -> None:
        """活动要求大陆地区（region=CN），持有 HK 地区卡（region=HK）的用户不在推送名单中。"""
        self._admin_login()
        # Activity: explicitly region=CN
        activity_id = self._create_activity(
            title="大陆专属活动",
            issuer_bank_code="hsbc_hk",
            card_network_code="unionpay",
            card_product_code="hsbc_pulse_hk",
            country_code="CN",
            region_code="CN",
        )
        self._publish_activity(activity_id)
        # Card: region=HK → region_required constraint fails → eligible=0
        self._register_with_card(
            "hk_user@example.com",
            issuer_bank_code="hsbc_hk",
            card_network_code="unionpay",
            card_product_code="hsbc_pulse_hk",
            region_code="HK",
        )

        # Match should exist but be ineligible
        matches = self.client.get("/api/account/activity-matches")
        self.assertEqual(0, sum(1 for m in matches.json()["items"] if m["activity"]["id"] == activity_id),
                         "ineligible match must not appear in the eligible list")

        self._admin_login()
        result = self._dispatch(activity_id)

        self.assertEqual(0, result["dispatched"])
        self.assertEqual(0, result["skipped"])
        self.assertEqual(0, result["failed"])
        self.assertEqual(0, len(self.email_sender.activity_messages))

    def test_push_disabled_user_is_not_targeted(self) -> None:
        """关闭推送后再持卡：持卡时 push_email_enabled=0，不触发自动推送，手动 dispatch 也跳过。"""
        self._admin_login()
        activity_id = self._create_activity(
            title="推送关闭测试活动",
            issuer_bank_code="hsbc_hk",
            card_network_code="unionpay",
            card_product_code="hsbc_pulse_hk",
            country_code="CN",
        )
        self._publish_activity(activity_id)

        # 用户注册（只登录，暂不持卡）
        req = self.client.post("/api/auth/email-link/request", json={"email": "nopush@example.com", "redirect_to": "/account"})
        self.assertEqual(200, req.status_code)
        token = self.magic_link_sender.last_token()
        self.client.get(f"/auth/email-link/consume?token={token}", follow_redirects=False)

        # 先关闭推送，再持卡
        self.client.patch("/api/account/push-preferences", json={"push_email_enabled": False})
        before = len(self.email_sender.activity_messages)
        self.client.post("/api/user/cards", json={
            "issuer_bank_code": "hsbc_hk",
            "card_network_code": "unionpay",
            "card_product_code": "hsbc_pulse_hk",
            "region_code": "HK",
            "card_type_code": "credit",
            "alias": "关闭推送卡",
        })

        # 持卡时 push 已关闭 → 不触发自动推送
        self.assertEqual(before, len(self.email_sender.activity_messages))

        # 手动 dispatch 也应跳过该用户
        self._admin_login()
        result = self._dispatch(activity_id)
        self.assertEqual(0, result["dispatched"])
        self.assertEqual(0, result["skipped"])
        self.assertEqual(before, len(self.email_sender.activity_messages))

    def test_low_value_activity_is_filtered_by_user_push_threshold(self) -> None:
        self._admin_login()
        activity_id = self._create_activity(
            title="低价值活动",
            issuer_bank_code="hsbc_hk",
            card_network_code="unionpay",
            card_product_code="hsbc_pulse_hk",
            country_code="CN",
            estimated_value_amount=3.0,
        )
        self._publish_activity(activity_id)

        self._login_user("value_filter@example.com")
        preference = self.client.patch(
            "/api/account/push-preferences",
            json={"push_email_enabled": True, "push_min_value_amount": 5},
        )
        self.assertEqual(200, preference.status_code)
        self.assertEqual(5.0, preference.json()["push_min_value_amount"])

        before = len(self.email_sender.activity_messages)
        self.client.post("/api/user/cards", json={
            "issuer_bank_code": "hsbc_hk",
            "card_network_code": "unionpay",
            "card_product_code": "hsbc_pulse_hk",
            "region_code": "HK",
            "card_type_code": "credit",
            "alias": "阈值测试卡",
        })
        self.assertEqual(before, len(self.email_sender.activity_messages))

        self._admin_login()
        result = self._dispatch(activity_id)
        self.assertEqual(0, result["dispatched"])
        self.assertEqual(before, len(self.email_sender.activity_messages))

    def test_activity_at_or_above_user_push_threshold_is_pushed(self) -> None:
        self._admin_login()
        activity_id = self._create_activity(
            title="高价值活动",
            issuer_bank_code="hsbc_hk",
            card_network_code="unionpay",
            card_product_code="hsbc_pulse_hk",
            country_code="CN",
            estimated_value_amount=8.0,
        )
        self._publish_activity(activity_id)

        self._login_user("value_pass@example.com")
        preference = self.client.patch(
            "/api/account/push-preferences",
            json={"push_email_enabled": True, "push_min_value_amount": 5},
        )
        self.assertEqual(200, preference.status_code)

        before = len(self.email_sender.activity_messages)
        self.client.post("/api/user/cards", json={
            "issuer_bank_code": "hsbc_hk",
            "card_network_code": "unionpay",
            "card_product_code": "hsbc_pulse_hk",
            "region_code": "HK",
            "card_type_code": "credit",
            "alias": "高价值测试卡",
        })
        self.assertEqual(before + 1, len(self.email_sender.activity_messages))

    def test_push_is_idempotent_no_double_send(self) -> None:
        """同一 (activity_id, user_id) 只推送一次：持卡自动推送后，手动 dispatch 和再次持卡均不重发。"""
        self._admin_login()
        activity_id = self._create_activity(
            title="幂等测试活动",
            issuer_bank_code="hsbc_hk",
            card_network_code="unionpay",
            card_product_code="hsbc_pulse_hk",
            country_code="CN",
        )
        self._publish_activity(activity_id)

        before = len(self.email_sender.activity_messages)
        self._register_with_card(
            "idempotent@example.com",
            issuer_bank_code="hsbc_hk",
            card_network_code="unionpay",
            card_product_code="hsbc_pulse_hk",
            region_code="HK",
        )
        # 持卡自动触发，恰好 1 封
        self.assertEqual(before + 1, len(self.email_sender.activity_messages))

        # 手动 dispatch → 幂等，0 封新邮件
        self._admin_login()
        result = self._dispatch(activity_id)
        self.assertEqual(0, result["dispatched"])
        self.assertEqual(before + 1, len(self.email_sender.activity_messages))

    def test_push_without_activity_id_covers_all_online_activities(self) -> None:
        """持卡时自动推送覆盖所有在线活动；手动全量 dispatch 对已推送的返回 0。"""
        self._admin_login()
        id_a = self._create_activity(
            title="活动 A",
            issuer_bank_code="hsbc_hk",
            card_network_code="unionpay",
            card_product_code="hsbc_pulse_hk",
            country_code="CN",
        )
        id_b = self._create_activity(
            title="活动 B",
            issuer_bank_code="hsbc_hk",
            card_network_code="unionpay",
            card_product_code="hsbc_pulse_hk",
            country_code="CN",
        )
        self._publish_activity(id_a)
        self._publish_activity(id_b)

        before = len(self.email_sender.activity_messages)
        self._register_with_card(
            "global_user@example.com",
            issuer_bank_code="hsbc_hk",
            card_network_code="unionpay",
            card_product_code="hsbc_pulse_hk",
            region_code="HK",
        )
        # 持卡后自动推送两个在线活动
        self.assertEqual(before + 2, len(self.email_sender.activity_messages))

        # 手动全量 dispatch → 全部已推送，返回 0
        self._admin_login()
        result = self._dispatch()
        self.assertEqual(0, result["dispatched"])
        self.assertEqual(0, result["failed"])

    def test_offline_activity_is_not_pushed(self) -> None:
        """活动下线后不再推送：持卡前下线，持卡时无自动推送；手动 dispatch 也返回 0。"""
        self._admin_login()
        activity_id = self._create_activity(
            title="即将下线活动",
            issuer_bank_code="hsbc_hk",
            card_network_code="unionpay",
            card_product_code="hsbc_pulse_hk",
            country_code="CN",
        )
        self._publish_activity(activity_id)

        # 上线后立即下线，再持卡
        self.client.post(
            f"/api/admin/activities/{activity_id}/offline",
            json={"operator_user_id": "ops", "reason": "测试"},
        )
        before = len(self.email_sender.activity_messages)
        self._register_with_card(
            "offline_test@example.com",
            issuer_bank_code="hsbc_hk",
            card_network_code="unionpay",
            card_product_code="hsbc_pulse_hk",
            region_code="HK",
        )
        # 活动已下线，持卡时不触发推送
        self.assertEqual(before, len(self.email_sender.activity_messages))

        # 手动 dispatch 也返回 0
        self._admin_login()
        result = self._dispatch(activity_id)
        self.assertEqual(0, result["dispatched"])
        self.assertEqual(before, len(self.email_sender.activity_messages))

    def test_push_email_subject_and_body_content(self) -> None:
        """推送邮件的主题包含活动标题，正文包含持卡人的卡片别名。"""
        self._admin_login()
        activity_id = self._create_activity(
            title="汇丰 Pulse 满400减40",
            issuer_bank_code="hsbc_hk",
            card_network_code="unionpay",
            card_product_code="hsbc_pulse_hk",
            country_code="CN",
        )
        self._publish_activity(activity_id)
        self._register_with_card(
            "content_check@example.com",
            issuer_bank_code="hsbc_hk",
            card_network_code="unionpay",
            card_product_code="hsbc_pulse_hk",
            region_code="HK",
            alias="我的 Pulse 卡",
        )

        self._admin_login()
        self._dispatch(activity_id)

        self.assertEqual(1, len(self.email_sender.activity_messages))
        sent = self.email_sender.activity_messages[0]
        self.assertEqual("content_check@example.com", sent["email"])
        self.assertIn("汇丰 Pulse 满400减40", sent["subject"])
        self.assertIn("我的 Pulse 卡", sent["text"])
        self.assertIn("返现50元", sent["text"])

    def test_push_dispatch_writes_database_record(self) -> None:
        """持卡自动推送后，activity_push_dispatches 有记录，email_log_id 非空且 status=sent。"""
        self._admin_login()
        activity_id = self._create_activity(
            title="DB 写入测试活动",
            issuer_bank_code="hsbc_hk",
            card_network_code="unionpay",
            card_product_code="hsbc_pulse_hk",
            country_code="CN",
        )
        self._publish_activity(activity_id)
        # 持卡触发自动推送
        self._register_with_card(
            "db_record@example.com",
            issuer_bank_code="hsbc_hk",
            card_network_code="unionpay",
            card_product_code="hsbc_pulse_hk",
            region_code="HK",
        )

        rows = self.repository.connection.execute(
            "SELECT activity_id, user_id, email_log_id, sent_at FROM activity_push_dispatches WHERE activity_id = ?",
            (activity_id,),
        ).fetchall()
        self.assertEqual(1, len(rows))
        self.assertEqual(activity_id, rows[0]["activity_id"])
        self.assertIsNotNone(rows[0]["email_log_id"])
        self.assertIsNotNone(rows[0]["sent_at"])
        email_log = self.repository.connection.execute(
            "SELECT status, scene FROM email_send_logs WHERE id = ?",
            (rows[0]["email_log_id"],),
        ).fetchone()
        self.assertEqual("sent", email_log["status"])
        self.assertEqual("activity_push", email_log["scene"])

    def test_multiple_users_only_eligible_are_pushed(self) -> None:
        """多用户场景：持匹配卡的用户自动推送，不匹配的用户不推送。"""
        self._admin_login()
        activity_id = self._create_activity(
            title="多用户 Pulse 活动",
            issuer_bank_code="hsbc_hk",
            card_network_code="unionpay",
            card_product_code="hsbc_pulse_hk",
            country_code="CN",
        )
        self._publish_activity(activity_id)

        before = len(self.email_sender.activity_messages)

        # 持 Pulse 卡 → 匹配 → 自动推送
        self._register_with_card(
            "eligible_user@example.com",
            issuer_bank_code="hsbc_hk",
            card_network_code="unionpay",
            card_product_code="hsbc_pulse_hk",
            region_code="HK",
            alias="eligible 卡",
        )
        self.assertEqual(before + 1, len(self.email_sender.activity_messages))

        # 持招行卡 → 不匹配 → 不推送
        self._register_with_card(
            "other_bank@example.com",
            issuer_bank_code="cmb_cn",
            card_network_code="unionpay",
            card_product_code="cmb_classic",
            region_code="CN",
            alias="招行卡",
        )
        self.assertEqual(before + 1, len(self.email_sender.activity_messages))

        # 全量手动 dispatch → 0（已全部推送）
        self._admin_login()
        result = self._dispatch(activity_id)
        self.assertEqual(0, result["dispatched"])
        self.assertEqual("eligible_user@example.com", self.email_sender.activity_messages[before]["email"])

    def test_card_create_auto_triggers_push_for_online_activities(self) -> None:
        """用户新增持卡后自动推送：活动已在线，持卡后立即发送推送，无需上线动作。"""
        self._admin_login()
        activity_id = self._create_activity(
            title="先上线再持卡自动推送",
            issuer_bank_code="hsbc_hk",
            card_network_code="unionpay",
            card_product_code="hsbc_pulse_hk",
            country_code="CN",
        )
        self._publish_activity(activity_id)

        # 活动已在线，用户此时才注册并持卡
        before = len(self.email_sender.activity_messages)
        self._register_with_card(
            "late_register@example.com",
            issuer_bank_code="hsbc_hk",
            card_network_code="unionpay",
            card_product_code="hsbc_pulse_hk",
            region_code="HK",
            alias="晚注册 Pulse",
        )

        # 持卡动作本身触发推送，不需要任何额外操作
        self.assertEqual(before + 1, len(self.email_sender.activity_messages))
        sent = self.email_sender.activity_messages[-1]
        self.assertEqual("late_register@example.com", sent["email"])
        self.assertIn("先上线再持卡自动推送", sent["subject"])

    def test_card_update_auto_triggers_push_for_newly_matching_activities(self) -> None:
        """用户卡信息变更后自动推送：改卡之前不匹配，改卡后命中在线活动，立即推送。"""
        self._admin_login()
        activity_id = self._create_activity(
            title="Pulse 专属活动",
            issuer_bank_code="hsbc_hk",
            card_network_code="unionpay",
            card_product_code="hsbc_pulse_hk",
            country_code="CN",
        )
        self._publish_activity(activity_id)

        # 用户持的是招行卡，不匹配 → 不推送
        self._register_with_card(
            "card_update@example.com",
            issuer_bank_code="cmb_cn",
            card_network_code="unionpay",
            card_product_code="cmb_classic",
            region_code="CN",
            alias="招行卡",
        )
        before = len(self.email_sender.activity_messages)

        # 通过 API 查出卡 ID
        cards_resp = self.client.get("/api/user/cards")
        self.assertEqual(200, cards_resp.status_code)
        card_id = cards_resp.json()["items"][0]["id"]

        # 更新为 Pulse 卡，现在匹配活动
        updated = self.client.put(
            f"/api/user/cards/{card_id}",
            json={
                "issuer_bank_code": "hsbc_hk",
                "card_network_code": "unionpay",
                "card_product_code": "hsbc_pulse_hk",
                "region_code": "HK",
                "alias": "换成 Pulse",
            },
        )
        self.assertEqual(200, updated.status_code)

        # 改卡后自动触发推送
        self.assertEqual(before + 1, len(self.email_sender.activity_messages))
        sent = self.email_sender.activity_messages[-1]
        self.assertEqual("card_update@example.com", sent["email"])
        self.assertIn("Pulse 专属活动", sent["subject"])

    def test_publish_auto_triggers_push_to_eligible_users(self) -> None:
        """活动上线时自动推送：用户先有卡，管理员上线活动后，push 邮件自动发出，无需手动点击。"""
        self._admin_login()
        activity_id = self._create_activity(
            title="汇丰 Pulse 自动推送活动",
            issuer_bank_code="hsbc_hk",
            card_network_code="unionpay",
            card_product_code="hsbc_pulse_hk",
            country_code="CN",
        )
        # 用户先注册并持卡
        self._register_with_card(
            "auto_push@example.com",
            issuer_bank_code="hsbc_hk",
            card_network_code="unionpay",
            card_product_code="hsbc_pulse_hk",
            region_code="HK",
            alias="我的 Pulse",
        )

        # 核验 + 上线 → 上线时自动触发 dispatch
        self._admin_login()
        self.client.post(
            f"/api/admin/activities/{activity_id}/review",
            json={"reviewed_by": "reviewer", "review_note": "ok", "is_valid": True},
        )
        before = len(self.email_sender.activity_messages)
        published = self.client.post(
            f"/api/admin/activities/{activity_id}/publish",
            json={"operator_user_id": "ops"},
        )
        self.assertEqual(200, published.status_code)

        # 上线后立即应该已经发出推送，不需要手动点击任何按钮
        self.assertEqual(before + 1, len(self.email_sender.activity_messages))
        sent = self.email_sender.activity_messages[-1]
        self.assertEqual("auto_push@example.com", sent["email"])
        self.assertIn("汇丰 Pulse 自动推送活动", sent["subject"])
        self.assertIn("我的 Pulse", sent["text"])

        # 再次上线（或手动触发 dispatch）不会重复发送
        self._admin_login()
        result = self._dispatch(activity_id)
        self.assertEqual(0, result["dispatched"])
        self.assertEqual(before + 1, len(self.email_sender.activity_messages))

    def test_user_submission_review_auto_publishes_and_pushes(self) -> None:
        """普通用户投稿先待审核；管理员审核通过后自动转正式活动并触发推送。"""
        self._register_with_card(
            "submission_match@example.com",
            issuer_bank_code="hsbc_hk",
            card_network_code="unionpay",
            card_product_code="hsbc_pulse_hk",
            region_code="HK",
            alias="我的 Pulse",
        )

        self.client.cookies.clear()
        submitter = self._login_user("submitter_flow@example.com")
        submitted = self.client.post(
            "/api/user/activities",
            json={
                "title": "用户投稿 Pulse 满400减40",
                "event_type_code": "cashback",
                "issuer_bank_code": "hsbc_hk",
                "card_network_code": "unionpay",
                "card_product_code": "hsbc_pulse_hk",
                "card_type_restriction": "credit",
                "reward_detail": "返现50元",
                "region_code": "HK",
                "start_at": "2026-04-01T00:00:00+08:00",
                "end_at": "2026-04-30T23:59:59+08:00",
            },
        )
        self.assertEqual(201, submitted.status_code, submitted.json())
        activity_id = submitted.json()["id"]
        self.assertEqual(110, submitted.json()["lifecycle_status"])
        self.assertEqual(submitter["user_uid"], submitted.json()["created_by"])
        self.assertEqual(0, len(self.email_sender.activity_messages))

        my_submissions = self.client.get("/api/user/activities")
        self.assertEqual(200, my_submissions.status_code)
        self.assertEqual(1, my_submissions.json()["total"])
        self.assertEqual(activity_id, my_submissions.json()["items"][0]["id"])

        self.client.cookies.clear()
        self._admin_login()
        reviewed = self.client.post(
            f"/api/admin/activities/{activity_id}/review",
            json={"reviewed_by": "admin_reviewer", "review_note": "核验有效", "is_valid": True},
        )
        self.assertEqual(200, reviewed.status_code, reviewed.json())
        self.assertEqual(130, reviewed.json()["lifecycle_status"])

        activity_row = self.repository.fetch_activity_row(activity_id)
        self.assertEqual(130, activity_row["lifecycle_status"])
        self.assertEqual(1, len(self.email_sender.activity_messages))
        sent = self.email_sender.activity_messages[-1]
        self.assertEqual("submission_match@example.com", sent["email"])
        self.assertIn("用户投稿 Pulse 满400减40", sent["subject"])

    def test_admin_promotes_user_then_submission_goes_online_and_pushes_immediately(self) -> None:
        """管理员提升普通用户投稿权限后，该用户直发活动应上线并触发匹配用户邮件。"""
        self._register_with_card(
            "trusted_match@example.com",
            issuer_bank_code="hsbc_hk",
            card_network_code="unionpay",
            card_product_code="hsbc_pulse_hk",
            region_code="HK",
            alias="我的 Pulse",
        )

        self.client.cookies.clear()
        submitter = self._login_user("trusted_submitter@example.com")
        self.assertEqual("submit_only", submitter["activity_submission_permission"])

        self.client.cookies.clear()
        self._admin_login()
        promoted = self.client.patch(
            f"/api/admin/accounts/{submitter['user_uid']}/activity-submission-permission",
            json={"activity_submission_permission": "direct_publish"},
        )
        self.assertEqual(200, promoted.status_code, promoted.json())
        self.assertEqual("direct_publish", promoted.json()["activity_submission_permission"])

        self.client.cookies.clear()
        submitter = self._login_user("trusted_submitter@example.com")
        self.assertEqual("direct_publish", submitter["activity_submission_permission"])

        before = len(self.email_sender.activity_messages)
        submitted = self.client.post(
            "/api/user/activities",
            json={
                "title": "熟人直发 Pulse 活动",
                "event_type_code": "cashback",
                "issuer_bank_code": "hsbc_hk",
                "card_network_code": "unionpay",
                "card_product_code": "hsbc_pulse_hk",
                "card_type_restriction": "credit",
                "reward_detail": "返现50元",
                "region_code": "HK",
                "start_at": "2026-04-01T00:00:00+08:00",
                "end_at": "2026-04-30T23:59:59+08:00",
            },
        )
        self.assertEqual(201, submitted.status_code, submitted.json())
        self.assertEqual(submitter["user_uid"], submitted.json()["created_by"])
        self.assertEqual(130, submitted.json()["lifecycle_status"])
        activity_row = self.repository.fetch_activity_row(submitted.json()["id"])
        self.assertEqual(130, activity_row["lifecycle_status"])
        self.assertEqual(before + 1, len(self.email_sender.activity_messages))
        sent = self.email_sender.activity_messages[-1]
        self.assertEqual("trusted_match@example.com", sent["email"])
        self.assertIn("熟人直发 Pulse 活动", sent["subject"])

    def test_push_requires_admin_auth(self) -> None:
        """未登录管理员直接调用推送接口 → 401/403。"""
        self.client.cookies.clear()
        res = self.client.post("/api/admin/push-notifications/dispatch", json={})
        self.assertIn(res.status_code, (401, 403))

    def test_claim_reminder_dispatch_sends_email_five_minutes_before(self) -> None:
        self._admin_login()
        created = self.client.post(
            "/api/admin/activities",
            json={
                "title": "45天后领奖活动",
                "event_type_code": "cashback",
                "issuer_bank_code": "hsbc_hk",
                "card_network_code": "unionpay",
                "card_product_code": "hsbc_pulse_hk",
                "card_type_restriction": "credit",
                "reward_detail": "返现50元",
                "claim_reminder_enabled": True,
                "claim_delay_days": 45,
                "claim_release_time": "10:00",
                "claim_note": "报名后第45天上午10点到 App 领取",
                "region_code": "HK",
                "start_at": "2026-04-01T00:00:00+08:00",
                "end_at": "2026-04-30T23:59:59+08:00",
                "created_by": "admin_001",
            },
        )
        self.assertEqual(201, created.status_code, created.json())
        activity_id = created.json()["id"]
        self.assertEqual("2026-05-16T09:55+08:00", created.json()["claim_notify_at"])
        self.assertEqual("2026-05-16T10:00+08:00", created.json()["claim_starts_at"])
        self._publish_activity(activity_id)

        self._register_with_card(
            "claim_user@example.com",
            issuer_bank_code="hsbc_hk",
            card_network_code="unionpay",
            card_product_code="hsbc_pulse_hk",
            region_code="HK",
            alias="我的 Pulse",
        )
        before = len(self.email_sender.activity_messages)

        self._admin_login()
        reminder = self.client.post(
            "/api/admin/claim-reminders/dispatch",
            json={"activity_id": activity_id, "current_time": "2026-05-16T09:55:00+08:00"},
        )
        self.assertEqual(200, reminder.status_code, reminder.json())
        self.assertEqual(1, reminder.json()["dispatched"])
        self.assertEqual(before + 1, len(self.email_sender.activity_messages))
        sent = self.email_sender.activity_messages[-1]
        self.assertEqual("claim_user@example.com", sent["email"])
        self.assertIn("领奖提醒", sent["subject"])
        self.assertIn("45天后领奖活动", sent["subject"])
        self.assertIn("2026-05-16T10:00+08:00", sent["text"])
        self.assertIn("报名后第45天上午10点到 App 领取", sent["text"])

        duplicate = self.client.post(
            "/api/admin/claim-reminders/dispatch",
            json={"activity_id": activity_id, "current_time": "2026-05-16T09:56:00+08:00"},
        )
        self.assertEqual(200, duplicate.status_code, duplicate.json())
        self.assertEqual(0, duplicate.json()["dispatched"])
        self.assertEqual(before + 1, len(self.email_sender.activity_messages))


if __name__ == "__main__":
    unittest.main(verbosity=2)
