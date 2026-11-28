"""活动匹配引擎回归：用 2026-11-21~28 两个群的真实活动做夹具。

夹具来源见 docs/activity-dimension-model.md 附录 A/B。
重点不是覆盖率，而是「不该推给谁」——旧的一维卡匹配在这批数据上
precision 只有 48%，全部误报来自地区/分行/邀约。
"""

from __future__ import annotations

import json
import unittest

try:  # tantivy 是可选运行时依赖
    import tantivy  # noqa: F401

    HAS_TANTIVY = True
except ImportError:  # pragma: no cover
    HAS_TANTIVY = False

from app.activity_matcher import ActivityMatchEngine, MatchContext, UserCard

NOW = 1_800_000_000
DAY = 86_400


def act(doc_id, group_id, title, **kw):
    row = {
        "id": doc_id,
        "group_id": group_id,
        "title": title,
        "status": 1,
        "merchants": ["ALL"],
        "countries": ["CN"],
        "regions": ["ALL"],
        "issue_regions": ["ALL"],
        "merchant_regions": ["ALL"],
        "banks": ["ALL"],
        "networks": ["ALL"],
        "card_types": ["CREDIT"],
        "product_ids": ["ALL"],
        "audience": "all",
        "quota_status": "fresh",
        "min_level_weight": 0,
        "threshold_amount": 0.0,
        "discount_amount": 10.0,
        "frequency": "once",
        "max_times": 1,
        "start_time": NOW - DAY,
        "end_time": NOW + 30 * DAY,
        "raw_json": {},
    }
    row.update(kw)
    return row


ACTIVITIES = [
    # --- 全国 / 无地区约束 ---
    act(1, "g_icbc_ali", "工行信用卡支付宝满20000随机减30-128",
        banks=["ICBC"], product_ids=["ICBC_PLATINUM"], threshold_amount=20000.0,
        discount_amount=30.0, discount_max=128.0, monthly_value=79.0),
    act(2, "g_abc_up", "农行信用卡云闪付满1000立减50",
        banks=["ABC"], product_ids=["ABC_PLATINUM"], threshold_amount=1000.0,
        discount_amount=50.0, monthly_value=50.0),
    act(3, "g_bocom_king", "交行王者之战 1000档",
        banks=["BOCOM"], product_ids=["BOCOM_PLATINUM"], threshold_amount=160000.0,
        discount_amount=1000.0, monthly_value=1000.0),
    act(4, "g_bocom_king", "交行王者之战 200档",
        banks=["BOCOM"], product_ids=["BOCOM_PLATINUM"], threshold_amount=35000.0,
        discount_amount=200.0, monthly_value=200.0),
    act(5, "g_bocom_king", "交行王者之战 50档",
        banks=["BOCOM"], product_ids=["BOCOM_PLATINUM"], threshold_amount=21000.0,
        discount_amount=50.0, monthly_value=50.0),
    act(6, "g_ccb_points", "建行龙积分兑京东E卡",
        banks=["CCB"], product_ids=["CCB_PLATINUM"], discount_amount=10.0, monthly_value=20.0),
    act(7, "g_cib_fuel", "兴业中石油300-20",
        banks=["CIB"], product_ids=["CIB_PLATINUM"], threshold_amount=300.0,
        discount_amount=20.0, frequency="weekly", max_times=4, monthly_value=80.0),
    # --- 约束 1：卡的发卡地 ---
    act(8, "g_icbc_sz", "苏州工行 500-88（砂之船）",
        banks=["ICBC"], product_ids=["ICBC_PLATINUM"], issue_regions=["SZ"],
        merchant_regions=["SZ"], threshold_amount=500.0, discount_amount=88.0, monthly_value=88.0),
    act(9, "g_ccb_gy", "贵阳建行 5000-30",
        banks=["CCB"], product_ids=["CCB_PLATINUM"], issue_regions=["GY"],
        threshold_amount=5000.0, discount_amount=30.0, monthly_value=30.0),
    act(10, "g_ccb_ha", "河南建行 支付宝收款 5000-10 各3次",
        banks=["CCB"], product_ids=["CCB_PLATINUM"], issue_regions=["HA"],
        threshold_amount=5000.0, discount_amount=54.0, max_times=3, monthly_value=54.0),
    act(11, "g_abc_tj", "天津农行 还款5000-10",
        banks=["ABC"], product_ids=["ABC_PLATINUM"], issue_regions=["TJ"],
        threshold_amount=5000.0, discount_amount=10.0),
    act(12, "g_abc_gz", "广州农行 10000-10（月20+次）",
        banks=["ABC"], product_ids=["ABC_PLATINUM"], issue_regions=["GZ"],
        threshold_amount=10000.0, discount_amount=10.0, max_times=20, monthly_value=200.0),
    act(14, "g_icbc_sh", "上海工行 1元购50元微信立减金",
        banks=["ICBC"], product_ids=["ICBC_PLATINUM"], issue_regions=["SH"],
        discount_amount=49.0, monthly_value=49.0),
    # --- 约束 2：人的所在地 ---
    act(16, "g_cib_hn", "湖南兴业 高端卡返现（12月）",
        banks=["CIB"], product_ids=["CIB_PLATINUM"], regions=["HN"], audience="invite_only",
        discount_amount=200.0),
    # --- 约束 2 + 约束 3 同时存在（单字段方案表达不了这条） ---
    act(20, "g_ceb_wh", "武汉光大 中石油随机减11.8-38.8",
        banks=["CEB"], product_ids=["CEB_PLATINUM"], regions=["HB"],
        merchant_regions=["WH", "HG", "HS", "JZ", "XY", "YC"],
        threshold_amount=200.0, discount_amount=25.0, frequency="weekly", max_times=2,
        monthly_value=200.0),
    # --- 约束 3：商户所在地（人不受限） ---
    act(13, "g_icbc_hebei", "河北中石油 50-10",
        banks=["ICBC"], product_ids=["ICBC_PLATINUM"], merchant_regions=["HE"],
        threshold_amount=50.0, discount_amount=10.0),
    # --- 新户 / 名额 / 有效期 ---
    act(15, "g_cib_welcome", "兴业白金开卡礼 300+270+400",
        banks=["CIB"], product_ids=["CIB_PLATINUM"], audience="new", discount_amount=970.0),
    act(17, "g_ceb_gone", "光大 加油200-10", banks=["CEB"], product_ids=["CEB_PLATINUM"],
        threshold_amount=200.0, discount_amount=10.0, quota_status="gone"),
    act(18, "g_ccb_expired", "建行 已结束活动", banks=["CCB"], product_ids=["CCB_PLATINUM"],
        start_time=NOW - 10 * DAY, end_time=NOW - DAY),
    # --- 网络 / 等级 ---
    act(21, "g_mc_oversea", "万事达世界卡 海淘返现", networks=["MC"],
        product_ids=["SPDB_AE_PLATINUM"], min_level_weight=40, threshold_amount=500.0,
        discount_amount=80.0),
]

