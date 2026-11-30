"""MCP 活动检索：全量分页、组合过滤、按用户持卡匹配。"""

from __future__ import annotations

import time
import unittest

import anyio

from app.mcp_server import create_mcp_server, search_activities
from tests.support import Harness

NOW = int(time.time())


def activity_row(doc_id: int, **kw) -> dict:
    base = {
        "id": doc_id,
        "group_id": f"g{doc_id}",
        "title": f"活动{doc_id}",
        "banks": ["ccb"],
        "product_ids": ["ccb_platinum"],
        "countries": ["CN"],
        "regions": ["ALL"],
        "issue_regions": ["ALL"],
        "merchant_regions": ["ALL"],
        "threshold_amount": 1000,
        "discount_amount": 10,
        "monthly_value": 10,
        "frequency": "monthly",
        "max_times": 1,
        "scenario": "shopping",
        "start_time": NOW - 86_400,
        "end_time": NOW + 30 * 86_400,
        "raw_json": {"summary": f"活动{doc_id}"},
    }
    base.update(kw)
    return base


class McpSearchTest(unittest.TestCase):
    def setUp(self) -> None:
        self.h = Harness()
        self.h.import_activities(
            [
                activity_row(1, title="建行商超", monthly_value=50),
                activity_row(
                    2,
                    title="农行加油",
                    banks=["abc"],
                    product_ids=["abc_platinum"],
                    networks=["VISA"],
                    scenario="fuel",
                    monthly_value=100,
                ),
                activity_row(3, title="建行小额", monthly_value=10, status=0),
            ]
        )

    def tearDown(self) -> None:
        self.h.close()

    def search(self, **kw):
        return search_activities(
            self.h.activity_service,
            self.h.catalog_service,
            self.h.repository,
            **kw,
        )

    def test_default_paginates_all_online_activities(self) -> None:
        result = self.search()
        self.assertEqual("all", result["mode"])
        self.assertEqual(2, result["total"], "默认只返回在线活动")
        self.assertEqual([2, 1], [item["id"] for item in result["items"]])
        self.assertEqual(1, result["page"])

        second = self.search(page=2, page_size=1)
        self.assertEqual(2, second["total"])
        self.assertEqual([1], [item["id"] for item in second["items"]])

    def test_include_offline(self) -> None:
        result = self.search(include_offline=True)
        self.assertEqual(3, result["total"])

    def test_filters(self) -> None:
        self.assertEqual([2], [item["id"] for item in self.search(bank="abc")["items"]])
        self.assertEqual([2], [item["id"] for item in self.search(network="visa")["items"]])
        self.assertEqual([2], [item["id"] for item in self.search(scenario="FUEL")["items"]])
        self.assertEqual([1], [item["id"] for item in self.search(keyword="商超")["items"]])
        self.assertEqual(
            [1], [item["id"] for item in self.search(min_monthly_value=20, max_monthly_value=60)["items"]]
        )

    def test_user_mode_matches_own_cards(self) -> None:
        account = self.h.create_account("searchuser", email="search@example.com")
        self.h.account_service.update_region(account.user_uid, "41", "4101")
        self.h.bind_card(account.user_uid, "ccb_platinum")

        result = self.search(user_id=account.user_uid)
        self.assertEqual("user", result["mode"])
        self.assertEqual(1, result["total"])
        item = result["items"][0]
        self.assertEqual(1, item["id"])
        self.assertIn("龙卡白", item["matched_cards"])
        self.assertIn(item["confidence"], {"exact", "degraded"})

        filtered = self.search(user_id=account.user_uid, min_monthly_value=60)
        self.assertEqual(0, filtered["total"])

        by_name = self.search(username="searchuser")
        self.assertEqual(1, by_name["total"])

    def test_user_mode_uses_product_country(self) -> None:
        """汇丰中国/香港共用 hsbc code，卡的国家必须来自产品 country_code。"""
        self.h.import_activities(
            [
                activity_row(
                    10,
                    title="香港汇丰 Pulse 活动",
                    banks=["hsbc"],
                    product_ids=["HSBC_HK_PULSE"],
                    countries=["HK"],
                )
            ]
        )
        account = self.h.create_account("hkcards", email="hk@example.com")
        self.h.account_service.update_region(account.user_uid, "81", None)
        self.h.bind_card(account.user_uid, "hsbc_hk_pulse")
        result = self.search(user_id=account.user_uid)
        self.assertEqual(1, result["total"])
        self.assertEqual(10, result["items"][0]["id"])

    def test_user_mode_without_cards(self) -> None:
        account = self.h.create_account("nocard")
        result = self.search(user_id=account.user_uid)
        self.assertEqual(0, result["total"])
        self.assertIn("note", result)

    def test_unknown_user_is_rejected(self) -> None:
        from app.service import ValidationError

        with self.assertRaises(ValidationError):
            self.search(user_id="user_missing")

    def test_bound_token_defaults_to_own_cards(self) -> None:
        from mcp import Client

        from app.mcp_auth import AdminToken, bind_token, set_transport_mode

        account = self.h.create_account("bound", email="bound@example.com")
        self.h.account_service.update_region(account.user_uid, "41", "4101")
        self.h.bind_card(account.user_uid, "ccb_platinum")

        mcp = create_mcp_server(self.h.activity_service, self.h.catalog_service, self.h.repository)
        token = AdminToken(
            name="bound",
            scopes=frozenset({"activity:read"}),
            token_hash="h",
            user_id=account.user_uid,
        )
        set_transport_mode("http")

        async def main():
            async with Client(mcp) as client:
                result = await client.call_tool("activity_search", {})
                return result

        try:
            with bind_token(token):
                result = anyio.run(main)
            self.assertFalse(result.is_error)
            self.assertIn('"mode": "user"', result.content[0].text)
            self.assertIn(account.user_uid, result.content[0].text)
        finally:
            set_transport_mode("stdio")

    def test_mcp_tool_list_exposes_search(self) -> None:
        from mcp import Client

        mcp = create_mcp_server(self.h.activity_service, self.h.catalog_service, self.h.repository)

        async def main():
            async with Client(mcp) as client:
                tools = await client.list_tools()
                self.assertIn("activity_search", {tool.name for tool in tools.tools})
                result = await client.call_tool("activity_search", {"page_size": 1})
                return result

        result = anyio.run(main)
        self.assertFalse(result.is_error)


if __name__ == "__main__":
    unittest.main()
