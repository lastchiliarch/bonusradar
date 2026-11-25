from __future__ import annotations

import unittest
from dataclasses import asdict

from app.models import Activity, CreateActivityCommand, FileAsset, LifecycleStatus, UpdateActivityCommand, VerificationStatus
from app.mysql_repository import MySQLActivityRepository, MySQLRepository


class FakeCursor:
    def __init__(self, connection: "FakeConnection", dictionary: bool = False) -> None:
        self.connection = connection
        self.dictionary = dictionary
        self.rows: list[dict] = []
        self.fetchone_value: dict | None = None
        self.lastrowid: int = 0

    def execute(self, sql: str, params=None) -> None:
        normalized_sql = " ".join(sql.split())
        self.connection.executed.append((normalized_sql, params))
        if normalized_sql == "SHOW COLUMNS FROM `wool_activities`":
            self.rows = [
                ("id",),
                ("card_product_code",),
                ("card_level_requirement",),
                ("card_type_restriction",),
                ("country_code",),
                ("region_code",),
            ]
        elif "SELECT ark.activity_id, COUNT(*) AS matched_key_count" in normalized_sql:
            self.rows = list(self.connection.query_rows)
        elif normalized_sql.startswith("INSERT INTO file_assets"):
            self.lastrowid = self.connection.next_lastrowid
        elif normalized_sql.startswith("SELECT * FROM file_assets WHERE id = %s"):
            self.fetchone_value = self.connection.file_asset_row

    def fetchall(self) -> list[dict]:
        return list(self.rows)

    def fetchone(self) -> dict | None:
        return self.fetchone_value

    def close(self) -> None:
        return None


class FakeConnection:
    def __init__(self) -> None:
        self.executed: list[tuple[str, object]] = []
        self.query_rows: list[dict] = []
        self.file_asset_row: dict | None = None
        self.next_lastrowid = 7001
        self.commit_count = 0

    def cursor(self, dictionary: bool = False) -> FakeCursor:
        return FakeCursor(self, dictionary=dictionary)

    def commit(self) -> None:
        self.commit_count += 1


def build_activity(**overrides) -> Activity:
    payload = {
        "id": 1001,
        "title": "测试活动",
        "summary": None,
        "content": None,
        "source_url": None,
        "source_type": None,
        "source_note": None,
        "deep_link": None,
        "landing_page_url": None,
        "image_url": None,
        "image_asset_id": None,
        "activity_type": "bank",
        "event_type_code": "cashback",
        "issuer_bank_code": "hsbc_cn",
        "issuer_bank_name": "汇丰中国",
        "card_network_code": "visa",
        "card_network_name": "Visa",
        "card_product_code": "hsbc_travel",
        "card_product_name": "Travel",
        "card_level_requirement": None,
        "card_type_restriction": "credit",
        "country_code": "CN",
        "region_code": "SH",
        "reward_detail": None,
        "estimated_value_amount": None,
        "participation_condition": None,
        "participation_steps": None,
        "risk_tip": None,
        "value_score": 5,
        "urgency_level_code": "normal",
        "tags": None,
        "raw_data": None,
        "issuer_entity": "hsbc_cn",
        "issuer_group": "hsbc",
        "card_network": "visa",
        "card_product": "hsbc_travel",
        "card_type_constraint": "credit",
        "card_level_min": None,
        "normalization_status": "normalized",
        "normalization_confidence": 1.0,
        "normalization_version": "v1",
        "normalized_at": "2026-04-05T00:00:00+00:00",
        "start_at": "2026-04-01T00:00:00+08:00",
        "end_at": "2026-04-30T23:59:59+08:00",
        "claim_reminder_enabled": 0,
        "claim_delay_days": None,
        "claim_release_time": None,
        "claim_notify_at": None,
        "claim_starts_at": None,
        "claim_note": None,
        "lifecycle_status": int(LifecycleStatus.ONLINE),
        "verification_status": int(VerificationStatus.VALID),
        "review_note": None,
        "created_by": "admin_001",
        "reviewed_by": "reviewer",
        "published_at": "2026-04-01T00:00:00+08:00",
        "offline_at": None,
        "deleted_at": None,
        "created_at": "2026-04-01T00:00:00+00:00",
        "updated_at": "2026-04-01T00:00:00+00:00",
    }
    payload.update(overrides)
    return Activity(**payload)


