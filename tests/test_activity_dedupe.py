"""活动判重：按活动字段判重（发卡行/卡/金额/场景/周期），不按渠道或消息 id。"""

from __future__ import annotations

import unittest

from app.activity_dedupe import (
    ActivityDedupeIndex,
    activity_fingerprint,
    field_conflicts,
    normalize_title,
    same_activity,
    title_similarity,
)

#: 2026-11-01 ~ 2026-11-30（+08）
NOV_WINDOW = {"start_time": 1793462400, "end_time": 1796313599}


def row(**overrides):
    base = {
        "id": 1,
        "title": "农行Visa卡消费满3万元享好礼",
        "banks": ["ABC"],
        "product_ids": ["ALL"],
        "countries": ["CN"],
        "threshold_amount": 30000,
        "discount_amount": 0,
        "frequency": "campaign",
        "reward_form": "discount",
        "scenario": "shopping",
        **NOV_WINDOW,
    }
    base.update(overrides)
    return base


class NormalizeTest(unittest.TestCase):
    def test_title_normalization_ignores_punctuation_and_width(self) -> None:
        self.assertEqual(
            normalize_title("汇立 Welab 扣账卡（全年回赠+加码赏）"),
            normalize_title("汇立welab扣账卡全年回赠加码赏"),
        )

    def test_title_similarity_separates_unrelated_activities(self) -> None:
        self.assertGreater(
            title_similarity("农业银行Visa卡消费满3万元享好礼", "农行Visa卡消费满3万元享好礼"), 0.55
        )
        self.assertLess(title_similarity("建行5倍积分活动", "建行月月刷满1万领80"), 0.4)


class SameActivityTest(unittest.TestCase):
    def test_same_fields_are_same_activity_whatever_the_wording(self) -> None:
        matched, conflicts = same_activity(
            row(), row(id=2, title="农业银行Visa卡消费满30000元享好礼")
        )
        self.assertTrue(matched, conflicts)

    def test_amount_conflict_is_a_different_tier(self) -> None:
        matched, conflicts = same_activity(row(), row(id=2, threshold_amount=20000, discount_amount=100))
        self.assertFalse(matched)
        self.assertIn("threshold_amount", conflicts)

    def test_missing_amount_is_not_a_conflict(self) -> None:
        """一条写了「满200」、另一条没写（库里存 0）→ 不该判成两条。"""

        left = row(title="中国银行APP云网消费满200元得10元立减金", banks=["BOC"], threshold_amount=200)
        right = row(
            id=2,
            title="中国银行APP云网消费达标得10元立减金",
            banks=["BOC"],
            threshold_amount=0,
        )
        matched, conflicts = same_activity(left, right)
        self.assertTrue(matched, conflicts)

    def test_frequency_guess_is_not_a_conflict(self) -> None:
        """frequency 是模型随口猜的，不该把同一条活动挡在门外。"""

        left = row(title="浦发银行66美食周二半价美食券（5折上限50元）", banks=["SPDB"], frequency="weekly")
        right = row(id=2, title="浦发银行66生活周二半价美食券", banks=["SPDB"], frequency="monthly")
        matched, conflicts = same_activity(left, right)
        self.assertTrue(matched, conflicts)

    def test_scenario_conflict_with_low_similarity_is_a_different_activity(self) -> None:
        """「交行最红星期五（加油）」和「（超市）」：字段冲突 + 文案不像 → 不合并。"""

        matched, conflicts = same_activity(
            row(title="交行最红星期五（加油）", banks=["BCM"], threshold_amount=None, discount_amount=None, scenario="fuel"),
            row(id=2, title="交行最红星期五（超市）", banks=["BCM"], threshold_amount=None, discount_amount=None, scenario="grocery"),
        )
        self.assertFalse(matched)
        self.assertIn("scenario", conflicts)

    def test_different_bank_is_never_the_same(self) -> None:
        matched, conflicts = same_activity(row(), row(id=2, banks=["BOC"]))
        self.assertFalse(matched)
        self.assertEqual(["banks"], conflicts)

    def test_window_that_was_inferred_does_not_block(self) -> None:
        """一方时间被兜底（采集月）时不能因为窗口不同就判成两条。"""

        inferred = row(
            id=2,
            start_time=1795046400,  # 2026-11-19
            raw_json={"time_inferred": {"start_time": "message_day", "end_time": "month_end"}},
        )
        matched, conflicts = same_activity(row(start_time=1793462400), inferred)
        self.assertTrue(matched, conflicts)

    def test_disjoint_windows_are_different(self) -> None:
        matched, conflicts = same_activity(
            row(), row(id=2, start_time=1804003200, end_time=1806595199)  # 2027-01
        )
        self.assertFalse(matched)
        self.assertEqual(["window"], conflicts)

    def test_field_match_alone_is_not_enough(self) -> None:
        """字段全兼容但文案差得远 → 不是同一条（同月同行的不同活动）。"""

        left = row(title="中行数币惠游城墙满50减20", banks=["BOC"], threshold_amount=50, discount_amount=20)
        right = row(id=2, title="中行信用卡无门槛领30-45元立减金", banks=["BOC"], threshold_amount=50, discount_amount=20)
        self.assertFalse(same_activity(left, right)[0])

    def test_scalar_conflict_needs_closer_wording(self) -> None:
        left = row(title="中行信用卡无门槛领取30-45元微信立减金", banks=["BOC"], scenario="shopping")
        right = row(id=2, title="中行信用卡无门槛领30-45元微信立减金", banks=["BOC"], scenario="welcome")
        matched, conflicts = same_activity(left, right)
        self.assertIn("scenario", conflicts)
        self.assertTrue(matched, "0.9 相似度 + 仅场景冲突应该合并")

    def test_compatible_sets_wildcard_all(self) -> None:
        self.assertEqual([], field_conflicts(row(product_ids=["ALL"]), row(product_ids=["ABC_VISA"])))
        self.assertEqual([], field_conflicts(row(countries=["HK", "CN"]), row(countries=["CN"])))
        self.assertIn("countries", field_conflicts(row(countries=["CN"]), row(countries=["HK"])))


