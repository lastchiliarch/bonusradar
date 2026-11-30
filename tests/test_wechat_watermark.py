"""本地流水线水位：增量读取、回扫上下文、无新消息跳过、状态读写。"""

from __future__ import annotations

import argparse
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from scripts import wechat_activity_ingest as pipeline


def msg(seq: int, timestamp: int) -> dict:
    return {
        "sort_seq": seq,
        "server_id": str(seq),
        "timestamp": timestamp,
        "time": "2026-11-25T10:00:00+08:00",
        "sender_name": "卡友",
        "text": f"消息{seq}",
    }


class WatermarkTest(unittest.TestCase):
    def args(self) -> argparse.Namespace:
        return argparse.Namespace(
            reader_python="python3",
            reader="/tmp/reader.py",
            account=None,
            timezone="Asia/Shanghai",
            context_messages=10,
            latest=200,
            since=None,
            until=None,
        )

    def test_prepare_group_reads_context_plus_new(self) -> None:
        calls = []

        def fake_read(args, group, *, since=None, until=None, latest=None):
            calls.append((since, until, latest))
            if since:
                return {"messages": [msg(3, 300)]}
            if until:
                return {"messages": [msg(1, 100), msg(2, 200)]}
            return {"messages": []}

        watermark = {"last_timestamp": 200, "last_sort_seq": 2, "last_server_id": "2"}
        with mock.patch.object(pipeline, "read_messages", side_effect=fake_read):
            work = pipeline.prepare_group(self.args(), "群一", watermark, use_watermark=True)

        self.assertEqual([3], [item["sort_seq"] for item in work["new"]])
        self.assertEqual([1, 2, 3], [item["sort_seq"] for item in work["messages"]])
        self.assertEqual(3, work["last"]["sort_seq"])

    def test_no_new_messages_returns_empty(self) -> None:
        def fake_read(args, group, *, since=None, until=None, latest=None):
            return {"messages": [msg(2, 200)]}

        watermark = {"last_timestamp": 200, "last_sort_seq": 2, "last_server_id": "2"}
        with mock.patch.object(pipeline, "read_messages", side_effect=fake_read):
            work = pipeline.prepare_group(self.args(), "群一", watermark, use_watermark=True)
        self.assertEqual([], work["new"])
        self.assertEqual([], work["messages"])

    def test_main_skips_when_no_new_messages(self) -> None:
        import contextlib
        import io
        import json
        import os

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            pipeline.save_watermark(
                state_path,
                {"groups": {"群一": {"last_timestamp": 200, "last_sort_seq": 2, "last_server_id": "2"}}},
            )

            def fake_read(args, group, *, since=None, until=None, latest=None):
                return {"messages": [msg(2, 200)]}

            buffer = io.StringIO()
            with mock.patch.dict(os.environ, {"DATABASE_BACKEND": "memory"}), \
                 mock.patch.object(pipeline, "read_messages", side_effect=fake_read), \
                 mock.patch.object(pipeline, "call_llm", side_effect=AssertionError("LLM should not run")), \
                 contextlib.redirect_stdout(buffer):
                code = pipeline.main(
                    [
                        "--group", "群一",
                        "--reader", str(Path(pipeline.__file__)),
                        "--skill-env", "/nonexistent",
                        "--llm-endpoint", "http://x/v1",
                        "--llm-model", "m",
                        "--llm-key", "k",
                        "--state-file", str(state_path),
                        "--ambiguous-log", str(Path(tmp) / "ambiguous.jsonl"),
                    ]
                )
            self.assertEqual(0, code)
            report = json.loads(buffer.getvalue())
            self.assertEqual("no_new_messages", report["skipped"])
            self.assertEqual(0, report["candidates"].__len__())

    def test_state_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            state = {"groups": {"群一": {"last_timestamp": 200, "last_sort_seq": 2, "last_server_id": "2"}}}
            pipeline.save_watermark(path, state)
            self.assertEqual(state, pipeline.load_watermark(path))

    def test_missing_state_file_is_empty(self) -> None:
        self.assertEqual({"groups": {}}, pipeline.load_watermark("/tmp/not-exist-watermark.json"))


if __name__ == "__main__":
    unittest.main()
