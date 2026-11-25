"""
Frontend response contract regression tests.

These tests assert the exact JSON response shape that frontend JS reads
to compose UI notification text (via setMessage / fetchJson in admin-common.js).

For each form submission, we verify:
  - HTTP status code drives response.ok (2xx = true, 4xx/5xx = false)
  - Success body has the fields JS interpolates into the success message
  - Failure body has {"error": "..."} (read as response.error in JS)
  - Fields like "suggestion" and "error_code" are present where JS uses them

JS pattern (admin-common.js):
    const response = await fetchJson(url, options);
    // response.ok    = HTTP 2xx
    // response.error = data.error
    // response.data  = the full parsed JSON body
"""

from __future__ import annotations

import unittest

from fastapi.testclient import TestClient

from app.account_support import FakeEmailSender, InMemoryVerificationCodeStore
from app.admin_service import AdminService
from app.auth_service import AuthService
from app.auth_support import FakeMagicLinkEmailSender, MagicLinkEmailSendResult, MagicLinkEmailSender
from app.http_app import create_app
from app.models import UpdateAccountCommand
from app.service import AccountService, ActivityService, UserCardService
from app.sqlite_repository import create_sqlite_repository
from tests.catalog_fixtures import seed_test_card_catalog


class _Base(unittest.TestCase):
    """Shared setup/teardown and helpers for all contract test classes."""

    def setUp(self) -> None:
        self.repository = create_sqlite_repository()
        seed_test_card_catalog(self.repository)
        self.email_sender = FakeEmailSender()
        self.code_store = InMemoryVerificationCodeStore()
        self.account_service = AccountService(self.repository, self.code_store, self.email_sender)
        self.user_card_service = UserCardService(self.repository, account_service=self.account_service)
        self.magic_link_sender = FakeMagicLinkEmailSender()
        self.auth_service = AuthService(self.repository, self.repository, self.magic_link_sender)
        self.admin_service = AdminService(self.repository, self.repository, self.repository)
        self.admin_service.create_admin("admin@example.com", "AdminPass123!")
        self.client = TestClient(
            create_app(
                ActivityService(self.repository),
                self.user_card_service,
                self.account_service,
                auth_service=self.auth_service,
                admin_service=self.admin_service,
            )
        )

    def tearDown(self) -> None:
        self.client.close()
        self.repository.connection.close()

    def _admin_login(self) -> None:
        resp = self.client.post(
            "/api/admin/auth/login",
            json={"email": "admin@example.com", "password": "AdminPass123!"},
        )
        self.assertEqual(200, resp.status_code)

    def _register_and_activate(self, email: str) -> str:
        """Register + activate an account; return user_uid."""
        self.client.post("/api/auth/register/request-code", json={"email": email})
        code = self.email_sender.messages[-1]["code"]
        resp = self.client.post(
            "/api/auth/register/verify",
            json={"email": email, "code": code},
        )
        self.assertEqual(200, resp.status_code, resp.json())
        return resp.json()["user_uid"]

    def _last_code(self) -> str:
        """Return the most recent verification code sent via FakeEmailSender."""
        return self.email_sender.messages[-1]["code"]


_ACTIVITY_PAYLOAD = {
    "title": "春季消费返现",
    "summary": "周末消费返现 10%",
    "content": "绑定卡后报名",
    "source_url": "https://example.com/a",
    "source_type": "bank_app",
    "event_type_code": "cashback",
    "issuer_bank_code": "hsbc_cn",
    "issuer_bank_name": "汇丰中国",
    "card_network_code": "visa",
    "card_network_name": "Visa",
    "activity_type": "bank",
    "start_at": "2026-04-01T00:00:00+08:00",
    "end_at": "2026-04-30T23:59:59+08:00",
    "created_by": "tester",
}


class FailingMagicLinkEmailSender(MagicLinkEmailSender):
    def send_magic_link(self, email: str, magic_link: str, redirect_to: str | None) -> MagicLinkEmailSendResult:
        from app.account_support import EmailDeliveryError

        raise EmailDeliveryError("resend magic link send failed: 401")


