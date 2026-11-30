"""活动列表默认按录入时间倒序（新的在前）。"""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from app.card_catalog_seed import seed_card_catalog
from app.memory_repository import MemoryRepository
from app.service import ActivityService


def row(activity_id: int, minutes_ago: int) -> dict:
    created = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    return {
        "id": activity_id,
        "group_id": str(activity_id),
        "title": f"活动 {activity_id}",
        "status": 1,
        "merchants": ["ALL"],
        "countries": ["CN"],
        "regions": ["ALL"],
        "issue_regions": ["ALL"],
        "merchant_regions": ["ALL"],
        "banks": ["ABC"],
        "networks": ["ALL"],
        "card_types": ["ALL"],
        "product_ids": ["ALL"],
        "threshold_amount": 0,
        "discount_amount": 10,
        "frequency": "once",
        "max_times": 1,
        "scenario": "shopping",
        "risk_level": "low",
        "start_time": 1793462400,
        "end_time": 1796313599,
        "raw_json": {},
        "created_at": created,
        "updated_at": created,
    }


class ActivityListOrderTest(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = MemoryRepository()
        seed_card_catalog(self.repo)
        self.service = ActivityService(self.repo, catalog_repository=self.repo)
        # 先录入的先得到小 id，但录入时间上它是「最旧」的
        self.repo.upsert_activity_row(row(1, minutes_ago=300))
        self.repo.upsert_activity_row(row(2, minutes_ago=60))
        self.repo.upsert_activity_row(row(3, minutes_ago=5))

    def test_default_order_is_newest_first(self) -> None:
        payload = self.service.list_public_activity_rows({"page": 1, "page_size": 10})
        self.assertEqual([3, 2, 1], [item["id"] for item in payload["items"]])

    def test_paging_keeps_the_order(self) -> None:
        first = self.service.list_public_activity_rows({"page": 1, "page_size": 2})
        second = self.service.list_public_activity_rows({"page": 2, "page_size": 2})
        self.assertEqual([3, 2], [item["id"] for item in first["items"]])
        self.assertEqual([1], [item["id"] for item in second["items"]])


if __name__ == "__main__":
    unittest.main()
