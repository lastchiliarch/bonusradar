"""判重运维脚本：列出疑似重复、把两条合并成一条。"""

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
from scripts import activity_dedupe_ops as ops

NOV_START = 1793462400  # 2026-11-01 00:00 +08
NOV_END = 1796313599  # 2026-11-30 23:59:59 +08


def activity_row(activity_id: int, **overrides):
    base = {
        "id": activity_id,
        "group_id": str(activity_id),
        "title": "农行Visa卡消费满3万元享好礼",
        "banks": ["ABC"],
        "product_ids": ["ALL"],
        "countries": ["CN"],
        "merchants": ["ALL"],
        "regions": ["ALL"],
        "issue_regions": ["ALL"],
        "merchant_regions": ["ALL"],
        "networks": ["ALL"],
        "card_types": ["ALL"],
        "threshold_amount": 30000,
        "discount_amount": 0,
        "frequency": "campaign",
        "reward_form": "discount",
        "scenario": "shopping",
        "status": 1,
        "start_time": NOV_START,
        "end_time": NOV_END,
        "raw_json": {"source_ref": f"wechat:群一:m{activity_id}", "source_group": "群一"},
    }
    base.update(overrides)
    return base


class OpsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = MemoryRepository()
        seed_card_catalog(self.repo)
        self.tmp = tempfile.TemporaryDirectory()
        self.repo.upsert_activity_row(activity_row(1))
        self.repo.upsert_activity_row(activity_row(2, raw_json={"source_ref": "wechat:群二:m2"}))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run_ops(self, *argv: str) -> tuple[int, str]:
        buffer = io.StringIO()
        with mock.patch.dict(os.environ, {"DATABASE_BACKEND": "mysql"}), \
             mock.patch.object(ops, "build_repository", return_value=self.repo), \
             contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(buffer):
            code = ops.main(list(argv))
        return code, buffer.getvalue()

    def test_list_finds_duplicate_pair(self) -> None:
        code, output = self.run_ops("list")
        self.assertEqual(0, code)
        self.assertIn("可直接合并 1 对", output)
        self.assertIn("#1", output)

    def test_list_json_shape(self) -> None:
        code, output = self.run_ops("list", "--json")
        self.assertEqual(0, code)
        pairs = json.loads(output)
        self.assertEqual(1, len(pairs))
        self.assertTrue(pairs[0]["auto"])
        self.assertEqual(1.0, pairs[0]["similarity"])

    def test_merge_preview_does_not_write(self) -> None:
        code, output = self.run_ops(
            "merge", "--keep", "1", "--drop", "2", "--backup-dir", self.tmp.name
        )
        self.assertEqual(0, code)
        self.assertIn("dry-run", output)
        self.assertEqual(2, self.repo.count_activity_rows())

    def test_merge_commit_unions_fields_and_keeps_sources(self) -> None:
        drop = activity_row(2, countries=["HK"], raw_json={"source_ref": "wechat:群二:m2", "source_group": "群二"})
        self.repo.upsert_activity_row(drop)

        code, output = self.run_ops(
            "merge", "--keep", "1", "--drop", "2", "--commit", "--backup-dir", self.tmp.name
        )
        self.assertEqual(0, code, output)
        self.assertEqual(1, self.repo.count_activity_rows())

        kept = self.repo.get_activity_row(1, only_online=False)
        self.assertEqual(["CN", "HK"], list(kept["countries"]))
        sources = kept["raw_json"]["merged_sources"]
        self.assertEqual(2, sources[0]["activity_id"])
        self.assertEqual("wechat:群二:m2", sources[0]["source_ref"])
        backups = list(Path(self.tmp.name).glob("activity-merge-*.json"))
        self.assertEqual(1, len(backups))
        self.assertIn("drop", json.loads(backups[0].read_text(encoding="utf-8")))

    def test_merge_backup_handles_mysql_decimal(self) -> None:
        """MySQL 的 DECIMAL 是 Decimal，备份 JSON 不能因此炸掉。"""

        from decimal import Decimal

        drop = activity_row(2, threshold_amount=Decimal("30000.00"), discount_amount=Decimal("0.00"))
        self.repo.upsert_activity_row(drop)
        code, output = self.run_ops(
            "merge", "--keep", "1", "--drop", "2", "--commit", "--backup-dir", self.tmp.name
        )
        self.assertEqual(0, code, output)
        backups = list(Path(self.tmp.name).glob("activity-merge-*.json"))
        self.assertEqual(1, len(backups))
        payload = json.loads(backups[0].read_text(encoding="utf-8"))
        self.assertEqual("30000.00", payload["drop"]["threshold_amount"])
        # 合并后的 raw_json 必须能直接 JSON 序列化（写库时就是这么做的）
        merged = self.repo.get_activity_row(1, only_online=False)
        json.dumps(merged["raw_json"], ensure_ascii=False)

    def test_merge_refuses_unrelated_rows(self) -> None:
        self.repo.upsert_activity_row(
            activity_row(3, title="建行满1000减50", banks=["CCB"], threshold_amount=1000, discount_amount=50)
        )
        code, output = self.run_ops("merge", "--keep", "1", "--drop", "3")
        self.assertEqual(1, code)
        self.assertIn("--force", output)
        self.assertEqual(3, self.repo.count_activity_rows())

    def test_merge_force_allows_conflicting_rows(self) -> None:
        self.repo.upsert_activity_row(activity_row(3, threshold_amount=20000, discount_amount=30))
        code, output = self.run_ops("merge", "--keep", "1", "--drop", "3", "--dry-run" if False else "--force")
        self.assertEqual(0, code, output)
        self.assertIn("只记差异", output)

    def test_merge_moves_push_dispatches(self) -> None:
        self.repo.record_index_push_dispatch(2, "user_a", None, None)
        code, output = self.run_ops(
            "merge", "--keep", "1", "--drop", "2", "--commit", "--backup-dir", self.tmp.name
        )
        self.assertEqual(0, code, output)
        self.assertIn("挪动推送记录 1 条", output)
        self.assertEqual({1}, self.repo.list_index_push_dispatches("user_a"))

    def test_inferred_window_is_replaced_by_explicit_one(self) -> None:
        keep = activity_row(
            4,
            start_time=1795881600,  # 2026-11-29（兜底）
            raw_json={"time_inferred": {"start_time": "message_day", "end_time": "month_end"}},
        )
        drop = activity_row(5)
        self.repo.upsert_activity_row(keep)
        merged = ops.merge_rows(keep, drop)
        self.assertEqual(NOV_START, int(merged["start_time"]))
        self.assertNotIn("time_inferred", merged["raw_json"])
        self.assertEqual(
            {"start_time": "message_day", "end_time": "month_end"},
            merged["raw_json"]["time_inferred_before_merge"],
        )

    def test_explicit_window_is_kept(self) -> None:
        keep = activity_row(6)
        drop = activity_row(7, start_time=1795881600)
        merged = ops.merge_rows(keep, drop)
        self.assertEqual(NOV_START, int(merged["start_time"]))

    def test_list_skips_different_banks(self) -> None:
        self.repo.upsert_activity_row(activity_row(8, banks=["BOC"], product_ids=["ALL"]))
        code, output = self.run_ops("list", "--json")
        self.assertEqual(0, code)
        pairs = json.loads(output)
        self.assertTrue(all("BOC" not in item["drop"]["banks"] for item in pairs))


if __name__ == "__main__":
    unittest.main()
