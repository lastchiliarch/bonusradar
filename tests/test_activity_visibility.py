from __future__ import annotations

import unittest

from fastapi.testclient import TestClient

from app.http_app import create_app
from app.models import LifecycleStatus, VerificationStatus, utc_now
from tests.support import HarnessTestCase

HIDDEN_BODY = {"error": "activity not found", "error_code": "ACTIVITY_NOT_FOUND"}


class ActivityVisibilityTest(HarnessTestCase):
    """公开详情只暴露已上线活动，且不允许按 id 探测。

    投稿/审核功能已移除；这里用仓储直接构造不同状态的历史活动，验证读取侧语义。
    """

    def _set_status(self, activity, lifecycle: LifecycleStatus, verification: VerificationStatus):
        return self.h.repository.update_status(
            activity_id=activity.id,
            lifecycle_status=int(lifecycle),
            verification_status=int(verification),
            review_note=None,
            reviewed_by=None,
            published_at=utc_now() if lifecycle == LifecycleStatus.ONLINE else None,
            offline_at=None,
            deleted_at=None,
            updated_at=utc_now(),
        )

    def test_online_activity_is_readable(self) -> None:
        activity = self.h.create_online_activity()
        response = self.h.client.get(f"/api/activities/{activity.id}")
        self.assertEqual(200, response.status_code)
        self.assertEqual(activity.id, response.json()["id"])

    def test_missing_activity_is_404(self) -> None:
        response = self.h.client.get("/api/activities/999999")
        self.assertEqual(404, response.status_code)
        self.assertEqual(HIDDEN_BODY, response.json())

    def test_pending_activity_is_hidden_with_identical_body(self) -> None:
        activity = self.h.create_activity()
        hidden = self.h.client.get(f"/api/activities/{activity.id}")
        missing = self.h.client.get("/api/activities/999999")
        self.assertEqual(404, hidden.status_code)
        self.assertEqual(HIDDEN_BODY, hidden.json())
        self.assertEqual(missing.json(), hidden.json())

    def test_offline_activity_is_hidden(self) -> None:
        activity = self.h.create_online_activity()
        self._set_status(activity, LifecycleStatus.OFFLINE, VerificationStatus.VALID)
        response = self.h.client.get(f"/api/activities/{activity.id}")
        self.assertEqual(404, response.status_code)
        self.assertEqual(HIDDEN_BODY, response.json())

    def test_deleted_activity_is_hidden(self) -> None:
        activity = self.h.create_online_activity()
        self._set_status(activity, LifecycleStatus.DELETED, VerificationStatus.VALID)
        response = self.h.client.get(f"/api/activities/{activity.id}")
        self.assertEqual(404, response.status_code)

    def test_invalid_activity_is_hidden(self) -> None:
        activity = self.h.create_activity()
        self._set_status(activity, LifecycleStatus.INVALID, VerificationStatus.INVALID)
        response = self.h.client.get(f"/api/activities/{activity.id}")
        self.assertEqual(404, response.status_code)

    def test_hidden_activity_detail_never_leaks_fields(self) -> None:
        activity = self.h.create_activity(summary="未上线的内部摘要")
        response = self.h.client.get(f"/api/activities/{activity.id}")
        self.assertNotIn("未上线的内部摘要", response.text)

    def test_member_detail_exposes_card_codes_and_labels(self) -> None:
        activity = self.h.create_online_activity(
            card_network_code="mastercard",
            card_type_restriction="credit",
            card_level_requirement="world",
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
        activity = self.h.create_activity()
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
        statuses = [client.get(f"/api/activities/{1000 + index}").status_code for index in range(3)]
        self.assertEqual([404, 404, 429], statuses)
        client.close()


if __name__ == "__main__":
    unittest.main()