class FingerprintTest(unittest.TestCase):
    def test_same_row_has_same_fingerprint(self) -> None:
        self.assertEqual(activity_fingerprint(row()), activity_fingerprint(row(id=99)))

    def test_any_field_difference_changes_the_fingerprint(self) -> None:
        base = activity_fingerprint(row())
        self.assertNotEqual(base, activity_fingerprint(row(title="农行Visa卡消费满3万元")))
        self.assertNotEqual(base, activity_fingerprint(row(discount_amount=50)))
        self.assertNotEqual(base, activity_fingerprint(row(end_time=1798905599)))


class DedupeIndexTest(unittest.TestCase):
    def test_identical_row_is_duplicate(self) -> None:
        index = ActivityDedupeIndex([row()])
        match = index.check(row(id=99))
        self.assertEqual("identical", match["duplicate"]["reason"])
        self.assertEqual(1, match["duplicate"]["matched_id"])

    def test_paraphrased_same_activity_is_duplicate(self) -> None:
        index = ActivityDedupeIndex([row()])
        match = index.check(row(id=99, title="农业银行Visa卡消费满30000元享好礼"))
        self.assertIsNotNone(match["duplicate"], match)
        self.assertEqual("same_activity", match["duplicate"]["reason"])

    def test_amount_conflict_is_only_reported(self) -> None:
        index = ActivityDedupeIndex([row()])
        match = index.check(row(id=99, threshold_amount=20000))
        self.assertIsNone(match["duplicate"])
        self.assertEqual(1, len(match["near_duplicates"]))
        self.assertIn("threshold_amount", match["near_duplicates"][0]["conflicts"])

    def test_cross_channel_duplicate_with_all_bank(self) -> None:
        """一个渠道写死了发卡行、另一个写 ALL，也要能认出来。"""

        index = ActivityDedupeIndex([row(banks=["ALL"])])
        match = index.check(row(id=99, banks=["ABC"], title="农行Visa卡消费满3万元享好礼"))
        self.assertIsNotNone(match["duplicate"], match)

    def test_batch_internal_duplicates(self) -> None:
        index = ActivityDedupeIndex()
        index.add(row(id=1))
        self.assertIsNotNone(index.check(row(id=2))["duplicate"])

    def test_json_string_columns_from_mysql(self) -> None:
        stored = row(banks='["ABC"]', product_ids='["ALL"]', countries='["CN"]')
        index = ActivityDedupeIndex([stored])
        self.assertIsNotNone(index.check(row(id=99))["duplicate"])


if __name__ == "__main__":
    unittest.main()