def build_create_activity_command(**overrides) -> CreateActivityCommand:
    activity = build_activity(**overrides).to_dict()
    payload = {
        key: activity[key]
        for key in CreateActivityCommand.__dataclass_fields__
    }
    payload.update(overrides)
    return CreateActivityCommand(**payload)


def build_update_activity_command(**overrides) -> UpdateActivityCommand:
    return UpdateActivityCommand(**overrides)


class MySQLActivityRepositoryTest(unittest.TestCase):
    def test_create_activity_does_not_persist_display_name_columns(self) -> None:
        connection = FakeConnection()
        repository = MySQLActivityRepository(connection)
        repository._must_get = lambda activity_id: build_activity(id=activity_id)  # type: ignore[method-assign]

        repository.create_activity(
            build_create_activity_command(
                issuer_bank_name="汇丰中国",
                card_network_name="Visa",
                card_product_name="Travel",
            )
        )

        insert_sql, insert_params = connection.executed[0]
        self.assertIn("INSERT INTO wool_activities", insert_sql)
        self.assertNotIn("issuer_bank_name", insert_sql)
        self.assertNotIn("card_network_name", insert_sql)
        self.assertNotIn("card_product_name", insert_sql)
        self.assertNotIn("汇丰中国", insert_params)
        self.assertNotIn("Visa", insert_params)
        self.assertNotIn("Travel", insert_params)

    def test_to_activity_allows_joined_display_names_to_be_absent(self) -> None:
        row = asdict(build_activity())
        row.pop("issuer_bank_name")
        row.pop("card_network_name")
        row.pop("card_product_name")

        activity = MySQLActivityRepository._to_activity(row)

        self.assertIsNone(activity.issuer_bank_name)
        self.assertIsNone(activity.card_network_name)
        self.assertIsNone(activity.card_product_name)

    def test_update_activity_ignores_display_name_columns(self) -> None:
        connection = FakeConnection()
        repository = MySQLActivityRepository(connection)
        repository._must_get = lambda activity_id: build_activity(id=activity_id)  # type: ignore[method-assign]

        repository.update_activity(
            1001,
            build_update_activity_command(
                issuer_bank_name="汇丰中国",
                card_network_name="Visa",
                card_product_name="Travel",
                summary="更新后的摘要",
            ),
        )

        update_sql, update_params = connection.executed[0]
        self.assertIn("UPDATE wool_activities SET", update_sql)
        self.assertNotIn("issuer_bank_name", update_sql)
        self.assertNotIn("card_network_name", update_sql)
        self.assertNotIn("card_product_name", update_sql)
        self.assertIn("summary = %s", update_sql)
        self.assertEqual("更新后的摘要", update_params[0])

    def test_create_file_asset_persists_metadata_and_returns_asset(self) -> None:
        connection = FakeConnection()
        connection.file_asset_row = {
            "id": 7001,
            "storage_backend": "cos",
            "bucket_name": "activity-1250000000",
            "object_key": "bonusradar/activity-images/test.png",
            "file_category": "activity_image",
            "original_filename": "test.png",
            "content_type": "image/png",
            "size_bytes": 1234,
            "md5_hex": "5d41402abc4b2a76b9719d911017c592",
            "created_by": "admin@example.com",
            "created_at": "2026-04-20T00:00:00+00:00",
            "updated_at": "2026-04-20T00:00:00+00:00",
        }
        repository = MySQLActivityRepository(connection)

        asset = repository.create_file_asset(
            storage_backend="cos",
            bucket_name="activity-1250000000",
            object_key="bonusradar/activity-images/test.png",
            file_category="activity_image",
            original_filename="test.png",
            content_type="image/png",
            size_bytes=1234,
            md5_hex="5d41402abc4b2a76b9719d911017c592",
            created_by="admin@example.com",
        )

        self.assertIsInstance(asset, FileAsset)
        self.assertEqual(7001, asset.id)
        self.assertEqual("cos", asset.storage_backend)
        self.assertEqual(1, connection.commit_count)
        insert_sql, insert_params = connection.executed[0]
        self.assertIn("INSERT INTO file_assets", insert_sql)
        self.assertEqual("bonusradar/activity-images/test.png", insert_params[2])
        self.assertEqual("activity_image", insert_params[3])
        select_sql, select_params = connection.executed[1]
        self.assertEqual("SELECT * FROM file_assets WHERE id = %s", select_sql)
        self.assertEqual((7001,), select_params)

    def test_get_file_asset_returns_none_when_missing(self) -> None:
        connection = FakeConnection()
        repository = MySQLActivityRepository(connection)

        asset = repository.get_file_asset(9001)

        self.assertIsNone(asset)

    def test_rebuild_activity_recall_keys_writes_region_not_country_when_region_exists(self) -> None:
        connection = FakeConnection()
        repository = MySQLActivityRepository(connection)
        repository._must_get = lambda activity_id: build_activity(id=activity_id)  # type: ignore[method-assign]

        repository.rebuild_activity_recall_keys(1001)

        inserts = [
            params
            for sql, params in connection.executed
            if sql.startswith("INSERT INTO activity_recall_keys")
        ]
        inserted_pairs = [(params[2], params[3]) for params in inserts]
        self.assertIn(("activity_type", "bank"), inserted_pairs)
        self.assertIn(("issuer_entity", "hsbc_cn"), inserted_pairs)
        self.assertIn(("issuer_group", "hsbc"), inserted_pairs)
        self.assertIn(("card_network", "visa"), inserted_pairs)
        self.assertIn(("card_product", "hsbc_travel"), inserted_pairs)
        self.assertIn(("region", "SH"), inserted_pairs)
        self.assertNotIn(("country", "CN"), inserted_pairs)
        self.assertEqual(1, connection.commit_count)

    def test_query_activity_candidates_returns_rows_from_mysql_cursor(self) -> None:
        connection = FakeConnection()
        connection.query_rows = [
            {"activity_id": 2002, "matched_key_count": 4},
            {"activity_id": 1001, "matched_key_count": 2},
        ]
        repository = MySQLActivityRepository(connection)

        rows = repository.query_activity_candidates(
            "bank",
            [
                ("activity_type", "bank"),
                ("issuer_entity", "hsbc_cn"),
                ("card_product", "hsbc_travel"),
            ],
        )

        self.assertEqual(connection.query_rows, rows)
        executed_sql, params = connection.executed[-1]
        self.assertIn("FROM activity_recall_keys ark", executed_sql)
        self.assertEqual(["activity_type", "bank", "issuer_entity", "hsbc_cn", "card_product", "hsbc_travel", "bank"], list(params))

    def test_mysql_repository_query_activity_candidates_uses_mysql_derived_table(self) -> None:
        connection = FakeConnection()
        connection.query_rows = [{"activity_id": 3003, "matched_key_count": 3}]
        repository = MySQLRepository.__new__(MySQLRepository)
        repository.raw_connection = connection

        rows = repository.query_activity_candidates(
            "bank",
            [
                ("activity_type", "bank"),
                ("card_product", "gba"),
                ("issuer_entity", "hsbc"),
            ],
        )

        self.assertEqual(connection.query_rows, rows)
        executed_sql, params = connection.executed[-1]
        self.assertIn("UNION ALL SELECT %s, %s", executed_sql)
        self.assertNotIn("WITH user_keys", executed_sql)
        self.assertEqual(["activity_type", "bank", "card_product", "gba", "issuer_entity", "hsbc", "bank"], list(params))

    def test_mysql_repository_migrates_activity_optional_constraints_to_nullable(self) -> None:
        connection = FakeConnection()
        repository = MySQLRepository.__new__(MySQLRepository)
        cursor = connection.cursor()

        repository._migrate_wool_activities_schema(cursor)

        executed_sql = [sql for sql, _params in connection.executed]
        self.assertIn("ALTER TABLE wool_activities MODIFY COLUMN `card_type_restriction` VARCHAR(16) NULL", executed_sql)
        self.assertIn("ALTER TABLE wool_activities MODIFY COLUMN `card_level_requirement` VARCHAR(32) NULL", executed_sql)
