from __future__ import annotations

import unittest

from fastapi.testclient import TestClient

from app.http_app import create_app
from tests.support import HarnessTestCase

HIDDEN_BODY = {"error": "activity not found", "error_code": "ACTIVITY_NOT_FOUND"}


class ActivityVisibilityTest(HarnessTestCase):
    """对外详情接口只暴露已上线活动，并且不允许按 id 探测。

    - 不存在 / 待审 / 已下线 / 已删除 / 无效 一律同样的 404，响应体完全一致
    - 已登录（包括投稿人本人）也不能按 id 读非上线活动
    - 连续请求会被限流，且限流发生在可见性判断之前，不泄漏存在性
    """

    def _create_activity(self, **overrides):
        return self.h.activity_service.create_activity(self.h.create_activity_payload(**overrides))

    def _publish(self, activity):
        self.h.activity_service.review_activity(
            activity.id, {"reviewed_by": "ops", "review_note": "ok", "is_valid": True}
        )
        return self.h.activity_service.publish_activity(activity.id, "ops")

    def test_online_activity_is_readable(self) -> None:
        activity = self._publish(self._create_activity())
        response = self.h.client.get(f"/api/activities/{activity.id}")
        self.assertEqual(200, response.status_code)
        self.assertEqual(activity.id, response.json()["id"])

    def test_missing_activity_is_404(self) -> None:
        response = self.h.client.get("/api/activities/999999")
        self.assertEqual(404, response.status_code)
        self.assertEqual(HIDDEN_BODY, response.json())

    def test_pending_activity_is_hidden_with_identical_body(self) -> None:
        activity = self._create_activity()
        hidden = self.h.client.get(f"/api/activities/{activity.id}")
        missing = self.h.client.get("/api/activities/999999")
        self.assertEqual(404, hidden.status_code)
        self.assertEqual(HIDDEN_BODY, hidden.json())
        # 与"不存在"完全不可区分
        self.assertEqual(missing.json(), hidden.json())

    def test_offline_activity_is_hidden(self) -> None:
        activity = self._publish(self._create_activity())
        self.h.activity_service.offline_activity(activity.id, "ops", "结束")
        response = self.h.client.get(f"/api/activities/{activity.id}")
        self.assertEqual(404, response.status_code)
        self.assertEqual(HIDDEN_BODY, response.json())

    def test_deleted_activity_is_hidden(self) -> None:
        activity = self._publish(self._create_activity())
        self.h.activity_service.delete_activity(activity.id, "ops", "误发")
        response = self.h.client.get(f"/api/activities/{activity.id}")
        self.assertEqual(404, response.status_code)

    def test_invalid_activity_is_hidden(self) -> None:
        activity = self._create_activity()
        self.h.activity_service.review_activity(
            activity.id, {"reviewed_by": "ops", "review_note": "不实", "is_valid": False}
        )
        response = self.h.client.get(f"/api/activities/{activity.id}")
        self.assertEqual(404, response.status_code)

    def test_author_cannot_read_own_pending_activity_by_id(self) -> None:
        user_id = self.h.login_as("author")
        activity = self.h.activity_service.submit_user_activity(
            user_id, self.h.create_activity_payload(), account_service=self.h.account_service
        )
        # 登录后仍然 404
        response = self.h.client.get(f"/api/activities/{activity.id}")
        self.assertEqual(404, response.status_code)
        self.assertEqual(HIDDEN_BODY, response.json())
        # 自己的待审稿件只能通过"按会话过滤"的列表接口看到
        listing = self.h.client.get("/api/user/activities")
        self.assertEqual(200, listing.status_code)
        self.assertEqual([activity.id], [item["id"] for item in listing.json()["items"]])

    def test_hidden_activity_detail_never_leaks_fields(self) -> None:
        activity = self._create_activity(summary="未上线的内部摘要")
        response = self.h.client.get(f"/api/activities/{activity.id}")
        self.assertNotIn("未上线的内部摘要", response.text)

    def test_member_detail_exposes_card_codes_and_labels(self) -> None:
        activity = self._publish(
            self._create_activity(
                card_network_code="mastercard",
                card_type_restriction="credit",
                card_level_requirement="world",
            )
        )
        self.h.login_as("reader")
        response = self.h.client.get(f"/api/activities/{activity.id}")
        self.assertEqual(200, response.status_code)
        payload = response.json()
        self.assertEqual(["hsbc_hk_pulse"], payload["card_codes"])
        self.assertEqual("Mastercard", payload["card_network_label"])
        self.assertTrue(payload["card_type_restriction_label"])
        self.assertTrue(payload["card_level_requirement_label"])


class ActivityDetailRateLimitTest(HarnessTestCase):
    def _rate_limited_client(self, limit: int) -> TestClient:
        app = create_app(
            self.h.activity_service,
            user_card_service=self.h.user_card_service,
            account_service=self.h.account_service,
            resend_webhook_service=self.h.webhook_service,
            auth_service=self.h.auth_service,
            card_catalog_service=self.h.catalog_service,
            activity_detail_rate_limit=limit,
        )
        return TestClient(app)

    def test_repeated_probing_is_rate_limited(self) -> None:
        activity = self.h.activity_service.create_activity(self.h.create_activity_payload())
        client = self._rate_limited_client(limit=3)
        statuses = [client.get(f"/api/activities/{activity.id}").status_code for _ in range(4)]
        self.assertEqual([404, 404, 404, 429], statuses)
        blocked = client.get(f"/api/activities/{activity.id}")
        self.assertEqual(429, blocked.status_code)
        self.assertEqual("RATE_LIMITED", blocked.json()["error_code"])
        self.assertGreaterEqual(blocked.json()["retry_after_seconds"], 1)
        self.assertIn("Retry-After", blocked.headers)
        client.close()

    def test_rate_limit_applies_before_visibility_check(self) -> None:
        client = self._rate_limited_client(limit=2)
        # 连续猜不存在的 id：前两次 404，之后 429，不暴露"猜中/猜不中"的差异
        statuses = [client.get(f"/api/activities/{1000 + index}").status_code for index in range(3)]
        self.assertEqual([404, 404, 429], statuses)
        client.close()


if __name__ == "__main__":
    unittest.main()
