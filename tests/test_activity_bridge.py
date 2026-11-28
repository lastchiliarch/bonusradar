"""旧表发布/上下架 -> 新表双写桥（迁移期）。"""

from __future__ import annotations

import time
import unittest

from app.activity_bridge import is_bridge_row
from tests.support import HarnessTestCase

NOW = int(time.time())


def imported_row(doc_id: int = 1, **kw) -> dict:
    base = {
        "id": doc_id,
        "group_id": f"g{doc_id}",
        "title": "运营导入的活动",
        "status": 1,
        "merchants": ["ALL"],
        "countries": ["CN"],
        "regions": ["ALL"],
        "issue_regions": ["ALL"],
        "merchant_regions": ["ALL"],
        "banks": ["CCB"],
        "networks": ["ALL"],
        "card_types": ["CREDIT"],
        "product_ids": ["CCB_PLATINUM"],
        "min_level_weight": 0,
        "threshold_amount": 1000,
        "discount_amount": 50,
        "frequency": "monthly",
        "max_times": 1,
        "start_time": NOW - 86_400,
        "end_time": NOW + 30 * 86_400,
        "raw_json": {"description": "运营导入"},
    }
    base.update(kw)
    return base


class LegacyActivityBridgeTest(HarnessTestCase):
    def test_publish_bridges_with_same_id_and_mapped_fields(self) -> None:
        online = self.h.create_online_activity()
        row = self.h.repository.get_activity_row(online.id, only_online=False)
        self.assertIsNotNone(row)
        self.assertTrue(is_bridge_row(row))
        self.assertEqual(online.title, row["title"])
        self.assertEqual(online.id, row["id"])
        # 卡/银行/国家从旧字段映射，大小写与匹配引擎一致
        self.assertEqual(["HSBC_HK_PULSE"], row["product_ids"])
        self.assertEqual(["HSBC_HK"], row["banks"])
        self.assertEqual(["HK"], row["countries"])
        # 旧表没有可信地区码：一律放宽，避免误过滤
        self.assertEqual(["ALL"], row["regions"])
        self.assertEqual(["ALL"], row["issue_regions"])

    def test_public_page_serves_the_bridged_row(self) -> None:
        online = self.h.create_online_activity()
        self.assertEqual("activity", self.h.activity_service.public_activity_source())
        detail = self.h.client.get(f"/api/activities/{online.id}")
        self.assertEqual(200, detail.status_code)
        body = detail.json()
        self.assertEqual(online.id, body["id"])
        self.assertEqual(online.title, body["title"])
        self.assertEqual(online.summary, body["summary"])
        self.assertFalse(body["has_full_access"])

    def test_offline_hides_bridged_row(self) -> None:
        online = self.h.create_online_activity()
        self.h.activity_service.offline_activity(online.id, "ops", "ended")
        row = self.h.repository.get_activity_row(online.id, only_online=False)
        self.assertEqual(0, int(row["status"]))
        self.assertEqual(0, self.h.client.get("/api/activities").json()["total"])
        self.assertEqual(404, self.h.client.get(f"/api/activities/{online.id}").status_code)

    def test_delete_hides_bridged_row(self) -> None:
        online = self.h.create_online_activity()
        self.h.activity_service.delete_activity(online.id, "ops", "duplicate")
        self.assertEqual(404, self.h.client.get(f"/api/activities/{online.id}").status_code)

    def test_bridge_never_clobbers_imported_row(self) -> None:
        """两套 id 空间可能撞号：已导入的行不允许被旧活动覆盖。"""
        self.h.activity_service.import_activity_rows([imported_row(1)])
        online = self.h.create_online_activity()
        self.assertEqual(1, online.id)
        row = self.h.repository.get_activity_row(1, only_online=False)
        self.assertEqual("运营导入的活动", row["title"])
        self.assertFalse(is_bridge_row(row))

    def test_backfill_restores_missing_rows(self) -> None:
        online = self.h.create_online_activity()
        self.h.repository.activity_rows.clear()
        result = self.h.activity_service.backfill_legacy_activity_rows()
        self.assertEqual(1, result["synced"])
        self.assertIsNotNone(self.h.repository.get_activity_row(online.id))

    def test_backfill_dry_run_does_not_write(self) -> None:
        self.h.create_online_activity()
        self.h.repository.activity_rows.clear()
        result = self.h.activity_service.backfill_legacy_activity_rows(dry_run=True)
        self.assertEqual(1, result["synced"])
        self.assertEqual(0, self.h.repository.count_activity_rows())


if __name__ == "__main__":
    unittest.main()