class RegisterJsResponseContractTest(_Base):
    """
    register.js form handlers:
      handleRequestRegisterCode  → POST /api/auth/register/request-code
      handleVerifyRegisterCode   → POST /api/auth/register/verify
      handleMagicLinkRequest     → POST /api/auth/email-link/request
    """

    # ── request-code ───────────────────────────────────────────────────────────

    def test_request_code_success_body_has_email_for_ui(self) -> None:
        # JS reads: response.data.email → shown in register-target-email span
        resp = self.client.post(
            "/api/auth/register/request-code",
            json={"email": "user@example.com"},
        )
        self.assertEqual(200, resp.status_code)  # response.ok = true
        body = resp.json()
        self.assertIn("email", body)             # JS: response.data.email
        self.assertIn("status_label", body)      # JS: response.data.status_label
        self.assertNotIn("error", body)          # no error on success

    def test_request_code_typo_domain_returns_error_and_suggestion(self) -> None:
        # JS: `${response.error || "发送验证码失败"}${suggestion}` where
        #      suggestion = response.data?.suggestion ? `，建议：${...}` : ""
        resp = self.client.post(
            "/api/auth/register/request-code",
            json={"email": "user@gamil.com"},
        )
        self.assertGreaterEqual(resp.status_code, 400)  # response.ok = false
        body = resp.json()
        self.assertIn("error", body)            # response.error — shown in UI
        self.assertIn("error_code", body)
        self.assertIn("suggestion", body)       # appended: "，建议：gmail.com"
        self.assertEqual("EMAIL_DOMAIN_TYPO", body["error_code"])
        self.assertEqual("gmail.com", body["suggestion"])

    def test_request_code_already_registered_returns_error_code(self) -> None:
        # Second request for same already-active account → DuplicateAccountError
        self.client.post("/api/auth/register/request-code", json={"email": "x@example.com"})
        code = self._last_code()
        self.client.post("/api/auth/register/verify", json={"email": "x@example.com", "code": code})

        resp = self.client.post(
            "/api/auth/register/request-code",
            json={"email": "x@example.com"},
        )
        self.assertGreaterEqual(resp.status_code, 400)
        body = resp.json()
        self.assertIn("error", body)
        self.assertIn("error_code", body)
        self.assertEqual("EMAIL_ALREADY_REGISTERED", body["error_code"])

    # ── verify ─────────────────────────────────────────────────────────────────

    def test_verify_success_body_drives_success_stage(self) -> None:
        # JS shows "注册成功，已激活账户" and calls showRegisterStage("success")
        # Body must have user_uid + status_label for persistAccountContext.
        self.client.post("/api/auth/register/request-code", json={"email": "v@example.com"})
        code = self._last_code()
        resp = self.client.post(
            "/api/auth/register/verify",
            json={"email": "v@example.com", "code": code},
        )
        self.assertEqual(200, resp.status_code)
        body = resp.json()
        self.assertIn("user_uid", body)        # stored in localStorage
        self.assertIn("status_label", body)
        self.assertEqual("active", body["status_label"])
        self.assertNotIn("error", body)

    def test_verify_wrong_code_returns_error_field(self) -> None:
        # JS: setMessage("register-verify-message", response.error || "注册确认失败", true)
        self.client.post("/api/auth/register/request-code", json={"email": "w@example.com"})
        resp = self.client.post(
            "/api/auth/register/verify",
            json={"email": "w@example.com", "code": "000000"},
        )
        self.assertGreaterEqual(resp.status_code, 400)
        body = resp.json()
        self.assertIn("error", body)           # drives the error message
        self.assertIn("error_code", body)

    # ── magic-link ─────────────────────────────────────────────────────────────

    def test_magic_link_success_is_2xx(self) -> None:
        # JS shows "登录链接已发送，请去邮箱点击" when response.ok
        resp = self.client.post(
            "/api/auth/email-link/request",
            json={"email": "ml@example.com", "redirect_to": "/account"},
        )
        self.assertEqual(200, resp.status_code)  # response.ok = true
        self.assertNotIn("error", resp.json())

    def test_magic_link_invalid_email_returns_error(self) -> None:
        # JS: setMessage("magic-link-request-message", response.error || "发送登录链接失败", true)
        resp = self.client.post(
            "/api/auth/email-link/request",
            json={"email": "not-an-email", "redirect_to": "/account"},
        )
        self.assertGreaterEqual(resp.status_code, 400)
        self.assertIn("error", resp.json())

    def test_magic_link_delivery_failure_returns_error_field(self) -> None:
        repository = create_sqlite_repository()
        seed_test_card_catalog(repository)
        email_sender = FakeEmailSender()
        account_service = AccountService(repository, InMemoryVerificationCodeStore(), email_sender)
        auth_service = AuthService(repository, repository, FailingMagicLinkEmailSender())
        client = TestClient(
            create_app(
                ActivityService(repository),
                UserCardService(repository, account_service=account_service),
                account_service,
                auth_service=auth_service,
            )
        )
        try:
            resp = client.post(
                "/api/auth/email-link/request",
                json={"email": "ml@example.com", "redirect_to": "/account"},
            )
            self.assertEqual(502, resp.status_code)
            body = resp.json()
            self.assertIn("error", body)
            self.assertEqual("EMAIL_SEND_FAILED", body["error_code"])
        finally:
            client.close()
            repository.connection.close()


