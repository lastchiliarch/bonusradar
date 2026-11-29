"""MCP 活动录入核心逻辑：校验、dry-run、自动 id、补卡目录、未知卡告警。"""

from __future__ import annotations

import time
import unittest

import anyio

from app.mcp_server import create_mcp_server, ingest_activity_rows
from tests.support import Harness

NOW = int(time.time())


def activity_row(doc_id=None, **kw) -> dict:
    base = {
        "title": "建行满1000减50",
        "banks": ["ccb_cn"],
        "product_ids": ["ccb_platinum"],
        "countries": ["CN"],
        "regions": ["ALL"],
        "issue_regions": ["ALL"],
        "merchant_regions": ["ALL"],
        "threshold_amount": 1000,
        "discount_amount": 50,
        "frequency": "monthly",
        "max_times": 1,
        "start_time": NOW - 86_400,
        "end_time": NOW + 30 * 86_400,
        "raw_json": {"summary": "满 1000 减 50"},
    }
    if doc_id is not None:
        base["id"] = doc_id
    base.update(kw)
    return base


class McpIngestTest(unittest.TestCase):
    def setUp(self) -> None:
        self.h = Harness()

    def tearDown(self) -> None:
        self.h.close()

    def ingest(self, rows, **kw):
        return ingest_activity_rows(
            self.h.activity_service,
            self.h.catalog_service,
            self.h.repository,
            rows,
            **kw,
        )

    def test_dry_run_does_not_write(self) -> None:
        result = self.ingest([activity_row()])
        self.assertTrue(result["dry_run"])
        self.assertEqual(1, result["imported"])
        self.assertEqual(0, self.h.repository.count_activity_rows())
        self.assertEqual(1, len(result["assigned_ids"]), "dry-run 也应预览自动分配的 id")

    def test_import_assigns_id_and_group(self) -> None:
        result = self.ingest([activity_row(), activity_row(title="第二条")], dry_run=False)
        self.assertTrue(result["ok"])
        self.assertEqual(2, result["imported"])
        self.assertEqual(2, self.h.repository.count_activity_rows())
        rows = sorted(self.h.repository.load_activity_rows(), key=lambda row: row["id"])
        self.assertEqual([1, 2], [row["id"] for row in rows])
        self.assertEqual(["1", "2"], [row["group_id"] for row in rows])

    def test_rejected_row_returns_errors(self) -> None:
        result = self.ingest([activity_row(regions=["SZ"])], dry_run=False)
        self.assertFalse(result["ok"])
        self.assertEqual(0, result["imported"])
        self.assertEqual(1, len(result["rejected"]))
        self.assertTrue(any("regions" in error for error in result["rejected"][0]["errors"]))

    def test_unknown_product_is_warned_not_blocked(self) -> None:
        result = self.ingest([activity_row(product_ids=["NOT_A_CARD"])], dry_run=True)
        self.assertEqual(["NOT_A_CARD"], result["unknown_product_ids"])

    def test_catalog_can_create_missing_issuer_and_product(self) -> None:
        catalog = [
            {
                "issuer": {"code": "test_bank", "name": "测试银行", "country_code": "CN"},
                "product": {
                    "code": "test_card",
                    "display_name": "测试白金卡",
                    "issuer_code": "test_bank",
                    "network_code": "unionpay",
                    "level_code": "platinum",
                    "type_code": "credit",
                },
            }
        ]
        row = activity_row(banks=["TEST_BANK"], product_ids=["TEST_CARD"])
        result = self.ingest([row], catalog=catalog, dry_run=False)
        self.assertTrue(result["ok"], result)
        self.assertEqual("test_bank", result["catalog"]["issuers"][0]["code"])
        self.assertEqual("test_card", result["catalog"]["products"][0]["code"])
        self.assertIsNotNone(self.h.repository.get_card_product("test_card"))
        self.assertEqual([], result["unknown_product_ids"])

    def test_catalog_dry_run_does_not_create(self) -> None:
        catalog = [{"issuer": {"code": "test_bank", "name": "测试银行"}}]
        result = self.ingest([activity_row()], catalog=catalog, dry_run=True)
        self.assertTrue(result["catalog"]["issuers"][0]["planned"])
        self.assertIsNone(self.h.repository.get_issuer("test_bank"))

    def test_bad_catalog_entry_reports_error(self) -> None:
        catalog = [{"product": {"code": "x", "display_name": "X", "issuer_code": "missing"}}]
        result = self.ingest([activity_row()], catalog=catalog, dry_run=False)
        self.assertFalse(result["ok"])
        self.assertEqual(1, len(result["catalog"]["errors"]))


class McpProtocolTest(unittest.TestCase):
    """真实 MCP 客户端调用一次工具，确认注册/序列化没问题。"""

    def test_tool_is_listed_and_callable(self) -> None:
        from mcp import Client

        h = Harness()
        try:
            mcp = create_mcp_server(h.activity_service, h.catalog_service, h.repository)

            async def main():
                async with Client(mcp) as client:
                    tools = await client.list_tools()
                    self.assertEqual(["activity_ingest"], [tool.name for tool in tools.tools])
                    result = await client.call_tool(
                        "activity_ingest", {"rows": [activity_row()], "dry_run": True}
                    )
                    self.assertFalse(result.is_error)
                    return result.content[0].text

            import json

            payload = json.loads(anyio.run(main))
            self.assertTrue(payload["ok"])
            self.assertEqual(1, payload["imported"])
            self.assertEqual(0, h.repository.count_activity_rows())
        finally:
            h.close()


if __name__ == "__main__":
    unittest.main()
