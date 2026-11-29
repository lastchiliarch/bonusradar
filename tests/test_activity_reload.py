"""索引重载调度：指纹变更检测、失败退避、lifecycle 挂载。"""

from __future__ import annotations

import unittest
from datetime import datetime, timezone

from app.activity_reload import (
    ActivityReloader,
    RowListSource,
    SqlActivitySource,
    build_reloader_from_env,
)


class FakeEngine:
    def __init__(self) -> None:
        self.calls: list[int] = []
        self.rows: list[dict] = []
        self.fail_with: Exception | None = None

    def reload_from_db_rows(self, rows) -> int:
        if self.fail_with:
            raise self.fail_with
        self.rows = list(rows)
        self.calls.append(len(rows))
        return len(rows)

    def stats(self) -> dict:
        return {"row_count": len(self.rows), "built_at": 1, "reload_count": len(self.calls)}


def row(doc_id: int, **kw) -> dict:
    base = {
        "id": doc_id,
        "group_id": f"g{doc_id}",
        "title": f"活动{doc_id}",
        "status": 1,
        "start_time": 1_800_000_000,
        "end_time": 1_800_086_400,
    }
    base.update(kw)
    return base


class ActivityReloaderTest(unittest.TestCase):
    def test_first_round_builds_index_and_unchanged_skips(self):
        engine = FakeEngine()
        reloader = ActivityReloader(engine, RowListSource([row(1), row(2)]))
        self.assertTrue(reloader.run_once(force=True))
        self.assertEqual(engine.calls, [2])
        self.assertFalse(reloader.run_once(), "指纹没变不应重建")
        self.assertEqual(engine.calls, [2])

    def test_changed_rows_trigger_reload(self):
        engine = FakeEngine()
        source = RowListSource([row(1)])
        reloader = ActivityReloader(engine, source)
        reloader.run_once(force=True)
        source.rows = [row(1), row(2)]
        self.assertTrue(reloader.run_once())
        self.assertEqual(engine.calls, [1, 2])

    def test_source_failure_does_not_raise_and_backs_off(self):
        engine = FakeEngine()

        class Broken(RowListSource):
            def fingerprint(self):
                raise RuntimeError("db down")

        reloader = ActivityReloader(engine, Broken([row(1)]), interval_seconds=10)
        base = reloader.sleep_seconds
        self.assertFalse(reloader.run_once())
        self.assertEqual(reloader.stats()["failures"], 1)
        self.assertIn("db down", reloader.stats()["last_error"])
        self.assertGreater(reloader.sleep_seconds, base)

    def test_engine_failure_keeps_last_snapshot(self):
        engine = FakeEngine()
        reloader = ActivityReloader(engine, RowListSource([row(1)]))
        reloader.run_once(force=True)
        engine.fail_with = RuntimeError("index boom")
        self.assertFalse(reloader.run_once(force=True))
        self.assertEqual(engine.rows, [row(1)], "重建失败时旧快照必须保留")

    def test_stats_shape(self):
        engine = FakeEngine()
        reloader = ActivityReloader(engine, RowListSource([]), interval_seconds=15)
        reloader.run_once(force=True)
        stats = reloader.stats()
        self.assertEqual(stats["interval_seconds"], 15)
        self.assertEqual(stats["failures"], 0)
        self.assertEqual(stats["engine"]["row_count"], 0)

    def test_sql_source_uses_fingerprint_and_rows(self):
        seen: list[str] = []

        def fetch_all(sql: str, params: tuple) -> list[dict]:
            seen.append(sql.strip().splitlines()[0])
            if "COUNT(*)" in sql:
                return [{"n": 3, "m": 111, "h": 222}]
            return [row(1), row(2), row(3)]

        source = SqlActivitySource(fetch_all=fetch_all)
        self.assertEqual(source.fingerprint(), (3, 111, 222))
        self.assertEqual(len(source.load_rows()), 3)
        self.assertEqual(len(seen), 2)

    def test_fingerprint_tolerates_datetime_string(self):
        """MySQL 驱动可能把 MAX(updated_at) 回成 datetime 字符串，不能因此让索引停摆。"""
        source = SqlActivitySource(
            fetch_all=lambda sql, params: [{"n": 2, "m": "2026-11-29 02:59:14.000", "h": 123}]
        )
        expected = int(datetime(2026, 11, 29, 2, 59, 14, tzinfo=timezone.utc).timestamp())
        self.assertEqual((2, expected, 123), source.fingerprint())

    def test_fingerprint_tolerates_decimal_epoch(self):
        from decimal import Decimal

        source = SqlActivitySource(
            fetch_all=lambda sql, params: [{"n": 2, "m": Decimal("1795921154.000"), "h": Decimal("123")}]
        )
        self.assertEqual((2, 1795921154, 123), source.fingerprint())

    def test_env_gate_is_off_by_default(self):
        import os

        saved = os.environ.pop("ACTIVITY_INDEX_ENABLED", None)
        try:
            self.assertIsNone(build_reloader_from_env(FakeEngine(), lambda sql, params: []))
        finally:
            if saved is not None:
                os.environ["ACTIVITY_INDEX_ENABLED"] = saved

    def test_env_builds_reloader_when_enabled(self):
        import os

        os.environ["ACTIVITY_INDEX_ENABLED"] = "1"
        os.environ["ACTIVITY_RELOAD_INTERVAL_SECONDS"] = "7"
        try:
            reloader = build_reloader_from_env(FakeEngine(), lambda sql, params: [])
            self.assertIsNotNone(reloader)
            self.assertEqual(reloader.interval, 7)
        finally:
            os.environ.pop("ACTIVITY_INDEX_ENABLED", None)
            os.environ.pop("ACTIVITY_RELOAD_INTERVAL_SECONDS", None)


if __name__ == "__main__":
    unittest.main()
