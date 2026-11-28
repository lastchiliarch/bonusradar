"""/api/activity-index/matches 的接口契约。"""

from __future__ import annotations

import unittest

try:
    import tantivy  # noqa: F401

    HAS_TANTIVY = True
except ImportError:  # pragma: no cover
    HAS_TANTIVY = False

from app.activity_matcher import get_engine
from tests.support import Harness

NOW_OFFSET = 86_400


def row(doc_id: int, **kw) -> dict:
    import time

    now = int(time.time())
    base = {
        "id": doc_id,
        "group_id": f"g{doc_id}",
        "title": f"建行活动{doc_id}",
        "status": 1,
        "merchants": ["ALL"],
        "countries": ["CN"],
        "regions": ["ALL"],
        "issue_regions": ["ALL"],
        "merchant_regions": ["ALL"],
        "banks": ["ccb_cn"],
        "networks": ["ALL"],
        "card_types": ["CREDIT"],
        "product_ids": ["ALL"],
        "audience": "all",
        "quota_status": "fresh",
        "min_level_weight": 0,
        "threshold_amount": 1000,
        "discount_amount": 50,
        "frequency": "monthly",
        "max_times": 1,
        "start_time": now - NOW_OFFSET,
        "end_time": now + 30 * NOW_OFFSET,
        "raw_json": {},
    }
    base.update(kw)
    return base


@unittest.skipUnless(HAS_TANTIVY, "tantivy 未安装")
class ActivityIndexApiTest(unittest.TestCase):
    def setUp(self) -> None:
        self.h = Harness()
        self.account = self.h.create_account("indexer")
        self.user_id = self.h.login_as(self.account.username)
        self.h.user_card_service.create_user_card(
            {"user_id": self.user_id, "product_code": "ccb_platinum"}
        )
        self.engine = get_engine()

    def tearDown(self) -> None:
        self.engine.reload_from_db_rows([])
        self.h.close()

    def query(self, **params):
        payload = {"user_id": self.user_id, **params}
        return self.h.client.get("/api/activity-index/matches", params=payload)

    def test_index_not_ready_returns_503(self):
        self.engine.reload_from_db_rows([])
        response = self.query()
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error_code"], "ACTIVITY_INDEX_NOT_READY")

    def test_returns_matches_with_value_ordering(self):
        self.engine.reload_from_db_rows(
            [
                row(1, title="建行小额满100减10", threshold_amount=100, discount_amount=10),
                row(2, title="建行大额满1000减50", threshold_amount=1000, discount_amount=50),
            ]
        )
        body = self.query().json()
        self.assertEqual(body["total"], 2)
        self.assertEqual([item["activity_id"] for item in body["items"]], [2, 1])
        self.assertEqual(body["items"][0]["annual_value"], 600.0)
        self.assertEqual(body["index_rows"], 2)
        self.assertIsNone(body["next_cursor"])

    def test_keyword_filters(self):
        self.engine.reload_from_db_rows(
            [
                row(1, title="建行满1000减50"),
                row(2, title="建行积分兑换里程"),
            ]
        )
        body = self.query(keyword="里程").json()
        self.assertEqual([item["activity_id"] for item in body["items"]], [2])

    def test_pay_amount_filters_threshold(self):
        self.engine.reload_from_db_rows(
            [
                row(1, threshold_amount=100),
                row(2, threshold_amount=5000),
            ]
        )
        body = self.query(pay_amount="200").json()
        self.assertEqual([item["activity_id"] for item in body["items"]], [1])

    def test_cursor_pagination(self):
        self.engine.reload_from_db_rows([row(i, title=f"建行活动{i}") for i in range(1, 6)])
        first = self.query(page_size="2").json()
        self.assertEqual(len(first["items"]), 2)
        self.assertEqual(first["total"], 5)
        self.assertIsNotNone(first["next_cursor"])

        seen = [item["activity_id"] for item in first["items"]]
        cursor = first["next_cursor"]
        while cursor:
            page = self.query(page_size="2", cursor=cursor).json()
            seen.extend(item["activity_id"] for item in page["items"])
            cursor = page["next_cursor"]
        self.assertEqual(len(seen), 5)
        self.assertEqual(len(set(seen)), 5)

    def test_bad_cursor_returns_400(self):
        self.engine.reload_from_db_rows([row(1)])
        response = self.query(cursor="not-a-cursor")
        self.assertEqual(response.status_code, 400)

    def test_negative_pay_amount_rejected(self):
        self.engine.reload_from_db_rows([row(1)])
        self.assertEqual(self.query(pay_amount="-1").status_code, 400)

    def test_only_users_own_cards_match(self):
        """没有建行卡的用户拿不到建行活动。"""
        other = self.h.create_account("nocards")
        other_id = self.h.login_as(other.username)
        self.engine.reload_from_db_rows([row(1)])
        response = self.h.client.get(
            "/api/activity-index/matches", params={"user_id": other_id}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["total"], 0)


if __name__ == "__main__":
    unittest.main()
