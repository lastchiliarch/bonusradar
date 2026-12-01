"""本地微信活动流水线：多群读取、LLM JSON 解析、dry-run/commit、去重。"""

from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.card_catalog_seed import seed_card_catalog
from app.memory_repository import MemoryRepository
from scripts import wechat_activity_ingest as pipeline


def fake_reader(group: str, messages=None):
    return {
        "group": {"name": group},
        "messages": messages
        or [
            {
                "sort_seq": 1,
                "server_id": f"{group}-m1",
                "time": "2027-01-25T10:00:00+08:00",
                "sender_name": "卡友A",
                "text": "建行满1000减50，到11月30日",
            }
        ],
    }


FAKE_LLM = json.dumps(
    {
        "activities": [
            {
                "title": "建行满1000减50",
                "banks": ["ccb"],
                "product_ids": ["ccb_platinum"],
                "countries": ["CN"],
                "regions": ["ALL"],
                "issue_regions": ["ALL"],
                "merchant_regions": ["ALL"],
                "threshold_amount": 1000,
                "discount_amount": 50,
                "frequency": "once",
                "max_times": 1,
                "start_time": "2027-01-20T00:00:00+08:00",
                "end_time": "2027-01-30T23:59:59+08:00",
                "source_message_ids": ["m1"],
                "evidence": "建行满1000减50",
            }
        ]
    },
    ensure_ascii=False,
)

#: 两个群各报一条**不同**的活动，用来验证多群正常链路（同一个类里另有
#: 「同一条活动被两个群重复上报」的用例）。
GROUP_LLM = {
    "群一": json.loads(FAKE_LLM),
    "群二": json.loads(FAKE_LLM),
}
GROUP_LLM["群二"]["activities"][0].update(
    {"title": "建行满2000减100", "threshold_amount": 2000, "discount_amount": 100, "evidence": "建行满2000减100"}
)


def llm_per_group(group_payloads: dict[str, dict]):
    """按 prompt 里的「群：X」返回该群的活动，模拟真实的逐群抽取。"""

    def responder(_args, messages):
        text = messages[-1]["content"]
        for group, payload in group_payloads.items():
            if f"群：{group}" in text:
                return json.dumps(payload, ensure_ascii=False)
        return json.dumps(next(iter(group_payloads.values())), ensure_ascii=False)

    return responder


