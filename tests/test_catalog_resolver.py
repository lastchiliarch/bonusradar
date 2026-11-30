"""卡目录名称解析：银行简称、卡名匹配、自动 code/等级。"""

from __future__ import annotations

import unittest

from app.card_catalog_seed import seed_card_catalog
from app.catalog_resolver import (
    auto_issuer_code,
    auto_product_code,
    level_for_weight,
    match_product,
    resolve_bank,
    single_card_type,
    single_network,
)
from app.memory_repository import MemoryRepository
from app.models import CardProductListQuery


class CatalogResolverTest(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = MemoryRepository()
        seed_card_catalog(self.repo)
        self.issuers = self.repo.list_issuers(include_inactive=True)
        self.products = self.repo.list_card_products(
            CardProductListQuery(page=1, page_size=500)
        ).items

    def test_bank_aliases(self) -> None:
        self.assertEqual("ccb", resolve_bank("建行", self.issuers).code)
        self.assertEqual("ccb", resolve_bank("建设银行", self.issuers).code)
        self.assertEqual("icbc", resolve_bank("中国工商银行", self.issuers).code)
        self.assertEqual("psbc", resolve_bank("邮储", self.issuers).code)

    def test_english_bank_code(self) -> None:
        self.assertEqual("ccb", resolve_bank("ccb", self.issuers).code)
        self.assertEqual("ccb", resolve_bank("CCB", self.issuers).code)
        self.assertEqual("ccb", auto_issuer_code("建行"))

    def test_multi_country_bank_uses_single_code(self) -> None:
        # 汇丰中国/香港共用一个 code，国家在产品上区分
        self.assertEqual("hsbc", resolve_bank("汇丰", self.issuers, countries=["HK"]).code)
        self.assertEqual("hsbc", resolve_bank("汇丰", self.issuers, countries=["CN"]).code)
        self.assertEqual("hsbc", resolve_bank("汇丰", self.issuers).code)

    def test_ambiguous_duplicate_issuer_names_are_returned(self) -> None:
        from app.models import Issuer, utc_now

        clone = Issuer(
            code="hsbc2",
            name="汇丰银行",
            country_code="CN",
            is_active=1,
            created_at=utc_now(),
            updated_at=utc_now(),
        )
        ambiguous = resolve_bank("汇丰", [*self.issuers, clone])
        self.assertIsNone(ambiguous.code)
        self.assertEqual(("hsbc", "hsbc2"), ambiguous.candidates)

    def test_product_matching(self) -> None:
        self.assertEqual(
            "ccb_platinum",
            match_product("龙卡白", self.products, issuer_codes=["ccb"]).code,
        )
        self.assertEqual(
            "hsbc_hk_pulse",
            match_product("Pulse", self.products, issuer_codes=["hsbc"]).code,
        )
        self.assertIsNone(match_product("不存在的卡", self.products, issuer_codes=["ccb"]))

    def test_level_network_linkage(self) -> None:
        self.assertEqual("signature", level_for_weight(40, "visa"))
        self.assertEqual("infinite", level_for_weight(50, "visa"))
        self.assertEqual("platinum", level_for_weight(30, "unionpay"))
        self.assertEqual("world", level_for_weight(40, "mastercard"))
        self.assertIsNone(level_for_weight(30, None))

    def test_auto_codes_are_stable(self) -> None:
        self.assertEqual(auto_issuer_code("某银行"), auto_issuer_code("某银行"))
        self.assertTrue(auto_product_code("ccb", "大山白").startswith("ccb_auto_"))

    def test_single_network_and_type(self) -> None:
        self.assertEqual("visa", single_network(["VISA", "ALL"]))
        self.assertIsNone(single_network(["VISA", "MC"]))
        self.assertEqual("credit", single_card_type(["CREDIT"]))


if __name__ == "__main__":
    unittest.main()
