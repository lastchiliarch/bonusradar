"""列表/详情页的发卡行名字：banks 是 MySQL JSON 列，驱动返回字符串也要能解析。"""

from __future__ import annotations

import unittest

from app.activity_public import to_public_activity
from app.card_catalog_seed import seed_card_catalog
from app.memory_repository import MemoryRepository
from app.models import CreateIssuerCommand
from app.service import ActivityService


class IssuerNameTest(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = MemoryRepository()
        seed_card_catalog(self.repo)
        self.service = ActivityService(self.repo, catalog_repository=self.repo)

    def test_json_string_banks_resolve_to_issuer_name(self) -> None:
        # MySQL 驱动把 JSON 列返回成 str，这里显式复现
        rows = [{"id": 1, "banks": '["ABC"]'}]
        names = self.service._issuer_names(rows)
        self.assertEqual({"abc": "农业银行"}, names)

    def test_list_payload_carries_bank_name(self) -> None:
        self.repo.upsert_activity_row(
            {
                "id": 1,
                "group_id": "1",
                "title": "上海农行信用卡月消费3万元返50元E卡",
                "status": 1,
                "merchants": ["ALL"],
                "countries": ["CN"],
                "regions": ["31"],
                "issue_regions": ["ALL"],
                "merchant_regions": ["ALL"],
                "banks": '["ABC"]',
                "networks": ["ALL"],
                "card_types": ["ALL"],
                "product_ids": ["ALL"],
                "threshold_amount": 30000,
                "discount_amount": 50,
                "frequency": "monthly",
                "max_times": 1,
                "scenario": "shopping",
                "risk_level": "low",
                "start_time": 1794326400,
                "end_time": 1796054399,
                "raw_json": {},
            }
        )
        payload = self.service.list_public_activity_rows({"page": 1, "page_size": 10})
        item = payload["items"][0]
        self.assertEqual("abc", item["issuer_bank_code"])
        self.assertEqual("农业银行", item["issuer_bank_name"])


if __name__ == "__main__":
    unittest.main()
