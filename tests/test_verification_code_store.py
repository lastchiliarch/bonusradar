from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from app.account_support import (
    InMemoryVerificationCodeStore,
    VerificationCodeRecord,
    create_verification_code_store_from_env,
    future_utc_iso,
)


def build_record(code_hash: str = "a" * 64) -> VerificationCodeRecord:
    return VerificationCodeRecord(
        email="user@example.com",
        scene="register",
        code_hash=code_hash,
        expires_at=future_utc_iso(10),
        attempt_count=0,
        consumed_at=None,
        last_sent_at=future_utc_iso(0),
        locked_at=None,
    )


class VerificationCodeStoreTest(unittest.TestCase):
    def test_save_get_and_consume(self) -> None:
        store = InMemoryVerificationCodeStore()
        store.save_code(build_record())
        record = store.get_active_code("user@example.com", "register")
        self.assertIsNotNone(record)
        self.assertEqual("a" * 64, record.code_hash)

        store.mark_consumed("user@example.com", "register", future_utc_iso(0))
        consumed = store.get_active_code("user@example.com", "register")
        self.assertIsNotNone(consumed.consumed_at)

    def test_increment_attempts_and_lock(self) -> None:
        store = InMemoryVerificationCodeStore()
        store.save_code(build_record())
        for index in range(4):
            self.assertEqual(index + 1, store.increment_attempts("user@example.com", "register"))
        locked_at = future_utc_iso(0)
        self.assertEqual(5, store.increment_attempts("user@example.com", "register", locked_at=locked_at))
        record = store.get_active_code("user@example.com", "register")
        self.assertIsNotNone(record)
        self.assertIsNotNone(record.locked_at)

    def test_delete_codes(self) -> None:
        store = InMemoryVerificationCodeStore()
        store.save_code(build_record())
        store.delete_codes("user@example.com")
        self.assertIsNone(store.get_active_code("user@example.com", "register"))

    def test_factory_supports_memory_and_rejects_sqlite(self) -> None:
        with patch.dict(os.environ, {"VERIFICATION_CODE_STORE": "memory"}):
            self.assertIsInstance(create_verification_code_store_from_env(), InMemoryVerificationCodeStore)
        with patch.dict(os.environ, {"VERIFICATION_CODE_STORE": "sqlite"}):
            with self.assertRaises(RuntimeError):
                create_verification_code_store_from_env()


if __name__ == "__main__":
    unittest.main()
