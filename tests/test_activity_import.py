"""新 activity 表的写入契约：校验、不合格行落库、幂等。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from app.activity_import import import_activity_rows, load_rows_from_file
from app.memory_repository import MemoryRepository


def row(doc_id: int = 1, **kw) -> dict:
    base = {
        "id": doc_id,
        "group_id": f"g{doc_id}",
        "title": "建行满1000减50",
        "status": 1,
        "merchants": ["ALL"],
        "countries": ["CN"],
        "regions": ["ALL"],
        "issue_regions": ["ALL"],
        "merchant_regions": ["ALL"],
        "banks": ["ccb_cn"],
        "networks": ["ALL"],
        "card_types": ["CREDIT"],
        "product_ids": ["ccb_platinum"],
        "min_level_weight": 30,
        "threshold_amount": 1000,
        "discount_amount": 50,
        "frequency": "monthly",
        "max_times": 1,
        "start_time": 1_800_000_000,
        "end_time": 1_800_086_400,
        "raw_json": {"summary": "建行信用卡满 1000 减 50"},
    }
    base.update(kw)
    return base


class ActivityImportTest(unittest.TestCase):
    def setUp(self) -> None:
        self.repository = MemoryRepository()

    def test_valid_row_is_written(self) -> None:
        result = import_activity_rows(self.repository, [row()])
        self.assertEqual(1, result.imported)
        self.assertEqual([], result.rejected)
        self.assertEqual(1, self.repository.count_activity_rows())
        stored = self.repository.get_activity_row(1)
        self.assertIsNotNone(stored)
        self.assertEqual("建行满1000减50", stored["title"])

    def test_invalid_row_goes_to_rejected_table(self) -> None:
        """「活动填了却没上线」必须能查到原因，不能静默丢弃。"""
        result = import_activity_rows(
            self.repository,
            [row(1), row(2, title="", regions=["SZ"])],
        )
        self.assertEqual(1, result.imported)
        self.assertEqual(1, len(result.rejected))
        self.assertEqual(1, self.repository.count_activity_rows())
        self.assertEqual(1, len(self.repository.activity_rejected_rows))
        rejected = self.repository.activity_rejected_rows[0]
        self.assertEqual("2", rejected["source_id"])
        self.assertTrue(any(error.startswith("title") for error in rejected["errors"]))
        self.assertTrue(any(error.startswith("regions") for error in rejected["errors"]))
        self.assertEqual("", rejected["payload"]["title"])

    def test_dry_run_does_not_write(self) -> None:
        result = import_activity_rows(self.repository, [row(1), row(2, title="")], dry_run=True)
        self.assertTrue(result.dry_run)
        self.assertEqual(1, result.imported)
        self.assertEqual(1, len(result.rejected))
        self.assertEqual(0, self.repository.count_activity_rows())
        self.assertEqual([], self.repository.activity_rejected_rows)

    def test_reimport_is_idempotent(self) -> None:
        import_activity_rows(self.repository, [row(1)])
        import_activity_rows(self.repository, [row(1, title="建行满1000减60", discount_amount=60)])
        self.assertEqual(1, self.repository.count_activity_rows())
        stored = self.repository.get_activity_row(1)
        self.assertEqual("建行满1000减60", stored["title"])
        self.assertEqual(60.0, stored["discount_amount"])

    def test_load_json_array_and_jsonl(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            array_path = Path(tmp) / "rows.json"
            array_path.write_text(json.dumps([row(1)], ensure_ascii=False), encoding="utf-8")
            self.assertEqual([1], [item["id"] for item in load_rows_from_file(array_path)])

            jsonl_path = Path(tmp) / "rows.jsonl"
            jsonl_path.write_text(
                "\n".join(
                    [
                        json.dumps(row(1), ensure_ascii=False),
                        "# 注释行会被跳过",
                        json.dumps(row(2), ensure_ascii=False),
                    ]
                ),
                encoding="utf-8",
            )
            self.assertEqual([1, 2], [item["id"] for item in load_rows_from_file(jsonl_path)])


if __name__ == "__main__":
    unittest.main()
