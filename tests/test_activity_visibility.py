from __future__ import annotations

import time
import unittest

from fastapi.testclient import TestClient

from app.http_app import create_app
from tests.support import HarnessTestCase

HIDDEN_BODY = {"error": "activity not found", "error_code": "ACTIVITY_NOT_FOUND"}
NOW = int(time.time())


def activity_row(status: int = 1, **kw) -> dict:
    base = {
        "id": 1,
        "group_id": "g1",
        "title": "建行满1000减50",
        "status": status,
        "merchants": ["ALL"],
        "countries": ["CN"],
        "regions": ["ALL"],
        "issue_regions": ["ALL"],
        "merchant_regions": ["ALL"],
        "banks": ["ccb_cn"],
        "networks": ["UNIONPAY"],
        "card_types": ["CREDIT"],
        "product_ids": ["ccb_platinum"],
        "min_level_weight": 40,
        "threshold_amount": 1000,
        "discount_amount": 50,
        "frequency": "monthly",
        "max_times": 1,
        "start_time": NOW - 86_400,
        "end_time": NOW + 30 * 86_400,
        "raw_json": {"summary": "满 1000 减 50", "description": "细则见活动页"},
    }
    base.update(kw)
    return base


class ActivityVisibilityTest(HarnessTestCase):
    """公开详情只暴露 status=1 的活动，且不允许按 id 探测。"""

    def test_online_activity_is_readable(self) -> None:
        self.h.import_activities([activity_row(1)])
        response = self.h.client.get("/api/activities/1")
        self.assertEqual(200, response.status_code)
        self.assertEqual(1, response.json()["id"])

    def test_missing_activity_is_404(self) -> None:
        response = self.h.client.get("/api/activities/999999")
        self.assertEqual(404, response.status_code)
        self.assertEqual(HIDDEN_BODY, response.json())

    def test_offline_activity_is_hidden_with_identical_body(self) -> None:
        self.h.import_activities([activity_row(0)])
        hidden = self.h.client.get("/api/activities/1")
        missing = self.h.client.get("/api/activities/999999")
        self.assertEqual(404, hidden.status_code)
        self.assertEqual(HIDDEN_BODY, hidden.json())
        self.assertEqual(missing.json(), hidden.json())

    def test_hidden_activity_detail_never_leaks_fields(self) -> None:
        self.h.import_activities([activity_row(0, raw_json={"description": "未上线的内部摘要"})])
        response = self.h.client.get("/api/activities/1")
        self.assertNotIn("未上线的内部摘要", response.text)

    def test_member_detail_exposes_card_codes_and_labels(self) -> None:
        self.h.import_activities([activity_row(1)])
        self.h.login_as("reader")
        response = self.h.client.get("/api/activities/1")
        self.assertEqual(200, response.status_code)
        payload = response.json()
        self.assertEqual(["ccb_platinum"], payload["card_codes"])
        self.assertEqual("银联", payload["card_network_label"])
        self.assertEqual("信用卡", payload["card_type_restriction_label"])
        self.assertEqual("World", payload["card_level_requirement_label"])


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
        self.h.import_activities([activity_row(0)])
        client = self._rate_limited_client(limit=3)
        statuses = [client.get("/api/activities/1").status_code for _ in range(4)]
        self.assertEqual([404, 404, 404, 429], statuses)
        blocked = client.get("/api/activities/1")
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