class AccountJsResponseContractTest(_Base):
    """
    account.js form handlers — all API calls that drive setMessage() calls.
    """

    def setUp(self) -> None:
        super().setUp()
        self.user_uid = self._register_and_activate("acct@example.com")

    def _create_card(self) -> dict:
        response = self.client.post(
            "/api/user/cards",
            json={
                "user_id": self.user_uid,
                "issuer_bank_code": "cmb_cn",
                "country_code": "CN",
                "region_code": "SH",
                "card_network_code": "visa",
                "card_product_code": "cmb_classic",
                "card_type_code": "credit",
                "alias": "旧卡名",
            },
        )
        self.assertEqual(201, response.status_code, response.json())
        return response.json()

    # ── loadProfile ────────────────────────────────────────────────────────────

    def test_profile_success_has_email_and_status(self) -> None:
        # JS: setMessage("account-profile-message", "账户资料已更新") on response.ok
        # Body feeds renderAccountProfile() which reads email, status_label, push_email_enabled
        resp = self.client.get(f"/api/account/profile?user_id={self.user_uid}")
        self.assertEqual(200, resp.status_code)
        body = resp.json()
        self.assertIn("email", body)
        self.assertIn("status_label", body)
        self.assertIn("push_email_enabled", body)
        self.assertIn("activity_submission_permission", body)
        self.assertEqual("submit_only", body["activity_submission_permission"])
        self.assertNotIn("error", body)

    def test_profile_missing_user_returns_error(self) -> None:
        # JS: setMessage("account-profile-message", response.error || "加载资料失败", true)
        resp = self.client.get("/api/account/profile?user_id=no-such-uid")
        self.assertGreaterEqual(resp.status_code, 400)
        self.assertIn("error", resp.json())

    # ── handleUpdateCard + handleDeleteCard ───────────────────────────────────

    def test_update_card_success_returns_id_for_success_message(self) -> None:
        card = self._create_card()
        resp = self.client.put(
            f"/api/user/cards/{card['id']}",
            json={
                "user_id": self.user_uid,
                "alias": "新卡名",
                "region_code": "BJ",
                "card_network_code": "visa",
                "card_level_code": "platinum",
            },
        )
        self.assertEqual(200, resp.status_code)
        body = resp.json()
        self.assertIn("id", body)
        self.assertEqual(card["id"], body["id"])
        self.assertEqual("新卡名", body["alias"])
        self.assertEqual("BJ", body["region_code"])
        self.assertNotIn("error", body)

    def test_update_card_validation_failure_returns_error(self) -> None:
        card = self._create_card()
        resp = self.client.put(
            f"/api/user/cards/{card['id']}",
            json={
                "user_id": self.user_uid,
                "card_network_code": "unionpay",
                "card_level_code": "world",
            },
        )
        self.assertGreaterEqual(resp.status_code, 400)
        self.assertIn("error", resp.json())

    def test_delete_card_success_returns_id_for_success_message(self) -> None:
        card = self._create_card()
        resp = self.client.request(
            "DELETE",
            f"/api/user/cards/{card['id']}",
            json={"user_id": self.user_uid},
        )
        self.assertEqual(200, resp.status_code)
        body = resp.json()
        self.assertIn("id", body)
        self.assertEqual(card["id"], body["id"])
        self.assertEqual(1, body["is_deleted"])
        self.assertNotIn("error", body)

    def test_delete_card_wrong_user_returns_error(self) -> None:
        card = self._create_card()
        other_user_uid = self._register_and_activate("acct-other@example.com")
        resp = self.client.request(
            "DELETE",
            f"/api/user/cards/{card['id']}",
            json={"user_id": other_user_uid},
        )
        self.assertGreaterEqual(resp.status_code, 400)
        self.assertIn("error", resp.json())

    # ── handleRequestEmailChange ───────────────────────────────────────────────

    def test_request_email_change_success_is_2xx(self) -> None:
        # JS: setMessage("request-email-change-message", "验证码已发送到新邮箱")
        resp = self.client.post(
            "/api/account/email/request-change",
            json={"user_id": self.user_uid, "new_email": "new@example.com"},
        )
        self.assertEqual(200, resp.status_code)
        self.assertNotIn("error", resp.json())

    def test_request_email_change_typo_returns_error_and_suggestion(self) -> None:
        # JS: `${response.error || "发送验证码失败"}${suggestion}` — suggestion appended
        resp = self.client.post(
            "/api/account/email/request-change",
            json={"user_id": self.user_uid, "new_email": "new@gamil.com"},
        )
        self.assertGreaterEqual(resp.status_code, 400)
        body = resp.json()
        self.assertIn("error", body)
        self.assertIn("suggestion", body)      # JS: response.data?.suggestion

    # ── handleConfirmEmailChange ───────────────────────────────────────────────

    def test_confirm_email_change_success_has_updated_email(self) -> None:
        # JS: setMessage("confirm-email-change-message", "邮箱修改成功")
        # Body feeds renderAccountProfile() — email field must reflect new address
        self.client.post(
            "/api/account/email/request-change",
            json={"user_id": self.user_uid, "new_email": "new@example.com"},
        )
        code = self._last_code()
        resp = self.client.post(
            "/api/account/email/confirm-change",
            json={"user_id": self.user_uid, "new_email": "new@example.com", "code": code},
        )
        self.assertEqual(200, resp.status_code)
        body = resp.json()
        self.assertIn("email", body)
        self.assertEqual("new@example.com", body["email"])
        self.assertNotIn("error", body)

    def test_confirm_email_change_wrong_code_returns_error(self) -> None:
        # JS: setMessage("confirm-email-change-message", response.error || "确认改邮箱失败", true)
        self.client.post(
            "/api/account/email/request-change",
            json={"user_id": self.user_uid, "new_email": "new2@example.com"},
        )
        resp = self.client.post(
            "/api/account/email/confirm-change",
            json={"user_id": self.user_uid, "new_email": "new2@example.com", "code": "000000"},
        )
        self.assertGreaterEqual(resp.status_code, 400)
        self.assertIn("error", resp.json())

    # ── handleUpdatePushPreference ─────────────────────────────────────────────

    def test_push_preference_success_is_2xx(self) -> None:
        # JS: setMessage("push-preference-message", "通知设置已保存")
        resp = self.client.patch(
            "/api/account/push-preferences",
            json={"user_id": self.user_uid, "push_email_enabled": True, "push_min_value_amount": 5},
        )
        self.assertEqual(200, resp.status_code)
        body = resp.json()
        self.assertIn("push_email_enabled", body)
        self.assertIn("push_min_value_amount", body)
        self.assertNotIn("error", body)

    def test_push_preference_missing_user_returns_error(self) -> None:
        # JS: setMessage("push-preference-message", response.error || "保存通知设置失败", true)
        resp = self.client.patch(
            "/api/account/push-preferences",
            json={"user_id": "ghost", "push_email_enabled": False},
        )
        self.assertGreaterEqual(resp.status_code, 400)
        self.assertIn("error", resp.json())

    # ── handleCloseAccount ─────────────────────────────────────────────────────

    def test_close_account_success_returns_updated_status(self) -> None:
        # JS: setMessage("reactivate-message", "账户已关闭")
        # Body feeds renderAccountProfile() — status_label must reflect closure
        resp = self.client.post("/api/account/close", json={"user_id": self.user_uid})
        self.assertEqual(200, resp.status_code)
        body = resp.json()
        self.assertIn("status_label", body)
        self.assertEqual("closed", body["status_label"])
        self.assertNotIn("error", body)

    def test_close_account_missing_user_returns_error(self) -> None:
        resp = self.client.post("/api/account/close", json={"user_id": "ghost"})
        self.assertGreaterEqual(resp.status_code, 400)
        self.assertIn("error", resp.json())

    # ── handleRequestReactivate + handleVerifyReactivate ───────────────────────

    def test_reactivate_flow_success_messages(self) -> None:
        # JS: "激活验证码已发送" then "账户已重新激活"
        self.client.post("/api/account/close", json={"user_id": self.user_uid})

        req = self.client.post("/api/account/reactivate/request-code", json={"user_id": self.user_uid})
        self.assertEqual(200, req.status_code)
        self.assertNotIn("error", req.json())

        code = self._last_code()
        verify = self.client.post(
            "/api/account/reactivate/verify",
            json={"user_id": self.user_uid, "code": code},
        )
        self.assertEqual(200, verify.status_code)
        body = verify.json()
        self.assertIn("status_label", body)
        self.assertEqual("active", body["status_label"])
        self.assertNotIn("error", body)

    def test_reactivate_wrong_code_returns_error(self) -> None:
        # JS: setMessage("reactivate-message", response.error || "激活账户失败", true)
        self.client.post("/api/account/close", json={"user_id": self.user_uid})
        self.client.post("/api/account/reactivate/request-code", json={"user_id": self.user_uid})
        resp = self.client.post(
            "/api/account/reactivate/verify",
            json={"user_id": self.user_uid, "code": "000000"},
        )
        self.assertGreaterEqual(resp.status_code, 400)
        self.assertIn("error", resp.json())

    # ── handleRequestDelete + handleDeleteAccount ──────────────────────────────

    def test_delete_flow_success_messages(self) -> None:
        # JS: "注销验证码已发送" then "账户已注销"
        req = self.client.post("/api/account/delete/request-code", json={"user_id": self.user_uid})
        self.assertEqual(200, req.status_code)
        self.assertNotIn("error", req.json())

        code = self._last_code()
        delete = self.client.request(
            "DELETE",
            "/api/account",
            json={"user_id": self.user_uid, "code": code},
        )
        self.assertEqual(200, delete.status_code)
        body = delete.json()
        self.assertIn("status_label", body)
        self.assertEqual("deleted", body["status_label"])
        self.assertNotIn("error", body)

    def test_delete_wrong_code_returns_error(self) -> None:
        # JS: setMessage("delete-account-message", response.error || "注销账户失败", true)
        self.client.post("/api/account/delete/request-code", json={"user_id": self.user_uid})
        resp = self.client.request(
            "DELETE",
            "/api/account",
            json={"user_id": self.user_uid, "code": "000000"},
        )
        self.assertGreaterEqual(resp.status_code, 400)
        self.assertIn("error", resp.json())


