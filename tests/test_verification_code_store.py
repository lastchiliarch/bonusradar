from __future__ import annotations

import os
import sqlite3
import unittest
from unittest.mock import patch

from app.account_support import (
    MySQLVerificationCodeStore,
    SQLiteVerificationCodeStore,
    VerificationCodeRecord,
    create_verification_code_store_from_env,
)


def build_record(code_hash: str = "a" * 64) -> VerificationCodeRecord:
    return VerificationCodeRecord(
        email="user@example.com",
        scene="register",
        code_hash=code_hash,
        expires_at="2026-05-01T10:00:00.000+00:00",
        attempt_count=0,
        consumed_at=None,
        last_sent_at="2026-05-01T09:50:00.000+00:00",
        locked_at=None,
    )


class SQLiteVerificationCodeStoreTest(unittest.TestCase):
    def setUp(self) -> None:
        self.connection = sqlite3.connect(":memory:")
        self.connection.row_factory = sqlite3.Row
        self.store = SQLiteVerificationCodeStore(self.connection)

    def tearDown(self) -> None:
        self.connection.close()

    def test_save_get_increment_consume_and_delete_code(self) -> None:
        self.store.save_code(build_record())

        loaded = self.store.get_active_code("user@example.com", "register")
        self.assertIsNotNone(loaded)
        assert loaded is not None
        self.assertEqual(loaded.email, "user@example.com")
        self.assertEqual(loaded.attempt_count, 0)

        self.assertEqual(self.store.increment_attempts("user@example.com", "register"), 1)
        locked_attempts = self.store.increment_attempts(
            "user@example.com",
            "register",
            locked_at="2026-05-01T09:51:00.000+00:00",
        )
        self.assertEqual(locked_attempts, 2)
        loaded = self.store.get_active_code("user@example.com", "register")
        assert loaded is not None
        self.assertEqual(loaded.locked_at, "2026-05-01T09:51:00.000+00:00")

        self.store.mark_consumed("user@example.com", "register", "2026-05-01T09:52:00.000+00:00")
        loaded = self.store.get_active_code("user@example.com", "register")
        assert loaded is not None
        self.assertEqual(loaded.consumed_at, "2026-05-01T09:52:00.000+00:00")

        self.store.delete_codes("user@example.com", "register")
        self.assertIsNone(self.store.get_active_code("user@example.com", "register"))

    def test_save_code_replaces_previous_record(self) -> None:
        self.store.save_code(build_record("a" * 64))
        self.store.save_code(build_record("b" * 64))

        loaded = self.store.get_active_code("user@example.com", "register")
        assert loaded is not None
        self.assertEqual(loaded.code_hash, "b" * 64)
        self.assertEqual(loaded.attempt_count, 0)

    def test_factory_defaults_to_sqlite_store(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            store = create_verification_code_store_from_env(self.connection)
        self.assertIsInstance(store, SQLiteVerificationCodeStore)


class FakeMySQLCursor:
    def __init__(self, connection: "FakeMySQLConnection", dictionary: bool = False) -> None:
        self.connection = connection
        self.dictionary = dictionary
        self.fetchone_value = None

    def execute(self, sql: str, params=None) -> None:
        self.connection.executed.append((" ".join(sql.split()), params, self.dictionary))

    def fetchone(self):
        return self.fetchone_value

    def close(self) -> None:
        return None


class FakeMySQLConnection:
    def __init__(self) -> None:
        self.executed = []
        self.commit_count = 0
        self.close_count = 0
        self.ping_count = 0
        self.fail_next_ping = False

    def ping(self, reconnect: bool = False, attempts: int = 1, delay: int = 0) -> None:
        self.ping_count += 1
        if self.fail_next_ping:
            self.fail_next_ping = False
            raise RuntimeError("connection lost")

    def cursor(self, dictionary: bool = False) -> FakeMySQLCursor:
        return FakeMySQLCursor(self, dictionary=dictionary)

    def commit(self) -> None:
        self.commit_count += 1

    def close(self) -> None:
        self.close_count += 1


class MySQLVerificationCodeStoreTest(unittest.TestCase):
    def test_save_code_uses_mysql_upsert_and_datetime_values(self) -> None:
        connection = FakeMySQLConnection()
        store = MySQLVerificationCodeStore(connection)

        store.save_code(build_record())

        upsert = [entry for entry in connection.executed if "ON DUPLICATE KEY UPDATE" in entry[0]][0]
        self.assertIn("verification_codes", upsert[0])
        self.assertEqual(upsert[1][3], "2026-05-01 10:00:00.000")
        self.assertEqual(upsert[1][6], "2026-05-01 09:50:00.000")
        self.assertGreaterEqual(connection.commit_count, 2)
        self.assertGreaterEqual(connection.ping_count, 2)

    def test_mysql_store_reconnects_when_ping_fails(self) -> None:
        first = FakeMySQLConnection()
        second = FakeMySQLConnection()
        store = MySQLVerificationCodeStore(first, connection_factory=lambda: second)
        first.fail_next_ping = True

        store.get_active_code("user@example.com", "register")

        self.assertIs(store.connection, second)
        self.assertEqual(1, first.close_count)
        self.assertTrue(any("SELECT email, scene" in entry[0] for entry in second.executed))


if __name__ == "__main__":
    unittest.main()
