"""地区码白名单（GB/T 2260 省市两级）。"""

from __future__ import annotations

import unittest

from app.regions import (
    RegionCodeError,
    city_options,
    is_region_code,
    normalize_region,
    province_of,
    province_options,
    region_label,
    region_payload,
    user_region_candidates,
    validate_issue_region,
    validate_user_region,
)


class RegionCodeTest(unittest.TestCase):
    def test_code_passes_through(self):
        self.assertEqual(normalize_region("41"), "41")
        self.assertEqual(normalize_region("4101"), "4101")
        self.assertEqual(normalize_region(" 41 "), "41")

    def test_chinese_name_is_resolved(self):
        """前端和运营都按中文填，接口层不该让调用方自己拼码。"""
        self.assertEqual(normalize_region("河南"), "41")
        self.assertEqual(normalize_region("河南省"), "41")
        self.assertEqual(normalize_region("郑州"), "4101")
        self.assertEqual(normalize_region("郑州市"), "4101")

    def test_municipality_name_resolves_to_province_first(self):
        self.assertEqual(normalize_region("北京"), "11")
        self.assertEqual(normalize_region("上海"), "31")

    def test_empty_means_unset(self):
        self.assertIsNone(normalize_region(None))
        self.assertIsNone(normalize_region("  "))

    def test_unknown_value_is_rejected(self):
        with self.assertRaises(RegionCodeError):
            normalize_region("驻马店地区分部")
        with self.assertRaises(RegionCodeError):
            normalize_region("99")

    def test_region_label_and_province_of(self):
        self.assertEqual(region_label("4101"), "郑州市")
        self.assertEqual(province_of("4101"), "41")
        self.assertEqual(province_of("41"), "41")
        self.assertIsNone(province_of("99"))

    def test_options_and_payload(self):
        provinces = province_options()
        self.assertGreaterEqual(len(provinces), 31)
        self.assertIn({"code": "41", "label": "河南省"}, provinces)
        cities = city_options("41")
        self.assertIn({"code": "4101", "label": "郑州市"}, cities)
        self.assertEqual(city_options("99"), [])

        payload = region_payload()
        self.assertEqual(payload["provinces"], provinces)
        self.assertTrue(payload["cities"]["41"])


class UserRegionTest(unittest.TestCase):
    def test_candidates_keep_province_first(self):
        """匹配引擎依赖第一位是省，注册/账户接口传什么顺序都不能变。"""
        self.assertEqual(user_region_candidates("41", "4101"), ("41", "4101"))
        self.assertEqual(user_region_candidates("41", None), ("41",))
        self.assertEqual(user_region_candidates(None, "4101"), ("41", "4101"))
        self.assertEqual(user_region_candidates(None, None), ())
        self.assertEqual(user_region_candidates("", ""), ())

    def test_city_must_belong_to_province(self):
        with self.assertRaises(RegionCodeError):
            validate_user_region("32", "4101")

    def test_issue_region_accepts_province_or_city(self):
        self.assertEqual(validate_issue_region("3205"), "3205")
        self.assertEqual(validate_issue_region("江苏"), "32")
        self.assertIsNone(validate_issue_region(""))
        with self.assertRaises(RegionCodeError):
            validate_issue_region("苏州工业园区")

    def test_is_region_code(self):
        self.assertTrue(is_region_code("41"))
        self.assertTrue(is_region_code("4101"))
        self.assertFalse(is_region_code("ALL"))
        self.assertFalse(is_region_code("CN"))


if __name__ == "__main__":
    unittest.main()