class ActivityCreateJsResponseContractTest(_Base):
    """
    activity-create.js — handleCreateActivity:
        success: setMessage("form-message", `录入成功，活动 ID: ${response.data.id}`)
        failure: setMessage("form-message", response.error || "录入失败", true)
    """

    def setUp(self) -> None:
        super().setUp()
        self._admin_login()

    def test_create_activity_success_body_has_id_for_message(self) -> None:
        # JS uses response.data.id to build: `录入成功，活动 ID: ${response.data.id}`
        resp = self.client.post("/api/admin/activities", json=_ACTIVITY_PAYLOAD)
        self.assertEqual(201, resp.status_code)   # response.ok = true
        body = resp.json()
        self.assertIn("id", body)                 # JS: response.data.id
        self.assertIsNotNone(body["id"])
        self.assertNotIn("error", body)

    def test_create_activity_missing_required_field_returns_error(self) -> None:
        # JS: setMessage("form-message", response.error || "录入失败", true)
        payload = {k: v for k, v in _ACTIVITY_PAYLOAD.items() if k != "title"}
        resp = self.client.post("/api/admin/activities", json=payload)
        self.assertGreaterEqual(resp.status_code, 400)  # response.ok = false
        body = resp.json()
        self.assertIn("error", body)             # drives error message text

    def test_create_activity_unauthenticated_returns_error(self) -> None:
        # A fresh unauthenticated client (no session cookie) gets a non-2xx response
        fresh_client = TestClient(self.client.app, cookies={})
        try:
            resp = fresh_client.post("/api/admin/activities", json=_ACTIVITY_PAYLOAD)
            self.assertGreaterEqual(resp.status_code, 400)
            self.assertIn("error", resp.json())
        finally:
            fresh_client.close()


