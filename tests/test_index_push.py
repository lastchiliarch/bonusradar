"""新表推送：索引匹配算目标、独立去重表、幂等。"""

from __future__ import annotations

import time
import unittest

try:
    import tantivy  # noqa: F401

    HAS_TANTIVY = True
except ImportError:  # pragma: no cover
    HAS_TANTIVY = False

from tests.support import HarnessTestCase

NOW = int(time.time())


def activity_row(doc_id: int = 1, **kw) -> dict:
    base = {
        "id": doc_id,
        "group_id": f"g{doc_id}",
        "title": "建行河南满1000减50",
        "status": 1,
        "merchants": ["ALL"],
        "countries": ["CN"],
        "regions": ["41"],
        "issue_regions": ["41"],
        "merchant_regions": ["ALL"],
        "banks": ["ccb_cn"],
        "networks": ["ALL"],
        "card_types": ["CREDIT"],
        "product_ids": ["CCB_PLATINUM"],
        "min_level_weight": 0,
        "threshold_amount": 1000,
        "discount_amount": 50,
        "frequency": "monthly",
        "max_times": 1,
        "audience": "all",
        "quota_status": "fresh",
        "start_time": NOW - 86_400,
        "end_time": NOW + 30 * 86_400,
        "raw_json": {"summary": "满 1000 减 50"},
    }
    base.update(kw)
    return base


@unittest.skipUnless(HAS_TANTIVY, "tantivy 未安装")
class IndexPushTest(HarnessTestCase):
    def make_user(
        self,
        username: str = "pushuser",
        *,
        province: str = "41",
        city: str = "4101",
        email: str = "push@example.com",
        card_issue: str = "4101",
    ) -> str:
        self.h.create_account(username, email=email)
        user_id = self.h.login_as(username)
        self.h.account_service.update_push_preferences(user_id, True, None)
        self.h.client.patch(
            "/api/account/region", json={"province_code": province, "city_code": city}
        )
        self.h.user_card_service.create_user_card(
            {"user_id": user_id, "product_code": "ccb_platinum", "issue_region": card_issue}
        )
        return user_id

    def import_rows(self, rows) -> None:
        result = self.h.activity_service.import_activity_rows(rows)
        self.assertEqual([], result.rejected)

    def test_pushes_once_for_matching_activity(self) -> None:
        self.make_user()
        self.import_rows([activity_row(1)])
        first = self.h.user_card_service.dispatch_index_push_notifications()
        self.assertEqual(1, first.dispatched)
        self.assertEqual(1, len(self.h.email_sender.activity_messages))
        message = self.h.email_sender.activity_messages[0]
        self.assertIn("建行河南满1000减50", message["subject"])
        self.assertIn("月化价值约 50.0 元", message["text"])
        self.assertIn("/activities/1", message["text"])

        second = self.h.user_card_service.dispatch_index_push_notifications()
        self.assertEqual(0, second.dispatched)
        self.assertEqual(1, len(self.h.email_sender.activity_messages), "同一活动不能重复推送")

    def test_region_mismatch_is_not_pushed(self) -> None:
        self.make_user(province="32", city="3205", card_issue="3205")
        self.import_rows([activity_row(1)])  # 活动限河南
        result = self.h.user_card_service.dispatch_index_push_notifications()
        self.assertEqual(0, result.dispatched)
        self.assertEqual([], self.h.email_sender.activity_messages)

    def test_issue_region_mismatch_is_not_pushed(self) -> None:
        """人不在河南、卡也不是河南分行发的时候不能推。"""
        self.make_user(province="32", city="3205", card_issue="3205")
        self.import_rows([activity_row(1, regions=["ALL"])])  # 只限发卡地
        result = self.h.user_card_service.dispatch_index_push_notifications()
        self.assertEqual(0, result.dispatched)

    def test_min_value_threshold_is_respected(self) -> None:
        user_id = self.make_user()
        self.h.account_service.update_push_preferences(user_id, True, 500)
        self.import_rows([activity_row(1)])  # 月化 50 < 500
        result = self.h.user_card_service.dispatch_index_push_notifications()
        self.assertEqual(0, result.dispatched)
        self.assertEqual([], self.h.email_sender.activity_messages)

    def test_activity_id_filter(self) -> None:
        self.make_user()
        self.import_rows(
            [activity_row(1), activity_row(2, group_id="g2", title="另一个活动")]
        )
        result = self.h.user_card_service.dispatch_index_push_notifications(activity_id=2)
        self.assertEqual(1, result.dispatched)
        self.assertIn("另一个活动", self.h.email_sender.activity_messages[0]["subject"])

    def test_push_disabled_user_gets_nothing(self) -> None:
        self.h.create_account("nopush", email="nopush@example.com")
        user_id = self.h.login_as("nopush")
        self.h.account_service.update_push_preferences(user_id, False, None)
        self.h.client.patch(
            "/api/account/region", json={"province_code": "41", "city_code": "4101"}
        )
        self.h.user_card_service.create_user_card(
            {"user_id": user_id, "product_code": "ccb_platinum", "issue_region": "4101"}
        )
        self.import_rows([activity_row(1)])
        result = self.h.user_card_service.dispatch_index_push_notifications()
        self.assertEqual(0, result.dispatched)
        self.assertEqual([], self.h.email_sender.activity_messages)


if __name__ == "__main__":
    unittest.main()
