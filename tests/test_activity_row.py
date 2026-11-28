"""activity 行契约：填充流程的唯一入口。"""

from __future__ import annotations

import json
import unittest

from app.activity_row import (
    ActivityRowError,
    RejectedRow,
    coerce_activity_row,
    split_valid_rows,
    validate_activity_row,
)

BASE = {
    "id": 1,
    "group_id": "g1",
    "title": "建行满1000减50",
    "start_time": 1_800_000_000,
    "end_time": 1_800_000_000 + 86_400,
}


class ActivityRowContractTest(unittest.TestCase):
    def test_minimal_row_gets_defaults(self):
        row = coerce_activity_row(dict(BASE))
        self.assertEqual(row["regions"], ["ALL"])
        self.assertEqual(row["issue_regions"], ["ALL"])
        self.assertEqual(row["merchant_regions"], ["ALL"])
        self.assertEqual(row["countries"], ["CN"])
        self.assertEqual(row["quota_status"], ["UNKNOWN"])
        self.assertEqual(row["audience"], ["ALL"])
        self.assertEqual(row["frequency"], "once")

    def test_missing_required_field_rejected(self):
        row = dict(BASE)
        row.pop("title")
        errors = validate_activity_row(row)
        self.assertTrue(any(e.startswith("title") for e in errors))
        with self.assertRaises(ActivityRowError):
            coerce_activity_row(row)

    def test_empty_array_rejected(self):
        """空数组在 tantivy 里不产生 term，必须显式写 ['ALL']。"""
        row = dict(BASE, regions=[])
        self.assertTrue(any("空数组" in e for e in validate_activity_row(row)))

    def test_end_before_start_rejected(self):
        row = dict(BASE, start_time=10, end_time=5)
        self.assertTrue(any("end_time" in e for e in validate_activity_row(row)))

    def test_p2_fields_have_defaults(self):
        row = coerce_activity_row(dict(BASE))
        self.assertEqual("OTHER", row["scenario"])
        self.assertEqual("LOW", row["risk_level"])
        self.assertIsNone(row["stack_group"])
        self.assertFalse(row["need_location_change"])

    def test_p2_bad_values_are_rejected(self):
        row = dict(BASE, scenario="vip", risk_level="extreme", stack_group="x" * 65)
        errors = validate_activity_row(row)
        self.assertTrue(any(e.startswith("scenario") for e in errors))
        self.assertTrue(any(e.startswith("risk_level") for e in errors))
        self.assertTrue(any(e.startswith("stack_group") for e in errors))

    def test_need_location_change_accepts_bool_like_input(self):
        self.assertTrue(coerce_activity_row(dict(BASE, need_location_change="是"))["need_location_change"])
        self.assertTrue(coerce_activity_row(dict(BASE, need_location_change=1))["need_location_change"])
        self.assertFalse(coerce_activity_row(dict(BASE, need_location_change="0"))["need_location_change"])

    def test_unknown_region_code_is_rejected(self):
        """地区码写错必须是错误，不能变成一条永远匹配不中的活动。"""
        row = dict(BASE, regions=["驻马店地区"], issue_regions=["99"], merchant_regions=["SZ"])
        errors = validate_activity_row(row)
        self.assertTrue(any(e.startswith("regions") for e in errors))
        self.assertTrue(any(e.startswith("issue_regions") for e in errors))
        self.assertTrue(any(e.startswith("merchant_regions") for e in errors))

    def test_unknown_enum_is_rejected(self):
        """枚举拼错必须报错，不能静默降级——否则会产出一条永久匹配不到的活动。"""
        row = dict(BASE, audience="vip", quota_status="exhausted")
        errors = validate_activity_row(row)
        self.assertTrue(any(e.startswith("audience") for e in errors))
        self.assertTrue(any(e.startswith("quota_status") for e in errors))
        with self.assertRaises(ActivityRowError):
            coerce_activity_row(row)

    def test_json_string_columns(self):
        row = coerce_activity_row(
            dict(
                BASE,
                regions=json.dumps(["41", "4101"]),
                banks=json.dumps(["CCB"]),
                raw_json=json.dumps({"description": "x"}),
            )
        )
        self.assertEqual(row["regions"], ["41", "4101"])
        self.assertEqual(row["banks"], ["CCB"])
        self.assertEqual(row["raw_json"], {"description": "x"})

    def test_three_region_fields_are_independent(self):
        row = coerce_activity_row(
            dict(BASE, issue_regions=["41"], regions=["42", "4201"], merchant_regions=["4201", "4211"])
        )
        self.assertEqual(row["issue_regions"], ["41"])
        self.assertEqual(row["regions"], ["42", "4201"])
        self.assertEqual(row["merchant_regions"], ["4201", "4211"])

    def test_monthly_value_is_derived(self):
        row = coerce_activity_row(
            dict(BASE, discount_amount=10, frequency="weekly", max_times=4)
        )
        self.assertEqual(row["monthly_value"], 160.0)

    def test_explicit_monthly_value_wins(self):
        row = coerce_activity_row(dict(BASE, discount_amount=10, monthly_value=999))
        self.assertEqual(row["monthly_value"], 999.0)

    def test_lottery_uses_expected_value_via_discount_amount(self):
        """抽奖类必须把期望值填进 discount_amount，不能用面额上限。"""
        row = coerce_activity_row(
            dict(BASE, reward_form="LOTTERY", discount_amount=6.0, discount_max=188.0,
                 frequency="daily", max_times=1)
        )
        self.assertEqual(row["reward_form"], "lottery")
        # 日限1次 × 30 天 × 期望值 6 元；max_times 是「每个周期内次数」，不是「一个月总次数」
        self.assertEqual(row["monthly_value"], 180.0)


class SplitValidRowsTest(unittest.TestCase):
    def test_splits_and_keeps_reasons(self):
        bad_enum = dict(BASE, id=2, audience="vip")
        bad_time = dict(BASE, id=3, start_time=100, end_time=50)
        valid, rejected = split_valid_rows([dict(BASE, id=1), bad_enum, bad_time])
        self.assertEqual([row["id"] for row in valid], [1])
        self.assertEqual(len(rejected), 2)
        self.assertIsInstance(rejected[0], RejectedRow)
        self.assertTrue(any("audience" in e for e in rejected[0].errors))
        self.assertTrue(any("end_time" in e for e in rejected[1].errors))

    def test_bad_row_is_not_dropped_silently(self):
        """被拒的行必须带着原始 payload，才能落进 activity_rejected 排查。"""
        _, rejected = split_valid_rows([dict(BASE, id=9, title="")])
        self.assertEqual(rejected[0].payload["id"], 9)
        self.assertTrue(rejected[0].errors)


if __name__ == "__main__":
    unittest.main()