class ActivitySubmitJsResponseContractTest(_Base):
    """
    activity-submit.js — handleSubmitActivity / loadMySubmissions:
      success: 投稿成功并返回活动 id
      failure: response.error 驱动表单消息
    """

    def setUp(self) -> None:
        super().setUp()
        self.user_uid = self._register_and_activate("submitter@example.com")

    def test_submit_activity_success_body_has_id_and_pending_status(self) -> None:
        resp = self.client.post(
            "/api/user/activities",
            json={
                "user_id": self.user_uid,
                "title": "用户投稿活动",
                "event_type_code": "cashback",
                "issuer_bank_code": "hsbc_cn",
                "card_network_code": "visa",
                "start_at": "2026-04-01T00:00:00+08:00",
                "end_at": "2026-04-30T23:59:59+08:00",
            },
        )
        self.assertEqual(201, resp.status_code)
        body = resp.json()
        self.assertIn("id", body)
        self.assertEqual(110, body["lifecycle_status"])
        self.assertEqual("pending_review", body["lifecycle_status_label"])
        self.assertEqual(self.user_uid, body["created_by"])
        self.assertNotIn("error", body)

    def test_direct_publish_user_submission_goes_online_immediately(self) -> None:
        self.repository.update_account(
            self.user_uid,
            UpdateAccountCommand(activity_submission_permission="direct_publish"),
        )
        resp = self.client.post(
            "/api/user/activities",
            json={
                "user_id": self.user_uid,
                "title": "受信任用户直发活动",
                "event_type_code": "cashback",
                "issuer_bank_code": "hsbc_cn",
                "card_network_code": "visa",
                "start_at": "2026-04-01T00:00:00+08:00",
                "end_at": "2026-04-30T23:59:59+08:00",
            },
        )
        self.assertEqual(201, resp.status_code)
        body = resp.json()
        self.assertEqual(130, body["lifecycle_status"])
        self.assertEqual("online", body["lifecycle_status_label"])
        self.assertNotIn("error", body)

    def test_submit_activity_requires_active_user(self) -> None:
        resp = self.client.post(
            "/api/user/activities",
            json={
                "user_id": "ghost",
                "title": "不应成功",
                "event_type_code": "cashback",
                "issuer_bank_code": "hsbc_cn",
                "card_network_code": "visa",
                "start_at": "2026-04-01T00:00:00+08:00",
                "end_at": "2026-04-30T23:59:59+08:00",
            },
        )
        self.assertGreaterEqual(resp.status_code, 400)
        self.assertIn("error", resp.json())

    def test_list_my_submissions_returns_created_by_self(self) -> None:
        self.client.post(
            "/api/user/activities",
            json={
                "user_id": self.user_uid,
                "title": "我的投稿",
                "event_type_code": "cashback",
                "issuer_bank_code": "hsbc_cn",
                "card_network_code": "visa",
                "start_at": "2026-04-01T00:00:00+08:00",
                "end_at": "2026-04-30T23:59:59+08:00",
            },
        )
        resp = self.client.get(f"/api/user/activities?user_id={self.user_uid}")
        self.assertEqual(200, resp.status_code)
        body = resp.json()
        self.assertEqual(1, body["total"])
        self.assertEqual(self.user_uid, body["items"][0]["created_by"])
        self.assertNotIn("error", body)


