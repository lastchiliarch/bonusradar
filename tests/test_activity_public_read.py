"""公共活动页改读新 activity 表：payload 形状、过滤、公开/会员字段。"""

from __future__ import annotations

import time
import unittest

try:
    import tantivy  # noqa: F401

    HAS_TANTIVY = True
except ImportError:  # pragma: no cover
    HAS_TANTIVY = False

from app.activity_matcher import get_engine
from app.models import LifecycleStatus
from tests.support import HarnessTestCase


NOW = int(time.time())


def activity_row(doc_id: int = 1, **kw) -> dict:
    base = {
        "id": doc_id,
        "group_id": f"g{doc_id}",
        "title": "建行满1000减50",
        "status": 1,
        "merchants": ["ALL"],
        "countries": ["CN"],
        "regions": ["ALL"],
        "issue_regions": ["ALL"],
        "merchant_regions": ["ALL"],
        "banks": ["ccb_cn"],
        "networks": ["UNIONPAY"],
        "card_types": ["CREDIT"],
        "product_ids": ["ccb_platinum"],
        "min_level_weight": 30,
        "threshold_amount": 1000,
        "discount_amount": 50,
        "frequency": "monthly",
        "max_times": 1,
        "start_time": NOW - 86_400,
        "end_time": NOW + 30 * 86_400,
        "raw_json": {
            "summary": "建行信用卡满 1000 减 50",
            "content": "完整活动内容",
            "reward_detail": "立减 50 元",
            "participation_steps": "1. 报名 2. 消费",
        },
    }
    base.update(kw)
    return base