USERS = [
    ("上海-A", "SH", ["ICBC_PLATINUM", "CMB_CLASSIC_PLATINUM", "ABC_PLATINUM"]),
    ("苏州-B", "SZ", ["ICBC_PLATINUM", "ABC_PLATINUM"]),
    ("广州-C", "GZ", ["ABC_PLATINUM", "CITIC_PLATINUM"]),
    ("武汉-D", "WH", ["BOCOM_PLATINUM", "SPDB_AE_PLATINUM", "CEB_PLATINUM"]),
    ("北京-E", "BJ", ["CITIC_PLATINUM", "CMBC_PLATINUM"]),
    ("成都-F", "CD", ["ABC_PLATINUM", "CIB_PLATINUM"]),
    ("贵阳-H", "GY", ["CCB_PLATINUM"]),
    ("杭州-J", "HZ", ["CCB_PLATINUM", "SPDB_AE_PLATINUM"]),
    ("郑州-K", "ZZ", ["CCB_PLATINUM"]),
    ("长沙-L", "CS", ["ABC_PLATINUM", "CIB_PLATINUM"]),
]

CITY_PROVINCE = {
    "SH": "SH", "SZ": "JS", "GZ": "GD", "WH": "HB", "BJ": "BJ", "CD": "SC",
    "GY": "GZ", "HZ": "ZJ", "ZZ": "HA", "CS": "HN",
}
CITY_BANK = {
    "ICBC_PLATINUM": "ICBC", "CMB_CLASSIC_PLATINUM": "CMB", "ABC_PLATINUM": "ABC",
    "CITIC_PLATINUM": "CITIC", "BOCOM_PLATINUM": "BOCOM", "SPDB_AE_PLATINUM": "SPDB",
    "CEB_PLATINUM": "CEB", "CMBC_PLATINUM": "CMBC", "CIB_PLATINUM": "CIB",
    "PAB_PLATINUM": "PAB", "CCB_PLATINUM": "CCB",
}
CARD_NETWORK = {
    "ICBC_PLATINUM": "UNIONPAY", "CMB_CLASSIC_PLATINUM": "VISA", "ABC_PLATINUM": "UNIONPAY",
    "CITIC_PLATINUM": "VISA", "BOCOM_PLATINUM": "MC", "SPDB_AE_PLATINUM": "AMEX",
    "CEB_PLATINUM": "UNIONPAY", "CMBC_PLATINUM": "UNIONPAY", "CIB_PLATINUM": "UNIONPAY",
    "PAB_PLATINUM": "UNIONPAY", "CCB_PLATINUM": "UNIONPAY",
}
LEVEL = {
    "ICBC_PLATINUM": 30, "CMB_CLASSIC_PLATINUM": 30, "ABC_PLATINUM": 30,
    "CITIC_PLATINUM": 30, "BOCOM_PLATINUM": 30, "SPDB_AE_PLATINUM": 40,
    "CEB_PLATINUM": 30, "CMBC_PLATINUM": 30, "CIB_PLATINUM": 30,
    "PAB_PLATINUM": 30, "CCB_PLATINUM": 30,
}