class ActivityManageJsResponseContractTest(_Base):
    """
    activity-manage.js — handleReview / handlePublish / handleOffline:
        success: response.ok → reload detail, show updated lifecycle badge
        failure: response.error → error toast
    """

    def setUp(self) -> None:
        super().setUp()
        self._admin_login()
        created = self.client.post("/api/admin/activities", json=_ACTIVITY_PAYLOAD)
        self.assertEqual(201, created.status_code, created.json())
        self.activity_id = created.json()["id"]

    def test_review_valid_success_returns_updated_lifecycle_status(self) -> None:
        # JS re-renders lifecycle badge from response.data.lifecycle_status
        resp = self.client.post(
            f"/api/admin/activities/{self.activity_id}/review",
            json={"reviewed_by": "reviewer", "review_note": "ok", "is_valid": True},
        )
        self.assertEqual(200, resp.status_code)
        body = resp.json()
        self.assertIn("lifecycle_status", body)
        self.assertIn("verification_status", body)
        self.assertNotIn("error", body)

    def test_review_invalid_success_returns_updated_lifecycle_status(self) -> None:
        resp = self.client.post(
            f"/api/admin/activities/{self.activity_id}/review",
            json={"reviewed_by": "reviewer", "review_note": "bad data", "is_valid": False},
        )
        self.assertEqual(200, resp.status_code)
        body = resp.json()
        self.assertIn("lifecycle_status", body)
        self.assertNotIn("error", body)

    def test_review_not_found_returns_error(self) -> None:
        # JS: response.error || "操作失败"
        resp = self.client.post(
            "/api/admin/activities/999999/review",
            json={"reviewed_by": "reviewer", "review_note": "ok", "is_valid": True},
        )
        self.assertEqual(404, resp.status_code)
        self.assertIn("error", resp.json())

    def test_publish_success_returns_lifecycle_status_130(self) -> None:
        # JS reads lifecycle_status 130 to update the badge
        self.client.post(
            f"/api/admin/activities/{self.activity_id}/review",
            json={"reviewed_by": "r", "review_note": "ok", "is_valid": True},
        )
        resp = self.client.post(
            f"/api/admin/activities/{self.activity_id}/publish",
            json={"operator_user_id": "ops"},
        )
        self.assertEqual(200, resp.status_code)
        body = resp.json()
        self.assertIn("lifecycle_status", body)
        self.assertEqual(130, body["lifecycle_status"])
        self.assertNotIn("error", body)

    def test_publish_invalid_state_returns_error(self) -> None:
        # Publishing a draft (not yet reviewed) is an invalid state transition
        resp = self.client.post(
            f"/api/admin/activities/{self.activity_id}/publish",
            json={"operator_user_id": "ops"},
        )
        self.assertGreaterEqual(resp.status_code, 400)
        self.assertIn("error", resp.json())

    def test_offline_success_returns_lifecycle_status_140(self) -> None:
        # JS reads lifecycle_status 140 to update the badge
        self.client.post(
            f"/api/admin/activities/{self.activity_id}/review",
            json={"reviewed_by": "r", "review_note": "ok", "is_valid": True},
        )
        self.client.post(
            f"/api/admin/activities/{self.activity_id}/publish",
            json={"operator_user_id": "ops"},
        )
        resp = self.client.post(
            f"/api/admin/activities/{self.activity_id}/offline",
            json={"operator_user_id": "ops", "reason": "名额用尽"},
        )
        self.assertEqual(200, resp.status_code)
        body = resp.json()
        self.assertIn("lifecycle_status", body)
        self.assertEqual(140, body["lifecycle_status"])
        self.assertNotIn("error", body)


