"""旧表 -> 新表的迁移工具：一次性回填（投稿/审核/双写钩子已移除）。"""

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


class LegacyActivityBackfillTest(HarnessTestCase):
    def test_backfill_maps_old_activity_with_same_id(self) -> None:
        online = self.h.create_online_activity()
        result = self.h.activity_service.backfill_legacy_activity_rows()
        self.assertEqual(1, result["synced"])
        row = self.h.repository.get_activity_row(online.id, only_online=False)
        self.assertTrue(is_bridge_row(row))
        self.assertEqual(online.title, row["title"])
        self.assertEqual(["HSBC_HK_PULSE"], row["product_ids"])
        self.assertEqual(["HK"], row["countries"])
        self.assertEqual(["ALL"], row["regions"])

    def test_backfill_is_idempotent(self) -> None:
        self.h.create_online_activity()
        self.assertEqual(1, self.h.activity_service.backfill_legacy_activity_rows()["synced"])
        second = self.h.activity_service.backfill_legacy_activity_rows()
        self.assertEqual(1, second["synced"])
        self.assertEqual(1, self.h.repository.count_activity_rows())

    def test_backfill_never_clobbers_imported_row(self) -> None:
        """两套 id 空间可能撞号：已导入的行不允许被旧活动覆盖。"""
        self.h.activity_service.import_activity_rows([imported_row(1)])
        online = self.h.create_online_activity()
        self.assertEqual(1, online.id)
        result = self.h.activity_service.backfill_legacy_activity_rows()
        self.assertEqual(1, result["skipped"])
        row = self.h.repository.get_activity_row(1, only_online=False)
        self.assertEqual("运营导入的活动", row["title"])
        self.assertFalse(is_bridge_row(row))

    def test_backfill_dry_run_does_not_write(self) -> None:
        self.h.create_online_activity()
        result = self.h.activity_service.backfill_legacy_activity_rows(dry_run=True)
        self.assertEqual(1, result["synced"])
        self.assertEqual(0, self.h.repository.count_activity_rows())


if __name__ == "__main__":
    unittest.main()