class WechatActivityPipelineTest(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = MemoryRepository()
        seed_card_catalog(self.repo)
        self.tmp = tempfile.TemporaryDirectory()
        self.output = Path(self.tmp.name) / "report.json"
        self.env = mock.patch.dict(os.environ, {"DATABASE_BACKEND": "memory"})
        self.env.start()

    def tearDown(self) -> None:
        self.env.stop()
        self.tmp.cleanup()

    def run_pipeline(self, *extra: str, llm=None, messages=None) -> tuple[int, dict]:
        responder = llm if llm is not None else llm_per_group(GROUP_LLM)
        if not callable(responder):
            fixed = responder
            responder = lambda _args, _messages: fixed  # noqa: E731
        buffer = io.StringIO()
        with mock.patch.object(pipeline, "MemoryRepository", return_value=self.repo), \
             mock.patch.object(pipeline, "read_group_messages", side_effect=lambda args, group: fake_reader(group, messages)), \
             mock.patch.object(pipeline, "call_llm", side_effect=responder), \
             contextlib.redirect_stdout(buffer):
            code = pipeline.main(
                [
                    "--group", "群一",
                    "--group", "群二",
                    "--llm-endpoint", "http://127.0.0.1:9/v1",
                    "--llm-model", "test-model",
                    "--llm-key", "test-key",
                    "--skill-env", "/nonexistent",
                    "--no-watermark",
                    "--output", str(self.output),
                    "--ambiguous-log", str(Path(self.tmp.name) / "ambiguous.jsonl"),
                    *extra,
                ]
            )
        return code, json.loads(self.output.read_text(encoding="utf-8"))

    def test_multi_group_dry_run(self) -> None:
        code, report = self.run_pipeline()
        self.assertEqual(0, code)
        self.assertTrue(report["dry_run"])
        self.assertEqual(2, len(report["groups"]))
        self.assertEqual(2, report["candidates"].__len__())
        self.assertEqual(2, report["ingest"]["imported"])
        self.assertEqual(0, report["ingest"]["rejected"].__len__())
        self.assertEqual(0, self.repo.count_activity_rows())

    def test_same_activity_from_two_groups_imports_once(self) -> None:
        """两个群报同一条活动（标题措辞不同）→ 只入库一条，另一个记为 same_activity。"""

        payload = json.loads(FAKE_LLM)
        payload["activities"][0].update({"title": "农业银行满1000减50", "banks": ["农行"]})
        other = json.loads(FAKE_LLM)
        other["activities"][0].update({"title": "农行满1000减50", "banks": ["ABC"]})

        code, report = self.run_pipeline("--commit", llm=llm_per_group({"群一": payload, "群二": other}))
        self.assertEqual(0, code, report)
        self.assertEqual(2, len(report["candidates"]))
        self.assertEqual(1, report["ingest"]["imported"])
        self.assertEqual(1, len(report["duplicates"]))
        self.assertEqual("same_activity", report["duplicates"][0]["reason"])
        self.assertEqual(1, self.repo.count_activity_rows())

    def test_commit_writes_and_dedupes(self) -> None:
        code, report = self.run_pipeline("--commit")
        self.assertEqual(0, code)
        self.assertEqual(2, report["ingest"]["imported"])
        self.assertEqual(2, self.repo.count_activity_rows())

        code, second = self.run_pipeline("--commit")
        self.assertEqual(0, code)
        self.assertEqual(2, len(second["duplicates"]))
        self.assertEqual(0, second["ingest"]["imported"])
        self.assertEqual(2, self.repo.count_activity_rows())

    def test_missing_times_fall_back_to_message_day_and_month_end(self) -> None:
        """模型没给时间时：采集当天 00:00:00 → 当月底 23:59:59，并标记来源。"""

        messages = [
            {
                "sort_seq": 1,
                "server_id": "m1",
                "timestamp": pipeline.to_unix("2027-01-19T14:00:00+08:00", "Asia/Shanghai"),
                "time": "2027-01-19T14:00:00+08:00",
                "sender_name": "卡友A",
                "text": "中行满30减10，被扫就减",
            }
        ]
        llm = json.dumps(
            {
                "activities": [
                    {
                        "title": "中行满30减10",
                        "banks": ["中行"],
                        "countries": ["CN"],
                        "source_message_ids": ["m1"],
                        "evidence": "中行满30减10，被扫就减",
                    }
                ]
            },
            ensure_ascii=False,
        )
        code, report = self.run_pipeline("--commit", llm=llm, messages=messages)
        self.assertEqual(0, code, report)
        self.assertEqual([], report["ingest"]["rejected"])
        self.assertEqual(1, report["ingest"]["imported"])
        self.assertEqual(1, report["groups"][0]["time_inferred"])
        self.assertEqual(1, len(report["duplicates"]))

        rows = self.repo.load_activity_rows()
        self.assertEqual(1, len(rows))
        for row in rows:
            self.assertEqual(
                pipeline.to_unix("2027-01-19T00:00:00+08:00", "Asia/Shanghai"), int(row["start_time"])
            )
            self.assertEqual(
                # 1 月有 31 天：兜底的「月底」是 01-31 23:59:59
                pipeline.to_unix("2027-01-31T23:59:59+08:00", "Asia/Shanghai"), int(row["end_time"])
            )
            raw = row["raw_json"]
            raw = json.loads(raw) if isinstance(raw, str) else raw
            self.assertEqual(
                {"start_time": "message_day", "end_time": "month_end"}, raw["time_inferred"]
            )

    def test_model_supplied_times_are_kept(self) -> None:
        code, report = self.run_pipeline("--commit")
        self.assertEqual(0, code, report)
        for row in self.repo.load_activity_rows():
            raw = row["raw_json"]
            raw = json.loads(raw) if isinstance(raw, str) else raw
            self.assertNotIn("time_inferred", raw)
            self.assertEqual(
                pipeline.to_unix("2027-01-20T00:00:00+08:00", "Asia/Shanghai"), int(row["start_time"])
            )

    def test_region_codes_are_normalized(self) -> None:
        llm = json.dumps(
            {
                "activities": [
                    {
                        "title": "上海农行信用卡月消费3万元返50元E卡",
                        "banks": ["农行"],
                        "countries": ["CN"],
                        "issue_regions": ["3100"],
                        "merchant_regions": ["310000"],
                        "start_time": "2027-01-11T00:00:00+08:00",
                        "end_time": "2027-01-30T23:59:59+08:00",
                        "source_message_ids": ["m1"],
                    }
                ]
            },
            ensure_ascii=False,
        )
        code, report = self.run_pipeline("--commit", llm=llm)
        self.assertEqual(0, code, report)
        self.assertEqual([], report["invalid"])
        self.assertEqual(1, report["ingest"]["imported"])
        normalized = {(note["value"], note["normalized"]) for note in report["region_notes"]}
        self.assertIn(("3100", "31"), normalized)
        self.assertIn(("310000", "31"), normalized)
        for row in self.repo.load_activity_rows():
            issue = row["issue_regions"]
            issue = json.loads(issue) if isinstance(issue, str) else issue
            self.assertEqual(["31"], list(issue))

    def test_to_unix_and_message_lines(self) -> None:
        self.assertEqual(
            1800338400, pipeline.to_unix("2027-01-19T14:00:00+08:00", "Asia/Shanghai")
        )
        lines = pipeline.message_lines(fake_reader("群一")["messages"])
        self.assertIn("卡友A", lines[0][1])
        self.assertIn("[群一-m1]", lines[0][1])

    def test_bank_and_card_short_names_are_resolved(self) -> None:
        llm = json.dumps(
            {
                "activities": [
                    {
                        "title": "建行龙卡白活动",
                        "banks": ["建行"],
                        "product_ids": ["龙卡白"],
                        "countries": ["CN"],
                        "regions": ["ALL"],
                        "issue_regions": ["ALL"],
                        "merchant_regions": ["ALL"],
                        "threshold_amount": 1000,
                        "discount_amount": 50,
                        "start_time": "2027-01-20T00:00:00+08:00",
                        "end_time": "2027-01-30T00:00:00+08:00",
                        "source_message_ids": ["m1"],
                    }
                ]
            },
            ensure_ascii=False,
        )
        code, report = self.run_pipeline(llm=llm)
        self.assertEqual(0, code, report)
        self.assertEqual([], report["catalog_plan"]["products"])
        self.assertEqual(1, report["ingest"]["imported"])
        self.assertEqual([], report["ingest"]["unknown_product_ids"])

    def test_missing_card_is_auto_created(self) -> None:
        llm = json.dumps(
            {
                "activities": [
                    {
                        "title": "建行大山白活动",
                        "banks": ["建设银行"],
                        "product_ids": ["建行大山白"],
                        "countries": ["CN"],
                        "regions": ["ALL"],
                        "issue_regions": ["ALL"],
                        "merchant_regions": ["ALL"],
                        "networks": ["UNIONPAY"],
                        "card_types": ["CREDIT"],
                        "min_level_weight": 30,
                        "threshold_amount": 1000,
                        "discount_amount": 80,
                        "start_time": "2027-01-20T00:00:00+08:00",
                        "end_time": "2027-01-30T00:00:00+08:00",
                        "source_message_ids": ["m1"],
                    }
                ]
            },
            ensure_ascii=False,
        )

        code, preview = self.run_pipeline(llm=llm)
        self.assertEqual(0, code, preview)
        planned = preview["catalog_plan"]["products"]
        self.assertEqual(1, len(planned))
        self.assertEqual("ccb", planned[0]["issuer_code"])
        self.assertIsNone(self.repo.get_card_product(planned[0]["code"]))

        code, committed = self.run_pipeline("--commit", llm=llm)
        self.assertEqual(0, code, committed)
        product = self.repo.get_card_product(planned[0]["code"])
        self.assertIsNotNone(product)
        self.assertEqual("建行大山白", product.alias)
        self.assertEqual("ccb", product.issuer_code)
        self.assertEqual("platinum", product.level_code)

    def test_ambiguous_bank_is_reported(self) -> None:
        from app.models import CreateIssuerCommand

        self.repo.upsert_issuer(
            CreateIssuerCommand(code="hsbc2", name="汇丰银行", country_code="CN")
        )
        llm = json.dumps(
            {
                "activities": [
                    {
                        "title": "汇丰活动",
                        "banks": ["汇丰"],
                        "product_ids": ["hsbc_hk_pulse"],
                        "countries": ["ALL"],
                        "regions": ["ALL"],
                        "issue_regions": ["ALL"],
                        "merchant_regions": ["ALL"],
                        "start_time": "2027-01-20T00:00:00+08:00",
                        "end_time": "2027-01-30T00:00:00+08:00",
                        "source_message_ids": ["m1"],
                    }
                ]
            },
            ensure_ascii=False,
        )
        code, report = self.run_pipeline(llm=llm)
        self.assertEqual(0, code)
        self.assertEqual(2, len(report["ambiguous"]), "两个群各一条歧义")
        record = report["ambiguous"][0]
        self.assertEqual("banks", record["field"])
        self.assertEqual(("hsbc", "hsbc2"), tuple(record["candidates"]))
        self.assertEqual(0, report["ingest"]["imported"])
        log_file = Path(self.tmp.name) / "ambiguous.jsonl"
        self.assertTrue(log_file.exists())
        self.assertEqual(2, len(log_file.read_text(encoding="utf-8").splitlines()))

    def test_no_auto_cards_skips_row_with_unknown_card(self) -> None:
        """--no-auto-cards 时解析不出卡的行单条跳过，不拖累其它活动入库。"""
        llm = json.dumps(
            {
                "activities": [
                    {
                        "title": "新卡活动",
                        "banks": ["建行"],
                        "product_ids": ["建行大山白"],
                        "countries": ["CN"],
                        "start_time": "2027-01-20T00:00:00+08:00",
                        "end_time": "2027-01-30T00:00:00+08:00",
                        "source_message_ids": ["m1"],
                    }
                ]
            },
            ensure_ascii=False,
        )
        code, report = self.run_pipeline("--no-auto-cards", llm=llm)
        self.assertEqual(0, code)
        self.assertEqual([], report["catalog_plan"]["products"])
        self.assertEqual(0, report["ingest"]["imported"])
        skipped = report["skipped_rows"]
        self.assertEqual(len(skipped), len(report["candidates"]))
        self.assertIn("product_ids:建行大山白", skipped[0]["missing"])

    def test_unresolvable_row_does_not_block_the_batch(self) -> None:
        """一条卡名找不到发卡行时，其它活动仍然入库（远端 strict_catalog 会整批拒）。"""

        payload = json.loads(FAKE_LLM)
        broken = {
            "title": "万事达世界之际匹配携程金钻",
            "banks": ["ALL"],
            "product_ids": ["万事达世界之际"],
            "countries": ["CN"],
            "start_time": "2027-01-30T00:00:00+08:00",
            "end_time": "2027-01-30T23:59:59+08:00",
            # 来源消息 id 必须与已有活动不同，否则会先被 source_ref 当成同一条
            "source_message_ids": ["m2"],
        }
        payload["activities"].append(broken)
        code, report = self.run_pipeline("--commit", llm=json.dumps(payload, ensure_ascii=False))
        self.assertEqual(0, code, report)
        self.assertEqual(2, len(report["skipped_rows"]))
        self.assertEqual("万事达世界之际匹配携程金钻", report["skipped_rows"][0]["title"])
        self.assertEqual([], report["errors"], "跳过的行不算错误，否则水位永远不前进")
        self.assertGreaterEqual(report["ingest"]["imported"], 1)
        titles = [row["title"] for row in self.repo.load_activity_rows()]
        self.assertNotIn("万事达世界之际匹配携程金钻", titles)

    def test_model_supplied_id_is_ignored(self) -> None:
        row = pipeline.normalize_candidate(
            {
                "id": 1,
                "group_id": "evil",
                "title": "活动",
                "start_time": "2027-01-20T00:00:00+08:00",
                "end_time": "2027-01-30T00:00:00+08:00",
                "source_message_ids": ["m1"],
            },
            group="群一",
            timezone_name="Asia/Shanghai",
            model="m",
        )
        self.assertNotIn("id", row)
        self.assertNotIn("group_id", row)

    def test_parse_llm_json_accepts_code_fence(self) -> None:
        items = pipeline.parse_llm_json("```json\n" + FAKE_LLM + "\n```")
        self.assertEqual("建行满1000减50", items[0]["title"])


if __name__ == "__main__":
    unittest.main()


class OneMessageManyActivitiesTest(unittest.TestCase):
    """一条消息里列出多个活动时，不能因为 source_ref 相同被丢掉。"""

    def test_two_activities_in_one_message_both_import(self) -> None:
        from scripts import wechat_activity_ingest as pipeline

        message_ids = ["m1"]
        first = pipeline.normalize_candidate(
            {
                "title": "浦发银行66美食周二半价券",
                "banks": ["SPDB"],
                "threshold_amount": 66,
                "discount_amount": 33,
                "source_message_ids": message_ids,
            },
            group="群一",
            timezone_name="Asia/Shanghai",
            model="test",
        )
        second = pipeline.normalize_candidate(
            {
                "title": "兴业银行6元喝饮品",
                "banks": ["CIB"],
                "threshold_amount": 6,
                "discount_amount": 6,
                "source_message_ids": message_ids,
            },
            group="群一",
            timezone_name="Asia/Shanghai",
            model="test",
        )
        self.assertNotEqual(
            first["raw_json"]["source_ref"],
            second["raw_json"]["source_ref"],
            "同一条消息里的不同活动必须有不同的 source_ref",
        )

    def test_same_activity_reextracted_keeps_the_same_ref(self) -> None:
        from scripts import wechat_activity_ingest as pipeline

        payload = {
            "title": "浦发银行66美食周二半价券",
            "banks": ["SPDB"],
            "threshold_amount": 66,
            "discount_amount": 33,
            "source_message_ids": ["m1"],
        }
        left = pipeline.normalize_candidate(
            dict(payload), group="群一", timezone_name="Asia/Shanghai", model="test"
        )
        right = pipeline.normalize_candidate(
            dict(payload), group="群一", timezone_name="Asia/Shanghai", model="other-model"
        )
        self.assertEqual(left["raw_json"]["source_ref"], right["raw_json"]["source_ref"])


class CardLevelTokenTest(unittest.TestCase):
    """「Visa Infinite」「万事达世界之极」是卡等级，不该当成卡产品把整行丢掉。"""

    def test_level_token_becomes_network_and_level(self) -> None:
        from app.card_catalog_seed import seed_card_catalog
        from app.memory_repository import MemoryRepository
        from scripts import wechat_activity_ingest as pipeline

        repo = MemoryRepository()
        seed_card_catalog(repo)
        rows = [
            {
                "id": 1,
                "title": "Visa 卡免费领取一年旅行 eSIM",
                "banks": ["ALL"],
                "product_ids": ["Visa Infinite", "Visa Platinum"],
                "networks": ["ALL"],
                "countries": ["CN"],
                "start_time": 1798732800,
                "end_time": 1801411199,
                # 真实场景里这条来自一条活动推送，正文里有入口
                "raw_json": {"source_group": "群一", "evidence": "在指定 App 内发消息即可免费领取一年旅行 eSIM"},
            }
        ]
        planned = pipeline.plan_catalog(rows, repo)
        self.assertEqual([], planned["skipped"])
        self.assertEqual(["ALL"], rows[0]["product_ids"])
        self.assertEqual(["VISA"], rows[0]["networks"])
        self.assertEqual(50, rows[0]["min_level_weight"])
        self.assertTrue(any("card_level" in str(note.get("how", "")) for note in planned["notes"]))

    def test_unknown_card_name_still_skips(self) -> None:
        from app.card_catalog_seed import seed_card_catalog
        from app.memory_repository import MemoryRepository
        from scripts import wechat_activity_ingest as pipeline

        repo = MemoryRepository()
        seed_card_catalog(repo)
        rows = [
            {
                "id": 1,
                "title": "某个说不清的卡活动",
                "banks": ["ALL"],
                "product_ids": ["某种不存在的联名卡"],
                "countries": ["CN"],
                "start_time": 1798732800,
                "end_time": 1801411199,
                "raw_json": {"source_group": "群一"},
            }
        ]
        planned = pipeline.plan_catalog(rows, repo)
        self.assertEqual(1, len(planned["skipped"]))


class VagueActivityGuardTest(unittest.TestCase):
    """说不清「哪家银行/平台」或「怎么参与」的活动不入库。"""

    def setUp(self) -> None:
        from app.card_catalog_seed import seed_card_catalog
        from app.memory_repository import MemoryRepository

        self.repo = MemoryRepository()
        seed_card_catalog(self.repo)

    def plan(self, **overrides):
        from scripts import wechat_activity_ingest as pipeline

        row = {
            "id": 1,
            "title": "农行信用卡消费满2万元返30元刷卡金",
            "banks": ["ABC"],
            "product_ids": ["ALL"],
            "networks": ["ALL"],
            "merchants": ["ALL"],
            "countries": ["CN"],
            "threshold_amount": 20000,
            "discount_amount": 30,
            "start_time": 1798732800,
            "end_time": 1801411199,
            "raw_json": {"source_group": "群一", "evidence": "农行APP报名后消费满2万返30"},
        }
        row.update(overrides)
        return pipeline.plan_catalog([row], self.repo), row

    def test_vague_chat_line_is_skipped(self) -> None:
        planned, row = self.plan(
            title="微信支付满1万返30",
            banks=["ALL"],
            threshold_amount=10000,
            discount_amount=30,
            raw_json={"source_group": "群一", "evidence": "1万微信给30还没舍得刷"},
        )
        self.assertEqual(1, len(planned["skipped"]))
        self.assertEqual("vague:no_how", planned["skipped"][0]["reason"])
        self.assertTrue(row.get("_skip"))

    def test_activity_without_subject_is_skipped(self) -> None:
        planned, _ = self.plan(
            title="消费满1万返50",
            banks=["ALL"],
            raw_json={"source_group": "群一", "evidence": "满1万返50，链接见群公告"},
        )
        self.assertEqual(1, len(planned["skipped"]))
        self.assertEqual("vague:no_subject", planned["skipped"][0]["reason"])

    def test_platform_promo_with_how_is_kept(self) -> None:
        planned, row = self.plan(
            title="支付宝单笔消费满10000元返50元（邀约）",
            banks=["ALL"],
            raw_json={"source_group": "群一", "evidence": "（邀约）支付宝单笔消费满10000元返50元；能领了"},
        )
        self.assertEqual([], planned["skipped"])
        self.assertFalse(row.get("_skip"))

    def test_bank_activity_with_entry_is_kept(self) -> None:
        planned, _ = self.plan()
        self.assertEqual([], planned["skipped"])


class ExpiredAndBootstrapTest(unittest.TestCase):
    """已结束的活动不入池；首次接入只取最近 N 天。"""

    def setUp(self) -> None:
        from app.card_catalog_seed import seed_card_catalog
        from app.memory_repository import MemoryRepository

        self.repo = MemoryRepository()
        seed_card_catalog(self.repo)

    def test_expired_activity_is_skipped(self) -> None:
        from scripts import wechat_activity_ingest as pipeline

        row = {
            "id": 1,
            "title": "农行云游神州送好礼",
            "banks": ["ABC"],
            "product_ids": ["ALL"],
            "networks": ["ALL"],
            "merchants": ["ALL"],
            "countries": ["CN"],
            "threshold_amount": 0,
            "discount_amount": 0,
            "start_time": 1790812800,  # 2026-10-01
            "end_time": 1793491199,  # 2026-10-31
            "raw_json": {"source_group": "群一", "evidence": "农行云游神州送好礼，APP报名"},
        }
        planned = pipeline.plan_catalog([dict(row)], self.repo)
        self.assertEqual(1, len(planned["skipped"]))
        self.assertEqual("expired", planned["skipped"][0]["reason"])

    def test_future_activity_is_kept(self) -> None:
        from scripts import wechat_activity_ingest as pipeline

        row = {
            "id": 1,
            "title": "农行2027年开门红满1万返50",
            "banks": ["ABC"],
            "product_ids": ["ALL"],
            "networks": ["ALL"],
            "merchants": ["ALL"],
            "countries": ["CN"],
            "threshold_amount": 10000,
            "discount_amount": 50,
            "start_time": 1800000000,
            "end_time": 1802591999,
            "raw_json": {"source_group": "群一", "evidence": "农行APP报名，满1万返50"},
        }
        planned = pipeline.plan_catalog([dict(row)], self.repo)
        self.assertEqual([], planned["skipped"])

    def test_bootstrap_drops_old_history(self) -> None:
        from unittest import mock

        import time as _time

        from scripts import wechat_activity_ingest as pipeline

        now = int(_time.time())
        messages = [
            {"server_id": "old", "sort_seq": 1, "timestamp": now - 40 * 86400, "content": "十月的旧活动"},
            {"server_id": "new", "sort_seq": 2, "timestamp": now - 3600, "content": "今天的新活动"},
        ]
        args = pipeline.parse_args(["--group", "群一", "--latest", "300", "--bootstrap-days", "2"])
        with mock.patch.object(pipeline, "read_messages", return_value={"messages": messages}):
            work = pipeline.prepare_group(args, "群一", None, use_watermark=True)
        self.assertEqual(["new"], [m["server_id"] for m in work["messages"]])
        self.assertEqual(1, work["history_dropped"])