class AdminAccountPermissionJsResponseContractTest(_Base):
    """
    admin account permission manage.js:
      success: 搜索到用户并可更新投稿权限
      failure: 未登录或无结果时返回 error / empty items
    """

    def setUp(self) -> None:
        super().setUp()
        self._admin_login()
        self.user_uid = self._register_and_activate("friend@example.com")

    def test_search_accounts_returns_activity_submission_permission(self) -> None:
        resp = self.client.get(f"/api/admin/accounts?keyword={self.user_uid}")
        self.assertEqual(200, resp.status_code)
        body = resp.json()
        self.assertEqual(1, body["total"])
        self.assertEqual(self.user_uid, body["items"][0]["user_uid"])
        self.assertEqual("submit_only", body["items"][0]["activity_submission_permission"])
        self.assertNotIn("error", body)

    def test_update_submission_permission_success_returns_updated_account(self) -> None:
        resp = self.client.patch(
            f"/api/admin/accounts/{self.user_uid}/activity-submission-permission",
            json={"activity_submission_permission": "direct_publish"},
        )
        self.assertEqual(200, resp.status_code)
        body = resp.json()
        self.assertEqual(self.user_uid, body["user_uid"])
        self.assertEqual("direct_publish", body["activity_submission_permission"])
        self.assertNotIn("error", body)

    def test_update_submission_permission_unauthenticated_returns_error(self) -> None:
        fresh_client = TestClient(self.client.app, cookies={})
        try:
            resp = fresh_client.patch(
                f"/api/admin/accounts/{self.user_uid}/activity-submission-permission",
                json={"activity_submission_permission": "direct_publish"},
            )
            self.assertGreaterEqual(resp.status_code, 400)
            self.assertIn("error", resp.json())
        finally:
            fresh_client.close()


