from __future__ import annotations

import re
import unittest

from app.mysql_repository import MySQLRepository


class FakeCursor:
    """足够跑通 ensure_schema() 的最小假游标。"""

    add_re = re.compile(r"ALTER TABLE `(?P<table>[a-z_]+)` ADD COLUMN `(?P<column>[a-z_]+)`")
    drop_re = re.compile(r"ALTER TABLE `(?P<table>[a-z_]+)` DROP COLUMN `(?P<column>[a-z_]+)`")
    change_re = re.compile(
        r"ALTER TABLE `(?P<table>[a-z_]+)` CHANGE COLUMN `(?P<old>[a-z_]+)` `(?P<new>[a-z_]+)`"
    )
    drop_table_re = re.compile(r"DROP TABLE IF EXISTS `(?P<table>[a-z_]+)`")

    def __init__(self, tables: dict[str, list[str]]) -> None:
        self.tables = tables
        self.executed: list[str] = []
        self._result: list[tuple[str]] = []

    def execute(self, sql: str, params: tuple | list = ()) -> None:
        normalized = " ".join(sql.split())
        self.executed.append(normalized)
        if "FROM information_schema.KEY_COLUMN_USAGE" in normalized:
            self._result = []
            return
        if "IS_NULLABLE FROM information_schema.COLUMNS" in normalized:
            table, column = str(params[0]), str(params[1])
            self._result = [("YES",)] if column in self.tables.get(table, []) else []
            return
        if "FROM information_schema.COLUMNS" in normalized:
            table = str(params[0])
            self._result = [(column,) for column in self.tables.get(table, [])]
            return
        self._result = []
        if match := self.drop_table_re.search(normalized):
            self.tables.pop(match["table"], None)
            return
        if match := self.add_re.search(normalized):
            self.tables.setdefault(match["table"], []).append(match["column"])
            return
        if match := self.drop_re.search(normalized):
            columns = self.tables.get(match["table"], [])
            if match["column"] in columns:
                columns.remove(match["column"])
            return
        if match := self.change_re.search(normalized):
            columns = self.tables.get(match["table"], [])
            if match["old"] in columns:
                columns[columns.index(match["old"])] = match["new"]
            return

    def fetchall(self) -> list[tuple[str]]:
        return self._result

    def fetchone(self) -> tuple[str] | None:
        return self._result[0] if self._result else None

    def close(self) -> None:
        pass


class FakeConnection:
    def __init__(self, tables: dict[str, list[str]]) -> None:
        self.cursor_instance = FakeCursor(tables)
        self.commits = 0

    def cursor(self, **_kwargs):
        return self.cursor_instance

    def commit(self) -> None:
        self.commits += 1


class SchemaMigrationTest(unittest.TestCase):
    def test_legacy_schema_is_upgraded(self) -> None:
        connection = FakeConnection(
            {
                "card_products": ["code", "display_name", "issuer_code", "country_code", "network_code", "level_code", "type_code"],
                "user_cards": ["id", "user_id", "product_code", "user_label", "is_primary", "opened_at"],
                "users": ["id", "user_uid", "username", "password_hash"],
                "card_requests": ["id", "user_id", "input_text", "note", "status"],
            }
        )
        MySQLRepository(connection).ensure_schema()

        tables = connection.cursor_instance.tables
        self.assertIn("alias", tables["card_products"])
        self.assertIn("nickname", tables["user_cards"])
        self.assertNotIn("user_label", tables["user_cards"])
        self.assertNotIn("is_primary", tables["user_cards"])
        self.assertNotIn("opened_at", tables["user_cards"])
        self.assertIn("nickname", tables["card_requests"])
        self.assertIn("issue_region", tables["user_cards"])
        self.assertIn("province_code", tables["users"])
        self.assertIn("city_code", tables["users"])

    def test_migration_is_idempotent(self) -> None:
        tables = {
            "card_products": ["code", "display_name", "alias", "issuer_code", "country_code"],
            "user_cards": ["id", "user_id", "product_code", "nickname", "issue_region"],
            "users": ["id", "user_uid", "username", "password_hash", "email", "province_code", "city_code"],
            "activity": [
                "id",
                "audience",
                "scenario",
                "stack_group",
                "risk_level",
                "need_location_change",
            ],
            "card_requests": ["id", "user_id", "input_text", "nickname"],
        }
        connection = FakeConnection(tables)
        MySQLRepository(connection).ensure_schema()

        alters = [sql for sql in connection.cursor_instance.executed if sql.startswith("ALTER TABLE")]
        self.assertEqual([], alters)

    def test_adding_nickname_when_both_columns_exist(self) -> None:
        tables = {
            "card_products": ["code", "display_name", "alias", "country_code"],
            "user_cards": ["id", "user_id", "product_code", "nickname", "user_label", "issue_region"],
            "users": ["id", "user_uid", "username", "password_hash", "email", "province_code", "city_code"],
            "card_requests": ["id", "user_id", "input_text", "nickname"],
        }
        connection = FakeConnection(tables)
        MySQLRepository(connection).ensure_schema()

        self.assertEqual(
            ["id", "user_id", "product_code", "nickname", "issue_region"], tables["user_cards"]
        )


if __name__ == "__main__":
    unittest.main()
