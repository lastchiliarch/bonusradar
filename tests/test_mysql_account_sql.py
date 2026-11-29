"""MySQL 账号 INSERT 的占位符/参数数量必须一致（服务端 500 的低级错误回归）。"""

from __future__ import annotations

import unittest

from app.models import CreateAccountCommand
from app.mysql_repository import MySQLRepository


class AccountInsertSqlTest(unittest.TestCase):
    def test_placeholders_match_params(self) -> None:
        repo = MySQLRepository(connection=object())
        captured: dict = {}

        def fake_execute(sql, params=()):
            captured["sql"] = sql
            captured["params"] = params
            return 1

        repo._execute = fake_execute
        repo._commit = lambda: None
        repo.get_account_by_user_uid = lambda uid: object()
        repo.create_account(
            CreateAccountCommand(
                user_uid="user_test",
                username="tester",
                password_hash="hash",
                email=None,
                email_verified=0,
                status=20,
                push_email_enabled=0,
                push_min_value_amount=None,
                pending_email=None,
                pending_email_verified=0,
            )
        )

        self.assertEqual(captured["sql"].count("%s"), len(captured["params"]))
        self.assertIn("INSERT INTO users", captured["sql"])


if __name__ == "__main__":
    unittest.main()
