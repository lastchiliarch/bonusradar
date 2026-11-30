"""MCP 活动录入核心逻辑：校验、dry-run、自动 id、补卡目录、未知卡告警。"""

from __future__ import annotations

import time
import unittest

import anyio

from app.mcp_server import (build_catalog_options, create_catalog, create_mcp_server, ingest_activity_rows, search_catalog, update_catalog)
from tests.support import Harness

NOW = int(time.time())


def activity_row(doc_id=None, **kw) -> dict:
    base = {
        "title": "建行满1000减50",
        "banks": ["ccb"],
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
        # 两条必须是**不同活动**：字段一致会被活动判重合并成一条
        result = self.ingest(
            [activity_row(), activity_row(title="第二条", threshold_amount=2000, discount_amount=100)],
            dry_run=False,
        )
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

    def test_unknown_product_is_rejected_by_default(self) -> None:
        result = self.ingest([activity_row(product_ids=["NOT_A_CARD"])], dry_run=False)
        self.assertFalse(result["ok"])
        self.assertEqual(0, result["imported"])
        self.assertEqual(["NOT_A_CARD"], result["unknown_product_ids"])
        self.assertEqual(0, self.h.repository.count_activity_rows())

    def test_unknown_bank_is_rejected_by_default(self) -> None:
        result = self.ingest([activity_row(banks=["NOT_A_BANK"])], dry_run=False)
        self.assertFalse(result["ok"])
        self.assertEqual(["NOT_A_BANK"], result["unknown_issuers"])
        self.assertEqual(0, self.h.repository.count_activity_rows())

    def test_strict_catalog_can_be_disabled(self) -> None:
        result = self.ingest(
            [activity_row(product_ids=["NOT_A_CARD"])], dry_run=False, strict_catalog=False
        )
        self.assertTrue(result["ok"])
        self.assertEqual(1, result["imported"])
        self.assertEqual(["NOT_A_CARD"], result["unknown_product_ids"])

    def test_catalog_create_creates_missing_issuer_and_product(self) -> None:
        result = create_catalog(
            self.h.catalog_service,
            issuer={"code": "test_bank", "name": "测试银行", "country_code": "CN"},
            product={
                "code": "test_card",
                "display_name": "测试白金卡",
                "alias": "测试白",
                "issuer_code": "test_bank",
                "network_code": "unionpay",
                "level_code": "platinum",
                "type_code": "credit",
            },
            dry_run=False,
        )
        self.assertTrue(result["ok"], result)
        self.assertEqual("test_bank", result["issuer"]["code"])
        self.assertEqual("test_card", result["product"]["code"])
        product = self.h.repository.get_card_product("test_card")
        self.assertIsNotNone(product)
        self.assertEqual("测试白", product.alias)

        row = activity_row(banks=["TEST_BANK"], product_ids=["TEST_CARD"])
        imported = self.ingest([row], dry_run=False)
        self.assertTrue(imported["ok"], imported)
        self.assertEqual([], imported["unknown_product_ids"])

    def test_catalog_create_dry_run_does_not_create(self) -> None:
        result = create_catalog(
            self.h.catalog_service,
            issuer={"code": "test_bank", "name": "测试银行"},
            dry_run=True,
        )
        self.assertTrue(result["ok"])
        self.assertEqual("test_bank", result["issuer"]["planned"]["code"])
        self.assertEqual("测试银行", result["issuer"]["planned"]["name"])
        self.assertIsNone(self.h.repository.get_issuer("test_bank"))

    def test_catalog_create_reports_validation_error(self) -> None:
        result = create_catalog(
            self.h.catalog_service,
            product={"code": "x", "display_name": "X", "issuer_code": "missing"},
            dry_run=False,
        )
        self.assertFalse(result["ok"])
        self.assertIn("issuer", result["error"])

    def test_catalog_search_finds_issuers_and_products(self) -> None:
        result = search_catalog(self.h.catalog_service, "汇丰")
        self.assertTrue(result["issuers"])
        self.assertTrue(result["products"])

    def test_ingest_skips_duplicate_source_ref(self) -> None:
        row = activity_row()
        row["raw_json"] = {"source_ref": "wechat:群一:m1"}
        first = self.ingest([row], dry_run=False)
        self.assertEqual(1, first["imported"])
        second = self.ingest([row], dry_run=False)
        self.assertEqual(0, second["imported"])
        self.assertEqual(1, len(second["duplicates"]))
        self.assertEqual(1, self.h.repository.count_activity_rows())

    def test_catalog_options_expose_network_level_linkage(self) -> None:
        options = build_catalog_options(self.h.catalog_service)
        self.assertIn("unionpay", [item["code"] for item in options["networks"]])
        self.assertIn("platinum", [item["code"] for item in options["levels_by_network"]["visa"]])
        self.assertNotIn("world", [item["code"] for item in options["levels_by_network"]["visa"]])
        self.assertIn("CN", options["countries"])

    def test_catalog_create_refuses_existing_code(self) -> None:
        result = create_catalog(
            self.h.catalog_service,
            issuer={"code": "ccb", "name": "重复银行"},
            dry_run=False,
        )
        self.assertFalse(result["ok"])
        self.assertIn("already exists", result["error"])

    def test_catalog_create_rejects_same_name_with_other_code(self) -> None:
        result = create_catalog(
            self.h.catalog_service,
            issuer={"code": "ccb2", "name": "建设银行", "country_code": "CN"},
            dry_run=False,
        )
        self.assertFalse(result["ok"])
        self.assertIn("same name/country exists", result["error"])

    def test_catalog_update_merges_partial_fields(self) -> None:
        created = create_catalog(
            self.h.catalog_service,
            issuer={"code": "merge_bank", "name": "合并银行"},
            product={
                "code": "merge_card",
                "display_name": "合并白金卡",
                "issuer_code": "merge_bank",
                "network_code": "visa",
                "level_code": "signature",
                "type_code": "credit",
            },
            dry_run=False,
        )
        self.assertTrue(created["ok"], created)
        updated = update_catalog(
            self.h.catalog_service,
            product={"code": "merge_card", "alias": "合并白"},
            dry_run=False,
        )
        self.assertTrue(updated["ok"], updated)
        product = self.h.repository.get_card_product("merge_card")
        self.assertEqual("合并白", product.alias)
        self.assertEqual("visa", product.network_code)
        self.assertEqual("signature", product.level_code)
        self.assertEqual("合并白金卡", product.display_name)

    def test_catalog_update_requires_existing_code(self) -> None:
        result = update_catalog(
            self.h.catalog_service,
            product={"code": "missing_card", "alias": "x"},
            dry_run=True,
        )
        self.assertFalse(result["ok"])
        self.assertIn("does not exist", result["error"])

    def test_network_level_mismatch_is_rejected(self) -> None:
        result = create_catalog(
            self.h.catalog_service,
            issuer={"code": "test_bank", "name": "测试银行"},
            product={
                "code": "bad_card",
                "display_name": "错误等级卡",
                "issuer_code": "test_bank",
                "network_code": "visa",
                "level_code": "world",  # world 属于 mastercard，不属于 visa
                "type_code": "credit",
            },
            dry_run=True,
        )
        self.assertFalse(result["ok"])
        self.assertIn("level_code", result["error"])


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
                    self.assertEqual(
                        {
                            "activity_search",
                            "catalog_options",
                            "catalog_list",
                            "catalog_search",
                            "catalog_create",
                            "catalog_update",
                            "activity_ingest",
                        },
                        {tool.name for tool in tools.tools},
                    )
                    options = await client.call_tool("catalog_options", {})
                    self.assertFalse(options.is_error)
                    self.assertIn("visa", options.content[0].text)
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