def build_cards(city, product_ids, issue_region="__city__"):
    """``issue_region`` 默认按持卡城市填写（模拟用户已选填）。"""
    if issue_region == "__city__":
        issue_region = city
    return [
        UserCard(
            card_id=f"{city}-{pid}",
            card_name=pid,
            country="CN",
            regions=(CITY_PROVINCE[city], city),
            bank=CITY_BANK[pid],
            network=CARD_NETWORK[pid],
            card_type="CREDIT",
            level_weight=LEVEL[pid],
            product_id=pid,
            issue_region=issue_region,
        )
        for pid in product_ids
    ]


@unittest.skipUnless(HAS_TANTIVY, "tantivy 未安装")
class ActivityMatchEngineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = ActivityMatchEngine()
        cls.engine.reload_from_db_rows(ACTIVITIES)

    def groups(self, cards, **kw):
        return [r["group_id"] for r in self.engine.match(MatchContext(cards=cards, now_ts=NOW, **kw))]

    def match(self, user, **kw):
        name, city, pids = user
        return self.groups(build_cards(city, pids), **kw)

    # -- 硬误报回归 -------------------------------------------------------

    def test_no_hard_false_positive(self):
        """卡的发卡地 / 人的所在地 / 邀约 / 新户 / 名额 / 有效期 都不允许推错人。"""
        expectations = {
            "g_icbc_sz": {"苏州-B"},      # 卡必须是苏州分行发的
            "g_ccb_gy": {"贵阳-H"},
            "g_ccb_ha": {"郑州-K"},       # 省域分行：郑州卡的候选集含 HA
            "g_abc_tj": set(),            # 没有天津卡的持有者
            "g_abc_gz": {"广州-C"},
            "g_icbc_sh": {"上海-A"},
            "g_cib_hn": set(),            # 邀约制，默认标签里没有 INVITE_ONLY
            "g_cib_welcome": set(),       # 新户活动
            "g_ceb_gone": set(),          # 名额已耗尽
            "g_ccb_expired": set(),       # 已过有效期
            "g_mc_oversea": set(),        # 无 MC 且等级够的卡
        }
        for group_id, expected in expectations.items():
            actual = {name for name, city, pids in [(u[0], u[1], u[2]) for u in USERS]
                      if group_id in self.match((name, city, pids))}
            self.assertEqual(actual, expected, f"{group_id}: 期望 {expected}，实际 {actual}")

    def test_province_branch_hits_city_card(self):
        """省级分行活动必须命中省内任意城市的卡——旧实现这里静默 0 命中。"""
        self.assertIn("g_ccb_ha", self.match(("郑州-K", "ZZ", ["CCB_PLATINUM"])))
        self.assertNotIn("g_ccb_ha", self.match(("杭州-J", "HZ", ["CCB_PLATINUM"])))

    # -- 三个地区约束的独立性 ---------------------------------------------

    def test_card_issued_elsewhere_matches_issue_activity(self):
        """人在广州、卡是河南分行发的：应命中河南建行，不应命中广州农行。"""
        cards = build_cards("GZ", ["CCB_PLATINUM"], issue_region="HA")
        groups = self.groups(cards)
        self.assertIn("g_ccb_ha", groups)
        cards_abc = build_cards("GZ", ["ABC_PLATINUM"], issue_region="HA")
        self.assertNotIn("g_abc_gz", self.groups(cards_abc))

    def test_user_region_and_merchant_region_are_independent(self):
        """a08 同时有「人限湖北」和「店限武汉6市」两个约束。"""
        cards = build_cards("WH", ["CEB_PLATINUM"])
        # 店在武汉：命中且无提示
        hits = self.engine.match(
            MatchContext(cards=cards, now_ts=NOW, merchant="CNPC", merchant_region="WH")
        )
        wh = next(r for r in hits if r["group_id"] == "g_ceb_wh")
        self.assertEqual(wh["warnings"], [])
        # 店在北京（代充）：仍然命中，但带提示
        hits = self.engine.match(
            MatchContext(cards=cards, now_ts=NOW, merchant="CNPC", merchant_region="BJ")
        )
        wh = next(r for r in hits if r["group_id"] == "g_ceb_wh")
        self.assertTrue(wh["warnings"], "商户地区不满足时应给出提示而不是静默排除")

    def test_merchant_region_is_display_only_without_query_region(self):
        """河北中石油：活动填 merchant_regions，无查询输入时只展示不判定。"""
        hits = self.engine.match(MatchContext(cards=build_cards("BJ", ["ICBC_PLATINUM"]), now_ts=NOW))
        hebei = next(r for r in hits if r["group_id"] == "g_icbc_hebei")
        self.assertEqual(hebei["merchant_regions"], ["HE"])
        self.assertEqual(hebei["warnings"], [])

    def test_issue_region_unset_means_all(self):
        """用户没填发卡地 → 命中全部发卡地活动，但置信度降级。"""
        cards = build_cards("SH", ["ICBC_PLATINUM"], issue_region=None)
        hits = self.engine.match(MatchContext(cards=cards, now_ts=NOW))
        groups = {r["group_id"]: r for r in hits}
        self.assertIn("g_icbc_sz", groups, "未填发卡地 = 不限，会命中苏州工行活动")
        self.assertEqual(groups["g_icbc_sz"]["confidence"], "degraded")
        filled = build_cards("SH", ["ICBC_PLATINUM"], issue_region="SH")
        self.assertNotIn("g_icbc_sz", self.groups(filled))

    # -- 价值与聚合 -------------------------------------------------------

    def test_tier_selection_uses_monthly_value(self):
        hits = self.engine.match(MatchContext(cards=build_cards("WH", ["BOCOM_PLATINUM"]), now_ts=NOW))
        king = next(r for r in hits if r["group_id"] == "g_bocom_king")
        self.assertEqual(king["tier_count"], 3)
        self.assertEqual([t["threshold_amount"] for t in king["tiers"]], [21000.0, 35000.0, 160000.0])

    def test_pay_amount_filters_unreachable_tiers(self):
        hits = self.engine.match(
            MatchContext(cards=build_cards("WH", ["BOCOM_PLATINUM"]), pay_amount=40000.0, now_ts=NOW)
        )
        king = next(r for r in hits if r["group_id"] == "g_bocom_king")
        self.assertEqual(king["tier_count"], 2)
        self.assertEqual(king["discount_amount"], 200.0)

    def test_ranking_is_monthly_value(self):
        """广州农行单次 10 元但月 20 次 = 200 元，应排在单次 50 元之上。"""
        order = self.match(("广州-C", "GZ", ["ABC_PLATINUM"]))
        self.assertLess(order.index("g_abc_gz"), order.index("g_abc_up"))

    # -- 数据健壮性 -------------------------------------------------------

    def test_json_string_columns_are_coerced(self):
        """pymysql 返回 str；不解析会被按字符拆开写进索引。"""
        engine = ActivityMatchEngine()
        raw = act(99, "g_raw", "建行满1000减50", banks=["CCB"], product_ids=["CCB_PLATINUM"])
        row = {k: (json.dumps(v) if isinstance(v, (list, dict)) else v) for k, v in raw.items()}
        engine.reload_from_db_rows([row])
        hits = engine.match(
            MatchContext(cards=build_cards("GY", ["CCB_PLATINUM"]), pay_amount=1200.0, now_ts=NOW)
        )
        self.assertIn("g_raw", [h["group_id"] for h in hits])
        self.assertIsInstance(engine._snapshot.activity_map[99]["raw_json"], dict)

    def test_invite_only_requires_tag(self):
        groups = self.groups(
            build_cards("CS", ["CIB_PLATINUM"]),
            audience_tags=frozenset({"EXISTING", "INVITE_ONLY"}),
        )
        self.assertIn("g_cib_hn", groups)

    def test_new_customer_audience(self):
        cards = build_cards("CD", ["CIB_PLATINUM"])
        new_user = self.groups(cards, audience_tags=frozenset({"NEW"}))
        old_user = self.groups(cards, audience_tags=frozenset({"EXISTING"}))
        self.assertIn("g_cib_welcome", new_user)
        self.assertNotIn("g_cib_welcome", old_user)
        self.assertIn("g_cib_fuel", old_user, "audience=ALL 的活动对所有人可见")

    # -- 中文关键词 -------------------------------------------------------

    def test_chinese_keyword_filters_title(self):
        cards = build_cards("SH", ["ICBC_PLATINUM", "ABC_PLATINUM"])
        everything = set(self.groups(cards))
        hit = set(self.groups(cards, keyword="立减"))
        self.assertIn("g_abc_up", hit, "「满1000立减50」应命中「立减」")
        self.assertIn("g_icbc_sh", hit, "「1元购50元微信立减金」应命中「立减」")
        self.assertNotIn("g_icbc_ali", hit, "「随机减」不含「立减」")
        self.assertLess(len(hit), len(everything))

    def test_chinese_keyword_multi_char(self):
        cards = build_cards("WH", ["CEB_PLATINUM", "CIB_PLATINUM"])
        hit = set(self.groups(cards, keyword="中石油"))
        self.assertIn("g_ceb_wh", hit)
        self.assertIn("g_cib_fuel", hit)

    def test_keyword_without_match_returns_empty(self):
        cards = build_cards("SH", ["ICBC_PLATINUM"])
        self.assertEqual(self.groups(cards, keyword="不存在的词"), [])

    def test_empty_keyword_is_ignored(self):
        cards = build_cards("SH", ["ICBC_PLATINUM"])
        self.assertEqual(self.groups(cards), self.groups(cards, keyword="   "))

    # -- 分页 -------------------------------------------------------------

    def test_pagination_walks_all_groups_without_duplicates(self):
        """group 聚合会让每页条数不确定，游标必须能无重复地走完全集。"""
        ctx = MatchContext(
            cards=build_cards("SH", ["ICBC_PLATINUM", "CMB_CLASSIC_PLATINUM", "ABC_PLATINUM"]),
            now_ts=NOW,
        )
        full = [r["group_id"] for r in self.engine.match(ctx)]
        self.assertGreater(len(full), 2)

        seen, cursor, pages = [], None, 0
        while True:
            page = self.engine.match_page(ctx, page_size=2, cursor=cursor)
            seen.extend(r["group_id"] for r in page["items"])
            self.assertEqual(page["total"], len(full))
            pages += 1
            cursor = page["next_cursor"]
            if not cursor:
                break
            self.assertLess(pages, 20, "游标没有收敛")
        self.assertEqual(seen, full, "分页顺序与聚合顺序必须一致")
        self.assertEqual(len(seen), len(set(seen)), "不允许重复")
        self.assertEqual(pages, (len(full) + 1) // 2)

    def test_invalid_cursor_raises(self):
        ctx = MatchContext(cards=build_cards("WH", ["BOCOM_PLATINUM"]), now_ts=NOW)
        with self.assertRaises(ValueError):
            self.engine.match_page(ctx, page_size=2, cursor="not-a-cursor")

    def test_page_carries_index_metadata(self):
        ctx = MatchContext(cards=build_cards("WH", ["BOCOM_PLATINUM"]), now_ts=NOW)
        page = self.engine.match_page(ctx, page_size=2)
        self.assertEqual(page["index_rows"], len(ACTIVITIES))
        self.assertEqual(page["index_built_at"], self.engine.built_at)

    def test_stats_are_exposed(self):
        stats = self.engine.stats()
        self.assertEqual(stats["row_count"], len(ACTIVITIES))
        self.assertGreaterEqual(stats["reload_count"], 1)
        self.assertGreater(stats["last_reload_ms"], 0)


if __name__ == "__main__":
    unittest.main()