class PublicActivityReadTest(HarnessTestCase):
    def import_rows(self, rows) -> None:
        result = self.h.activity_service.import_activity_rows(rows)
        self.assertEqual([], result.rejected)

    def test_list_serves_new_table(self) -> None:
        self.import_rows([activity_row(1), activity_row(2, title="农行满500减20", banks=["abc_cn"])])
        response = self.h.client.get("/api/activities")
        self.assertEqual(200, response.status_code)
        body = response.json()
        self.assertEqual(2, body["total"])

        item = next(entry for entry in body["items"] if entry["id"] == 1)
        self.assertEqual("建行满1000减50", item["title"])
        self.assertEqual("ccb_cn", item["issuer_bank_code"])
        self.assertEqual("建设银行", item["issuer_bank_name"])
        self.assertEqual(["ccb_platinum"], item["card_codes"])
        self.assertEqual(50.0, item["estimated_value_amount"])
        self.assertEqual(LifecycleStatus.ONLINE.value, item["lifecycle_status"])
        self.assertEqual("建行信用卡满 1000 减 50", item["summary"])
        # 未登录列表与旧实现一致：完整规则一律不返回
        self.assertFalse(item["has_full_access"])
        self.assertIsNone(item["content"])
        self.assertIsNone(item["participation_steps"])

    def test_filters_keyword_bank_and_network(self) -> None:
        self.import_rows(
            [
                activity_row(1),
                activity_row(2, title="汇丰 Pulse 4.4%", banks=["hsbc_hk"], networks=["VISA"]),
            ]
        )
        by_keyword = self.h.client.get("/api/activities", params={"keyword": "汇丰"}).json()
        self.assertEqual([2], [item["id"] for item in by_keyword["items"]])

        by_bank = self.h.client.get("/api/activities", params={"issuer_bank_code": "ccb_cn"}).json()
        self.assertEqual([1], [item["id"] for item in by_bank["items"]])

        by_network = self.h.client.get("/api/activities", params={"card_network_code": "visa"}).json()
        self.assertEqual([2], [item["id"] for item in by_network["items"]])

    def test_p2_fields_are_exposed(self) -> None:
        self.import_rows(
            [
                activity_row(
                    1,
                    scenario="fuel",
                    risk_level="high",
                    stack_group="境外返现",
                    need_location_change=True,
                )
            ]
        )
        detail = self.h.client.get("/api/activities/1").json()
        self.assertEqual("fuel", detail["scenario"])
        self.assertEqual("加油/充电/缴费", detail["scenario_label"])
        # 场景是主维度，旧 event_type_label 也跟着显示成场景
        self.assertEqual("加油/充电/缴费", detail["event_type_label"])
        self.assertEqual("high", detail["risk_level"])
        self.assertEqual("高风险", detail["risk_level_label"])
        self.assertEqual("境外返现", detail["stack_group"])
        self.assertTrue(detail["need_location_change"])

        listing = self.h.client.get("/api/activities").json()["items"][0]
        self.assertTrue(listing["need_location_change"])
        self.assertEqual("fuel", listing["scenario"])

    def test_offline_row_is_not_public(self) -> None:
        self.import_rows([activity_row(1, status=0)])
        self.assertEqual(0, self.h.client.get("/api/activities").json()["total"])
        self.assertEqual(404, self.h.client.get("/api/activities/1").status_code)

    def test_detail_public_preview_vs_member(self) -> None:
        self.import_rows([activity_row(1)])
        preview = self.h.client.get("/api/activities/1")
        self.assertEqual(200, preview.status_code)
        self.assertFalse(preview.json()["has_full_access"])
        self.assertIsNone(preview.json()["reward_detail"])
        self.assertIsNone(preview.json()["content"])

        account = self.h.create_account("reader")
        self.h.login_as(account.username)
        member = self.h.client.get("/api/activities/1").json()
        self.assertTrue(member["has_full_access"])
        self.assertEqual("完整活动内容", member["content"])
        self.assertEqual("立减 50 元", member["reward_detail"])

    def test_missing_detail_is_the_same_404(self) -> None:
        self.import_rows([activity_row(1)])
        response = self.h.client.get("/api/activities/999")
        self.assertEqual(404, response.status_code)
        self.assertEqual("activity not found", response.json()["error"])

    @unittest.skipUnless(HAS_TANTIVY, "tantivy 未安装")
    def test_imported_row_id_is_openable_and_matchable(self) -> None:
        """公共详情的 id 与索引的 id 必须对上，否则切流后「查看详情」会串活动。"""
        rows = [activity_row(1)]
        self.import_rows(rows)
        account = self.h.create_account("matcher")
        user_id = self.h.login_as(account.username)
        self.h.user_card_service.create_user_card(
            {"user_id": user_id, "product_code": "ccb_platinum"}
        )
        engine = get_engine()
        engine.reload_from_db_rows(rows)
        try:
            self.assertEqual(200, self.h.client.get("/api/activities/1").status_code)
            body = self.h.client.get("/api/activity-index/matches/1").json()
            self.assertTrue(body["in_index"])
            self.assertTrue(body["matched"])
        finally:
            engine.reload_from_db_rows([])

    def test_malformed_row_is_skipped_not_500(self) -> None:
        """库里被手工改坏的行：列表跳过、详情 404，不能把公共页打成 500。"""
        self.h.repository.upsert_activity_row(
            {"id": 5, "title": "", "start_time": NOW - 60, "end_time": NOW + 60, "status": 1}
        )
        listing = self.h.client.get("/api/activities")
        self.assertEqual(200, listing.status_code)
        self.assertEqual([], listing.json()["items"])
        self.assertEqual(404, self.h.client.get("/api/activities/5").status_code)

    def test_empty_new_table_falls_back_to_legacy(self) -> None:
        """切流是整表切换：新表没数据时公共页仍读旧表，行为不变。"""
        self.assertEqual("legacy", self.h.activity_service.public_activity_source())
        online = self.h.create_online_activity()
        body = self.h.client.get("/api/activities").json()
        self.assertEqual(1, body["total"])
        self.assertEqual(online.id, body["items"][0]["id"])
        self.assertIn("summary", body["items"][0])

    def test_new_table_takes_over_completely(self) -> None:
        """新表有数据后不再混读旧表，避免两套 id 串活动。"""
        legacy = self.h.create_online_activity()
        self.import_rows([activity_row(legacy.id, title="新表活动")])
        self.assertEqual("activity", self.h.activity_service.public_activity_source())
        body = self.h.client.get("/api/activities").json()
        self.assertEqual(1, body["total"])
        self.assertEqual("新表活动", body["items"][0]["title"])


if __name__ == "__main__":
    unittest.main()
