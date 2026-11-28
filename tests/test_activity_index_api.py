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

    # -- 单条活动（详情页切流） -------------------------------------------

    def test_single_activity_match_state(self):
        self.engine.reload_from_db_rows([row(1, regions=["41"]), row(2, regions=["41"])])
        response = self.h.client.get("/api/activity-index/matches/1")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertTrue(body["matched"])
        self.assertEqual(body["user_card_count"], 1)
        self.assertIn("region_missing", body["item"]["confidence_reasons"])

        self.assertTrue(body["in_index"])
        missing = self.h.client.get("/api/activity-index/matches/999").json()
        self.assertFalse(missing["matched"])
        self.assertFalse(missing["in_index"], "旧表活动不在新索引里，前端要能回退")
        self.assertIsNone(missing["item"])

    def test_single_activity_match_requires_index(self):
        self.engine.reload_from_db_rows([])
        response = self.h.client.get("/api/activity-index/matches/1")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error_code"], "ACTIVITY_INDEX_NOT_READY")

    def test_single_activity_match_without_cards(self):
        """没有卡的会话要能和「卡不在范围」区分开。"""
        self.h.create_account("nocards2")
        self.h.login_as("nocards2")
        self.engine.reload_from_db_rows([row(1)])
        body = self.h.client.get("/api/activity-index/matches/1").json()
        self.assertFalse(body["matched"])
        self.assertEqual(body["user_card_count"], 0)

    # -- 地区维度（步骤 1 + 2） -------------------------------------------

    def test_region_metadata_is_public(self):
        response = self.h.client.get("/api/meta/regions")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertIn({"code": "41", "label": "河南省"}, body["provinces"])
        self.assertIn({"code": "4101", "label": "郑州市"}, body["cities"]["41"])

    def test_user_region_restricts_matches(self):
        """未填地区 → 放行 + degraded；填了地区就必须过滤。"""
        self.engine.reload_from_db_rows([row(1, regions=["41"])])
        body = self.query().json()
        self.assertEqual(body["total"], 1)
        self.assertEqual(body["items"][0]["confidence"], "degraded")
        self.assertIn("region_missing", body["items"][0]["confidence_reasons"])

        other = self.h.client.patch(
            "/api/account/region", json={"province_code": "32", "city_code": "3205"}
        )
        self.assertEqual(other.status_code, 200)
        self.assertEqual(other.json()["province_code"], "32")
        self.assertEqual(self.query().json()["total"], 0, "苏州用户不该看到河南活动")

        same = self.h.client.patch(
            "/api/account/region", json={"province_code": "41", "city_code": "4101"}
        )
        self.assertEqual(same.status_code, 200)
        self.assertEqual(self.query().json()["total"], 1)

    def test_card_issue_region_round_trip(self):
        """发卡地是用户选填，填了才参与发卡地约束，并且能清空。"""
        self.engine.reload_from_db_rows([row(1, issue_regions=["3205"])])
        cards = self.h.client.get("/api/user/cards").json()["items"]
        card_id = cards[0]["id"]
        self.assertIsNone(cards[0]["issue_region"])

        response = self.h.client.put(
            f"/api/user/cards/{card_id}",
            json={"user_id": self.user_id, "issue_region": "3205"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["issue_region"], "3205")
        self.assertEqual(self.query().json()["total"], 1)

        cleared = self.h.client.put(
            f"/api/user/cards/{card_id}",
            json={"user_id": self.user_id, "issue_region": None},
        )
        self.assertEqual(cleared.status_code, 200)
        self.assertIsNone(cleared.json()["issue_region"])
        # 未填发卡地 = 不限，活动仍然命中，但置信度降级
        body = self.query().json()
        self.assertEqual(body["total"], 1)
        self.assertIn("issue_region_missing", body["items"][0]["confidence_reasons"])

    def test_exact_confidence_when_both_regions_filled(self):
        self.engine.reload_from_db_rows([row(1, regions=["41"], issue_regions=["41"])])
        self.h.client.patch(
            "/api/account/region", json={"province_code": "41", "city_code": "4101"}
        )
        cards = self.h.client.get("/api/user/cards").json()["items"]
        self.h.client.put(
            f"/api/user/cards/{cards[0]['id']}",
            json={"user_id": self.user_id, "issue_region": "41"},
        )
        item = self.query().json()["items"][0]
        self.assertEqual(item["confidence"], "exact")
        self.assertEqual(item["confidence_reasons"], [])

    def test_unknown_region_is_rejected(self):
        bad = self.h.client.patch(
            "/api/account/region", json={"province_code": "99", "city_code": None}
        )
        self.assertEqual(bad.status_code, 400)
        mismatch = self.h.client.patch(
            "/api/account/region", json={"province_code": "32", "city_code": "4101"}
        )
        self.assertEqual(mismatch.status_code, 400)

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