class UserCardFormJsResponseContractTest(_Base):
    """
    user-card-form.js — handleSubmit (create + update):
        success: setMessage("user-card-form-message", `${action}成功，卡片 ID: ${response.data.id}`)
        failure: setMessage("user-card-form-message", response.error || "保存失败", true)
    """

    def setUp(self) -> None:
        super().setUp()
        self.user_uid = self._register_and_activate("card@example.com")

    def test_create_card_success_body_has_id_for_message(self) -> None:
        # JS: `保存成功，卡片 ID: ${response.data.id}`
        resp = self.client.post(
            "/api/user/cards",
            json={
                "user_id": self.user_uid,
                "issuer_bank_code": "hsbc_cn",
                "card_network_code": "visa",
                "card_product_code": "hsbc_travel_cn",
                "card_type_code": "credit",
            },
        )
        self.assertEqual(201, resp.status_code)   # response.ok = true
        body = resp.json()
        self.assertIn("id", body)                 # JS: response.data.id
        self.assertIsNotNone(body["id"])
        self.assertNotIn("error", body)

    def test_create_card_missing_bank_returns_error(self) -> None:
        # JS: setMessage("user-card-form-message", response.error || "保存失败", true)
        resp = self.client.post(
            "/api/user/cards",
            json={"user_id": self.user_uid, "card_network_code": "visa"},
        )
        self.assertGreaterEqual(resp.status_code, 400)
        self.assertIn("error", resp.json())

    def test_update_card_success_body_has_id_for_message(self) -> None:
        # JS: `更新成功，卡片 ID: ${response.data.id}`
        created = self.client.post(
            "/api/user/cards",
            json={
                "user_id": self.user_uid,
                "issuer_bank_code": "hsbc_cn",
                "card_network_code": "visa",
                "card_product_code": "hsbc_travel_cn",
                "card_type_code": "credit",
            },
        )
        self.assertEqual(201, created.status_code, created.json())
        card_id = created.json()["id"]

        resp = self.client.put(
            f"/api/user/cards/{card_id}",
            json={"user_id": self.user_uid, "alias": "我的 Visa"},
        )
        self.assertEqual(200, resp.status_code)
        body = resp.json()
        self.assertIn("id", body)
        self.assertEqual(card_id, body["id"])
        self.assertNotIn("error", body)

    def test_update_nonexistent_card_returns_error(self) -> None:
        # JS: setMessage("user-card-form-message", response.error || "保存失败", true)
        resp = self.client.put(
            "/api/user/cards/999999",
            json={"user_id": self.user_uid, "alias": "x"},
        )
        self.assertGreaterEqual(resp.status_code, 400)
        self.assertIn("error", resp.json())
