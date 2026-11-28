"""附录 A/B/C 的三约束回归：卡 ∩ 人地区 ∩ 发卡地。

真值集是 ``tests/fixtures/activity_dimension_regression.json``：

* 38 条真实活动（2026-11-21 ~ 11-28 两个群）；
* 12 个持卡人画像，省市与卡来自附录 B；
* ``expected_pairs`` 按三约束模型复算并人工复核；
* ``legacy_false_positives`` 是附录 C 的 20 条旧一维匹配误报，必须全部消失。

断言口径（与文档 §9 对齐）：precision = 100%（对真值集），
recall 不低于旧样本的 33 对，且 20 条误报为 0。
"""

from __future__ import annotations

import json
import time
import unittest
from pathlib import Path

try:
    import tantivy  # noqa: F401

    HAS_TANTIVY = True
except ImportError:  # pragma: no cover
    HAS_TANTIVY = False

from app.activity_matcher import ActivityMatchEngine, MatchContext, UserCard

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "activity_dimension_regression.json"
FIXTURE = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
AUDIENCE_TAGS = frozenset(FIXTURE["meta"]["audience_tags"])
NOW = int(time.time())


def build_cards(profile: dict) -> list[UserCard]:
    province = str(profile["province"])
    city = str(profile["city"]) if profile.get("city") else None
    country = "HK" if province == "81" else "CN"
    regions = (province, city) if city else (province,)
    return [
        UserCard(
            card_id=f"{profile['name']}-{code}",
            card_name=code,
            country=country,
            regions=regions,
            bank=FIXTURE["product_banks"][code],
            network="UNIONPAY",
            card_type="CREDIT",
            level_weight=30,
            product_id=code.upper(),
            issue_region=city or province,
        )
        for code in profile["cards"]
    ]


class CatalogCoverageTest(unittest.TestCase):
    def test_appendix_products_exist_in_seed(self) -> None:
        """附录 A 引用到的卡产品必须都在目录里，否则高价值活动会静默匹配不到人。"""
        from app.card_catalog_seed import SEED_CARD_PRODUCTS

        codes = {product["code"] for product in SEED_CARD_PRODUCTS}
        missing = sorted(set(FIXTURE["product_banks"]) - codes)
        self.assertEqual([], missing, f"卡目录仍缺：{missing}")


@unittest.skipUnless(HAS_TANTIVY, "tantivy 未安装")
class ActivityDimensionRegressionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.engine = ActivityMatchEngine()
        cls.engine.reload_from_db_rows(FIXTURE["activities"])
        cls.expected = {
            (pair["profile"], pair["group"]) for pair in FIXTURE["expected_pairs"]
        }

    def matches(self, profile_name: str) -> set[str]:
        profile = next(item for item in FIXTURE["profiles"] if item["name"] == profile_name)
        ctx = MatchContext(cards=build_cards(profile), now_ts=NOW, audience_tags=AUDIENCE_TAGS)
        return {item["group_id"] for item in self.engine.match(ctx)}

    def all_pairs(self) -> set[tuple[str, str]]:
        return {(profile["name"], group) for profile in FIXTURE["profiles"] for group in self.matches(profile["name"])}

    def test_expected_pairs_exact(self) -> None:
        actual = self.all_pairs()
        missing = self.expected - actual
        extra = actual - self.expected
        self.assertEqual(set(), missing, f"漏报（recall 下降）：{sorted(missing)}")
        self.assertEqual(set(), extra, f"误报（precision 下降）：{sorted(extra)}")

    def test_precision_and_recall(self) -> None:
        actual = self.all_pairs()
        hit = actual & self.expected
        precision = len(hit) / len(actual) if actual else 1.0
        recall = len(hit) / len(self.expected) if self.expected else 1.0
        self.assertEqual(1.0, precision)
        self.assertEqual(1.0, recall)
        # 文档 §3.1 旧样本人工真值是 33 对；模型复算 34 对（见 fixture meta）
        self.assertGreaterEqual(len(actual), FIXTURE["meta"]["doc_truth_pairs"])

    def test_legacy_false_positives_are_gone(self) -> None:
        for item in FIXTURE["legacy_false_positives"]:
            self.assertNotIn(
                item["group"],
                self.matches(item["profile"]),
                f"{item['group']} 曾误推给 {item['profile']}（附录 C）",
            )

    def test_region_and_issue_region_are_both_enforced(self) -> None:
        """同一条活动，人和卡任一地区不符都不能命中——这是本次重构的核心。"""
        self.assertNotIn("g2", self.matches("上海-A"), "卡不是苏州分行发的")
        self.assertNotIn("g3", self.matches("杭州-J"), "人不在河南")
        self.assertNotIn("g4", self.matches("郑州-K"), "人不在贵阳")
        self.assertNotIn("g16", self.matches("武汉-D"), "人不在杭州")
        self.assertNotIn("g7", self.matches("苏州-B"), "卡不是上海分行发的")
        self.assertNotIn("g31", self.matches("成都-F"), "人不在湖南")
        self.assertIn("g31", self.matches("长沙-L"), "人、卡、地区都对时不能漏")

    def test_invite_only_and_new_audience_stay_filtered(self) -> None:
        """audience 不是摆设：不带上对应标签时，邀约/新户活动不能命中。"""
        profile = next(item for item in FIXTURE["profiles"] if item["name"] == "上海-A")
        ctx = MatchContext(cards=build_cards(profile), now_ts=NOW, audience_tags=frozenset({"EXISTING"}))
        groups = {item["group_id"] for item in self.engine.match(ctx)}
        self.assertNotIn("g7", groups)
        self.assertNotIn("g38", groups)


if __name__ == "__main__":
    unittest.main()
