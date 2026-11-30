"""专属读取 app 的请求校验：能力边界靠这些规则守住。"""

from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ENTRY = Path(__file__).resolve().parents[1] / "deploy/reader-app/activity_entry.py"
SPEC = importlib.util.spec_from_file_location("bonusradar_reader_entry", ENTRY)
assert SPEC and SPEC.loader
entry = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(entry)

GROUPS = ["和宇哥一起薅港卡羊毛", "京东商城刷卡"]


class PolicyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "reader-policy.json"
        self.patch = mock.patch.object(entry, "POLICY_FILE", self.path)
        self.patch.start()

    def tearDown(self) -> None:
        self.patch.stop()
        self.tmp.cleanup()

    def write_policy(self, payload) -> None:
        self.path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    def test_missing_policy_file_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            entry.load_groups()

    def test_policy_must_be_exact_shape(self) -> None:
        for bad in ({}, {"groups": []}, {"groups": "群"}, {"groups": GROUPS, "extra": 1}, {"groups": [1]}):
            self.write_policy(bad)
            with self.assertRaises(ValueError):
                entry.load_groups()

    def test_policy_rejects_too_many_or_too_long_groups(self) -> None:
        self.write_policy({"groups": [f"群{i}" for i in range(21)]})
        with self.assertRaises(ValueError):
            entry.load_groups()
        self.write_policy({"groups": ["长" * 65]})
        with self.assertRaises(ValueError):
            entry.load_groups()

    def test_valid_policy_is_read(self) -> None:
        self.write_policy({"groups": GROUPS})
        self.assertEqual(GROUPS, entry.load_groups())


class RequestValidationTest(unittest.TestCase):
    def test_latest_only(self) -> None:
        parsed = entry.validate_request({"group": GROUPS[0], "latest": 300}, GROUPS)
        self.assertEqual({"group": GROUPS[0], "since": None, "until": None, "latest": 300}, parsed)

    def test_until_with_latest(self) -> None:
        parsed = entry.validate_request(
            {"group": GROUPS[0], "until": "2026-11-30T23:59:59+08:00", "latest": 10}, GROUPS
        )
        self.assertIsNotNone(parsed["until"])
        self.assertEqual(10, parsed["latest"])

    def test_window(self) -> None:
        parsed = entry.validate_request(
            {
                "group": GROUPS[0],
                "since": "2026-11-30T00:00:00+08:00",
                "until": "2026-11-30T23:59:59+08:00",
            },
            GROUPS,
        )
        self.assertIsNone(parsed["latest"])
        self.assertGreater(parsed["until"], parsed["since"])

    def test_rejects_unknown_group(self) -> None:
        with self.assertRaises(ValueError):
            entry.validate_request({"group": "别的群", "latest": 1}, GROUPS)

    def test_rejects_group_prefix_or_wildcard(self) -> None:
        for value in ("京东", "京东商城刷卡🚘", "*", "京东商城刷卡 "):
            with self.assertRaises(ValueError):
                entry.validate_request({"group": value, "latest": 1}, GROUPS)

    def test_rejects_extra_fields(self) -> None:
        with self.assertRaises(ValueError):
            entry.validate_request({"group": GROUPS[0], "latest": 1, "account": "wxid_x"}, GROUPS)

    def test_rejects_out_of_range_latest(self) -> None:
        for value in (0, -1, 1501, "10", 1.5, True):
            with self.assertRaises(ValueError):
                entry.validate_request({"group": GROUPS[0], "latest": value}, GROUPS)

    def test_rejects_bad_span(self) -> None:
        with self.assertRaises(ValueError):
            entry.validate_request(
                {
                    "group": GROUPS[0],
                    "since": "2026-11-01T00:00:00+08:00",
                    "until": "2026-11-30T00:00:00+08:00",
                },
                GROUPS,
            )

    def test_rejects_naive_or_foreign_timezone(self) -> None:
        for since in ("2026-11-30T00:00:00", "2026-11-30T00:00:00+00:00"):
            with self.assertRaises(ValueError):
                entry.validate_request(
                    {"group": GROUPS[0], "since": since, "until": "2026-11-30T23:59:59+08:00"},
                    GROUPS,
                )

    def test_rejects_since_with_latest(self) -> None:
        with self.assertRaises(ValueError):
            entry.validate_request(
                {"group": GROUPS[0], "since": "2026-11-30T00:00:00+08:00", "latest": 10}, GROUPS
            )

    def test_requires_some_selector(self) -> None:
        with self.assertRaises(ValueError):
            entry.validate_request({"group": GROUPS[0]}, GROUPS)


class GroupResolutionTest(unittest.TestCase):
    class FakeReader:
        def __init__(self, rows):
            self.rows = rows

        def groups(self, query, limit=20):  # noqa: ARG002
            return self.rows

    def test_exact_display_name_wins(self) -> None:
        reader = self.FakeReader(
            [{"username": "a@chatroom", "display_name": "京东商城刷卡🚘"}, {"username": "a@chatroom", "display_name": "京东商城刷卡"}]
        )
        self.assertEqual(
            ("a@chatroom", "京东商城刷卡"), entry.resolve_group_username(reader, "京东商城刷卡")
        )

    def test_unique_partial_match_tolerates_suffix(self) -> None:
        reader = self.FakeReader([{"username": "b@chatroom", "display_name": "京东商城刷卡🚘"}])
        self.assertEqual(
            ("b@chatroom", "京东商城刷卡🚘"), entry.resolve_group_username(reader, "京东商城刷卡")
        )

    def test_ambiguous_or_missing_match_fails(self) -> None:
        ambiguous = self.FakeReader(
            [
                {"username": "c@chatroom", "display_name": "京东商城刷卡🚘"},
                {"username": "d@chatroom", "display_name": "京东商城刷卡备用"},
            ]
        )
        with self.assertRaises(ValueError):
            entry.resolve_group_username(ambiguous, "京东商城刷卡")
        with self.assertRaises(ValueError):
            entry.resolve_group_username(self.FakeReader([]), "京东商城刷卡")


if __name__ == "__main__":
    unittest.main()
