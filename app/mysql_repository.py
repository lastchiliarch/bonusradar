from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
import re
from typing import Any

from .sqlite_repository import SQLiteActivityRepository
from .models import (
    Activity,
    ActivityListQuery,
    ActivityListResult,
    CreateActivityCommand,
    FileAsset,
    LifecycleStatus,
    UpdateActivityCommand,
    utc_now,
)
from .repository import ActivityRepository


MYSQL_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS `wool_activities` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `title` VARCHAR(255) NOT NULL,
  `summary` TEXT DEFAULT NULL,
  `content` LONGTEXT DEFAULT NULL,
  `source_url` TEXT DEFAULT NULL,
  `source_type` VARCHAR(32) DEFAULT NULL,
  `source_note` TEXT DEFAULT NULL,
  `deep_link` TEXT DEFAULT NULL,
  `landing_page_url` TEXT DEFAULT NULL,
  `image_url` TEXT DEFAULT NULL,
  `image_asset_id` BIGINT UNSIGNED DEFAULT NULL,
  `activity_type` VARCHAR(32) NOT NULL DEFAULT 'bank',
  `event_type_code` VARCHAR(32) NOT NULL,
  `issuer_bank_code` VARCHAR(64) NOT NULL,
  `card_network_code` VARCHAR(32) NOT NULL,
  `card_product_code` VARCHAR(64) DEFAULT NULL,
  `card_level_requirement` VARCHAR(32) DEFAULT NULL,
  `card_type_restriction` VARCHAR(16) DEFAULT NULL,
  `country_code` VARCHAR(16) DEFAULT NULL,
  `region_code` VARCHAR(32) DEFAULT NULL,
  `reward_detail` TEXT DEFAULT NULL,
  `participation_condition` TEXT DEFAULT NULL,
  `participation_steps` TEXT DEFAULT NULL,
  `risk_tip` TEXT DEFAULT NULL,
  `value_score` TINYINT DEFAULT NULL,
  `urgency_level_code` VARCHAR(16) NOT NULL,
  `tags` VARCHAR(255) DEFAULT NULL,
  `raw_data` LONGTEXT DEFAULT NULL,
  `issuer_entity` VARCHAR(64) DEFAULT NULL,
  `issuer_group` VARCHAR(64) DEFAULT NULL,
  `card_network` VARCHAR(32) DEFAULT NULL,
  `card_product` VARCHAR(64) DEFAULT NULL,
  `card_type_constraint` VARCHAR(16) DEFAULT NULL,
  `card_level_min` VARCHAR(32) DEFAULT NULL,
  `normalization_status` VARCHAR(32) DEFAULT NULL,
  `normalization_confidence` DECIMAL(5,2) DEFAULT NULL,
  `normalization_version` VARCHAR(32) DEFAULT NULL,
  `normalized_at` DATETIME(3) DEFAULT NULL,
  `start_at` DATETIME(3) NOT NULL,
  `end_at` DATETIME(3) NOT NULL,
  `lifecycle_status` SMALLINT NOT NULL,
  `verification_status` SMALLINT NOT NULL,
  `review_note` TEXT DEFAULT NULL,
  `created_by` VARCHAR(64) NOT NULL,
  `reviewed_by` VARCHAR(64) DEFAULT NULL,
  `published_at` DATETIME(3) DEFAULT NULL,
  `offline_at` DATETIME(3) DEFAULT NULL,
  `deleted_at` DATETIME(3) DEFAULT NULL,
  `created_at` DATETIME(3) NOT NULL,
  `updated_at` DATETIME(3) NOT NULL,
  PRIMARY KEY (`id`),
  KEY `idx_wool_activities_status` (`lifecycle_status`, `verification_status`, `updated_at`),
  KEY `idx_wool_activities_match_dims` (`activity_type`, `issuer_bank_code`, `card_network_code`, `card_product_code`, `event_type_code`),
  KEY `idx_wool_activities_created_by` (`created_by`, `updated_at`)
);

CREATE TABLE IF NOT EXISTS `wool_activity_status_logs` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `activity_id` BIGINT UNSIGNED NOT NULL,
  `from_status` SMALLINT DEFAULT NULL,
  `to_status` SMALLINT NOT NULL,
  `reason_code` VARCHAR(32) NOT NULL,
  `reason_detail` TEXT DEFAULT NULL,
  `operator_user_id` VARCHAR(64) DEFAULT NULL,
  `created_at` DATETIME(3) NOT NULL,
  PRIMARY KEY (`id`),
  KEY `idx_wool_activity_status_logs_activity_created` (`activity_id`, `created_at`),
  CONSTRAINT `fk_wool_activity_status_logs_activity`
    FOREIGN KEY (`activity_id`) REFERENCES `wool_activities` (`id`)
);

CREATE TABLE IF NOT EXISTS `file_assets` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `storage_backend` VARCHAR(32) NOT NULL,
  `bucket_name` VARCHAR(255) DEFAULT NULL,
  `object_key` VARCHAR(512) NOT NULL,
  `file_category` VARCHAR(64) NOT NULL,
  `original_filename` VARCHAR(255) NOT NULL,
  `content_type` VARCHAR(128) NOT NULL,
  `size_bytes` BIGINT UNSIGNED NOT NULL,
  `md5_hex` CHAR(32) NOT NULL,
  `created_by` VARCHAR(255) DEFAULT NULL,
  `created_at` DATETIME(3) NOT NULL,
  `updated_at` DATETIME(3) NOT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uniq_file_assets_object_key` (`object_key`),
  KEY `idx_file_assets_category_created` (`file_category`, `created_at`)
);

CREATE TABLE IF NOT EXISTS `activity_recall_keys` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `activity_id` BIGINT UNSIGNED NOT NULL,
  `activity_type` VARCHAR(32) NOT NULL,
  `key_type` VARCHAR(64) NOT NULL,
  `key_value` VARCHAR(255) NOT NULL,
  `created_at` DATETIME(3) NOT NULL,
  PRIMARY KEY (`id`),
  KEY `idx_activity_recall_keys_lookup` (`activity_type`, `key_type`, `key_value`, `activity_id`),
  CONSTRAINT `fk_activity_recall_keys_activity`
    FOREIGN KEY (`activity_id`) REFERENCES `wool_activities` (`id`)
);

CREATE TABLE IF NOT EXISTS `dictionary_items` (
  `dict_type` VARCHAR(32) NOT NULL,
  `code` VARCHAR(64) NOT NULL,
  `display_name` VARCHAR(128) NOT NULL,
  `is_active` TINYINT NOT NULL DEFAULT 1,
  `sort_order` INT NOT NULL DEFAULT 0,
  `created_at` DATETIME(3) NOT NULL,
  `updated_at` DATETIME(3) NOT NULL,
  PRIMARY KEY (`dict_type`, `code`),
  KEY `idx_dictionary_items_type_active` (`dict_type`, `is_active`, `display_name`, `code`)
);

CREATE TABLE IF NOT EXISTS `cards` (
  `code` VARCHAR(64) NOT NULL,
  `display_name` VARCHAR(128) NOT NULL,
  `normalized_key` VARCHAR(255) NOT NULL,
  `issuer_code` VARCHAR(64) NOT NULL,
  `issuer_group` VARCHAR(64) DEFAULT NULL,
  `network_code` VARCHAR(32) DEFAULT NULL,
  `product_code` VARCHAR(64) DEFAULT NULL,
  `country_code` VARCHAR(16) DEFAULT NULL,
  `region_code` VARCHAR(32) DEFAULT NULL,
  `card_level_code` VARCHAR(32) DEFAULT NULL,
  `card_type_code` VARCHAR(32) DEFAULT NULL,
  `is_active` TINYINT NOT NULL DEFAULT 1,
  `created_at` DATETIME(3) NOT NULL,
  `updated_at` DATETIME(3) NOT NULL,
  PRIMARY KEY (`code`),
  UNIQUE KEY `uniq_cards_normalized_key` (`normalized_key`),
  KEY `idx_cards_issuer` (`issuer_code`, `is_active`)
);

CREATE TABLE IF NOT EXISTS `catalog_aliases` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `target_type` VARCHAR(32) NOT NULL,
  `target_code` VARCHAR(64) NOT NULL,
  `alias_text` VARCHAR(255) NOT NULL,
  `normalized_alias` VARCHAR(255) NOT NULL,
  `created_by` VARCHAR(255) DEFAULT NULL,
  `created_at` DATETIME(3) NOT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uniq_catalog_aliases_target_alias` (`target_type`, `normalized_alias`),
  KEY `idx_catalog_aliases_lookup` (`target_type`, `normalized_alias`)
);
"""


class MySQLActivityRepository(ActivityRepository):
    def __init__(self, connection: Any) -> None:
        self.connection = connection

    def create_activity(self, command: CreateActivityCommand) -> Activity:
        timestamp = utc_now()
        cursor = self.connection.cursor(dictionary=True)
        cursor.execute(
            """
            INSERT INTO wool_activities (
              title, summary, content, source_url, source_type, source_note, deep_link, landing_page_url,
              image_url, image_asset_id, activity_type, event_type_code, issuer_bank_code, card_network_code,
              card_product_code, card_level_requirement, card_type_restriction, country_code, region_code, reward_detail,
              participation_condition, participation_steps, risk_tip, value_score, raw_data, issuer_entity, issuer_group,
              card_network, card_product, card_type_constraint, card_level_min, normalization_status,
              normalization_confidence, normalization_version, normalized_at, urgency_level_code, tags,
              start_at, end_at, lifecycle_status, verification_status, review_note, created_by,
              reviewed_by, published_at, offline_at, deleted_at, created_at, updated_at
            ) VALUES (
              %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
              %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
              %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
            )
            """,
            (
                command.title,
                command.summary,
                command.content,
                command.source_url,
                command.source_type,
                command.source_note,
                command.deep_link,
                command.landing_page_url,
                command.image_url,
                command.image_asset_id,
                command.activity_type,
                command.event_type_code,
                command.issuer_bank_code,
                command.card_network_code,
                command.card_product_code,
                command.card_level_requirement,
                command.card_type_restriction,
                command.country_code,
                command.region_code,
                command.reward_detail,
                command.participation_condition,
                command.participation_steps,
                command.risk_tip,
                command.value_score,
                command.raw_data,
                command.issuer_entity,
                command.issuer_group,
                command.card_network,
                command.card_product,
                command.card_type_constraint,
                command.card_level_min,
                command.normalization_status,
                command.normalization_confidence,
                command.normalization_version,
                command.normalized_at,
                command.urgency_level_code,
                command.tags,
                command.start_at,
                command.end_at,
                110,
                10,
                None,
                command.created_by,
                None,
                None,
                None,
                None,
                timestamp,
                timestamp,
            ),
        )
        activity_id = int(cursor.lastrowid)
        self.connection.commit()
        cursor.close()
        return self._must_get(activity_id)

    def get_activity(self, activity_id: int) -> Activity | None:
        return self._fetch_activity(activity_id)

    def update_activity(self, activity_id: int, command: UpdateActivityCommand) -> Activity:
        self._must_get(activity_id)
        display_name_fields = {"issuer_bank_name", "card_network_name", "card_product_name"}
        updates = {
            key: value
            for key, value in asdict(command).items()
            if value is not None and key not in display_name_fields
        }
        if not updates:
            return self._must_get(activity_id)
        updates["updated_at"] = utc_now()
        assignments = ", ".join(f"{field} = %s" for field in updates)
        values = list(updates.values()) + [activity_id]
        cursor = self.connection.cursor()
        cursor.execute(f"UPDATE wool_activities SET {assignments} WHERE id = %s", values)
        self.connection.commit()
        cursor.close()
        return self._must_get(activity_id)

    def update_status(
        self,
        activity_id: int,
        lifecycle_status: int,
        verification_status: int | None,
        review_note: str | None,
        reviewed_by: str | None,
        published_at: str | None,
        offline_at: str | None,
        deleted_at: str | None,
        updated_at: str,
    ) -> Activity:
        current = self._must_get(activity_id)
        next_verification_status = current.verification_status if verification_status is None else verification_status
        cursor = self.connection.cursor()
        cursor.execute(
            """
            UPDATE wool_activities
            SET lifecycle_status = %s,
                verification_status = %s,
                review_note = %s,
                reviewed_by = COALESCE(%s, reviewed_by),
                published_at = COALESCE(%s, published_at),
                offline_at = COALESCE(%s, offline_at),
                deleted_at = COALESCE(%s, deleted_at),
                updated_at = %s
            WHERE id = %s
            """,
            (
                lifecycle_status,
                next_verification_status,
                review_note,
                reviewed_by,
                published_at,
                offline_at,
                deleted_at,
                updated_at,
                activity_id,
            ),
        )
        self.connection.commit()
        cursor.close()
        return self._must_get(activity_id)

    def log_status_transition(
        self,
        activity_id: int,
        from_status: int | None,
        to_status: int,
        reason_code: str,
        reason_detail: str | None,
        operator_user_id: str | None,
        created_at: str,
    ) -> None:
        cursor = self.connection.cursor()
        cursor.execute(
            """
            INSERT INTO wool_activity_status_logs (
              activity_id, from_status, to_status, reason_code, reason_detail, operator_user_id, created_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (activity_id, from_status, to_status, reason_code, reason_detail, operator_user_id, created_at),
        )
        self.connection.commit()
        cursor.close()

    def fetch_activity_row(self, activity_id: int) -> dict[str, Any] | None:
        activity = self._fetch_activity(activity_id)
        return None if activity is None else activity.to_dict()

    def list_activities(self, query: ActivityListQuery) -> ActivityListResult:
        where_sql, values = self._build_where(query)
        count_cursor = self.connection.cursor(dictionary=True)
        count_cursor.execute(f"SELECT COUNT(*) AS total FROM wool_activities {where_sql}", values)
        total = int(count_cursor.fetchone()["total"])
        count_cursor.close()

        offset = (query.page - 1) * query.page_size
        list_cursor = self.connection.cursor(dictionary=True)
        list_cursor.execute(
            f"""
            {self._activity_select_sql()}
            {where_sql}
            ORDER BY updated_at DESC, id DESC
            LIMIT %s OFFSET %s
            """,
            [*values, query.page_size, offset],
        )
        items = [self._to_activity(row) for row in list_cursor.fetchall()]
        list_cursor.close()
        return ActivityListResult(items=items, total=total, page=query.page, page_size=query.page_size)

    def list_online_activities(self) -> list[Activity]:
        cursor = self.connection.cursor(dictionary=True)
        cursor.execute(
            """
            SELECT
              a.*,
              issuer_dict.display_name AS issuer_bank_name,
              network_dict.display_name AS card_network_name,
              card.display_name AS card_product_name
            FROM wool_activities a
            LEFT JOIN dictionary_items issuer_dict
              ON issuer_dict.dict_type = 'issuer' AND issuer_dict.code = a.issuer_bank_code
            LEFT JOIN dictionary_items network_dict
              ON network_dict.dict_type = 'network' AND network_dict.code = a.card_network_code
            LEFT JOIN cards card ON card.code = a.card_product_code
            WHERE lifecycle_status = %s
            ORDER BY updated_at DESC, id DESC
            """,
            (int(LifecycleStatus.ONLINE),),
        )
        items = [self._to_activity(row) for row in cursor.fetchall()]
        cursor.close()
        return items

    def create_file_asset(
        self,
        *,
        storage_backend: str,
        bucket_name: str | None,
        object_key: str,
        file_category: str,
        original_filename: str,
        content_type: str,
        size_bytes: int,
        md5_hex: str,
        created_by: str | None,
    ) -> FileAsset:
        timestamp = utc_now()
        cursor = self.connection.cursor(dictionary=True)
        cursor.execute(
            """
            INSERT INTO file_assets (
              storage_backend, bucket_name, object_key, file_category, original_filename,
              content_type, size_bytes, md5_hex, created_by, created_at, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                storage_backend,
                bucket_name,
                object_key,
                file_category,
                original_filename,
                content_type,
                size_bytes,
                md5_hex,
                created_by,
                timestamp,
                timestamp,
            ),
        )
        asset_id = int(cursor.lastrowid)
        self.connection.commit()
        cursor.close()
        return self._must_get_file_asset(asset_id)

    def get_file_asset(self, asset_id: int) -> FileAsset | None:
        cursor = self.connection.cursor(dictionary=True)
        cursor.execute("SELECT * FROM file_assets WHERE id = %s", (asset_id,))
        row = cursor.fetchone()
        cursor.close()
        return None if row is None else self._to_file_asset(row)

    def rebuild_activity_recall_keys(self, activity_id: int) -> None:
        activity = self._must_get(activity_id)
        cursor = self.connection.cursor()
        cursor.execute("DELETE FROM activity_recall_keys WHERE activity_id = %s", (activity_id,))
        timestamp = utc_now()
        for key_type, key_value in self._activity_recall_pairs(activity):
            cursor.execute(
                """
                INSERT INTO activity_recall_keys (
                  activity_id, activity_type, key_type, key_value, created_at
                ) VALUES (%s, %s, %s, %s, %s)
                """,
                (activity.id, activity.activity_type, key_type, key_value, timestamp),
            )
        self.connection.commit()
        cursor.close()

    def query_activity_candidates(self, activity_type: str, query_keys: list[tuple[str, str]]) -> list[dict[str, Any]]:
        if not query_keys:
            return []
        values_sql = " UNION ALL ".join(["SELECT %s AS key_type, %s AS key_value"] * len(query_keys))
        params: list[Any] = []
        for key_type, key_value in query_keys:
            params.extend([key_type, key_value])
        params.append(activity_type)
        cursor = self.connection.cursor(dictionary=True)
        cursor.execute(
            f"""
            SELECT ark.activity_id, COUNT(*) AS matched_key_count
            FROM activity_recall_keys ark
            JOIN ({values_sql}) user_keys
              ON ark.key_type = user_keys.key_type
             AND ark.key_value = user_keys.key_value
            WHERE ark.activity_type = %s
            GROUP BY ark.activity_id
            ORDER BY matched_key_count DESC, ark.activity_id DESC
            """,
            params,
        )
        rows = list(cursor.fetchall())
        cursor.close()
        return rows

    def _fetch_activity(self, activity_id: int) -> Activity | None:
        cursor = self.connection.cursor(dictionary=True)
        cursor.execute(f"{self._activity_select_sql()} WHERE a.id = %s", (activity_id,))
        row = cursor.fetchone()
        cursor.close()
        return None if row is None else self._to_activity(row)

    def _must_get(self, activity_id: int) -> Activity:
        activity = self._fetch_activity(activity_id)
        if activity is None:
            raise KeyError(f"activity {activity_id} not found")
        return activity

    def _must_get_file_asset(self, asset_id: int) -> FileAsset:
        asset = self.get_file_asset(asset_id)
        if asset is None:
            raise KeyError(f"file asset {asset_id} not found")
        return asset

    @staticmethod
    def _build_where(query: ActivityListQuery) -> tuple[str, list[Any]]:
        where_clauses: list[str] = []
        values: list[Any] = []
        if query.keyword:
            where_clauses.append("(title LIKE %s OR summary LIKE %s OR tags LIKE %s)")
            keyword = f"%{query.keyword}%"
            values.extend([keyword, keyword, keyword])
        if query.activity_type:
            where_clauses.append("activity_type = %s")
            values.append(query.activity_type)
        if query.issuer_bank_code:
            where_clauses.append("issuer_bank_code = %s")
            values.append(query.issuer_bank_code)
        if query.card_network_code:
            where_clauses.append("card_network_code = %s")
            values.append(query.card_network_code)
        if query.event_type_code:
            where_clauses.append("event_type_code = %s")
            values.append(query.event_type_code)
        if query.lifecycle_status is not None:
            where_clauses.append("lifecycle_status = %s")
            values.append(query.lifecycle_status)
        if query.verification_status is not None:
            where_clauses.append("verification_status = %s")
            values.append(query.verification_status)
        if query.created_by:
            where_clauses.append("created_by = %s")
            values.append(query.created_by)
        if not where_clauses:
            return "", values
        return "WHERE " + " AND ".join(where_clauses), values

    @staticmethod
    def _to_activity(row: dict[str, Any]) -> Activity:
        row.setdefault("image_asset_id", None)
        row.setdefault("issuer_bank_name", None)
        row.setdefault("card_network_name", None)
        row.setdefault("card_product_name", None)
        return Activity(**row)

    @staticmethod
    def _activity_select_sql() -> str:
        return """
            SELECT
              a.*,
              issuer_dict.display_name AS issuer_bank_name,
              network_dict.display_name AS card_network_name,
              card.display_name AS card_product_name
            FROM wool_activities a
            LEFT JOIN dictionary_items issuer_dict
              ON issuer_dict.dict_type = 'issuer' AND issuer_dict.code = a.issuer_bank_code
            LEFT JOIN dictionary_items network_dict
              ON network_dict.dict_type = 'network' AND network_dict.code = a.card_network_code
            LEFT JOIN cards card ON card.code = a.card_product_code
        """

    @staticmethod
    def _to_file_asset(row: dict[str, Any]) -> FileAsset:
        return FileAsset(**row)

    @staticmethod
    def _activity_recall_pairs(activity: Activity) -> list[tuple[str, str]]:
        pairs: list[tuple[str, str]] = []
        if activity.activity_type:
            pairs.append(("activity_type", activity.activity_type))
        if activity.issuer_entity:
            pairs.append(("issuer_entity", activity.issuer_entity))
        if activity.issuer_group:
            pairs.append(("issuer_group", activity.issuer_group))
        if activity.card_network:
            pairs.append(("card_network", activity.card_network))
        if activity.card_product:
            pairs.append(("card_product", activity.card_product))
        if activity.region_code:
            pairs.append(("region", activity.region_code))
        elif activity.country_code:
            pairs.append(("country", activity.country_code))
        return pairs


class MySQLCursorResult:
    def __init__(self, cursor: Any, rows: list[dict[str, Any]] | None = None) -> None:
        self._cursor = cursor
        self._rows = rows
        self.lastrowid = cursor.lastrowid
        self.rowcount = cursor.rowcount

    def fetchone(self) -> dict[str, Any] | None:
        if self._rows is None:
            row = self._cursor.fetchone()
            return None if row is None else _normalize_mysql_row(row)
        if not self._rows:
            return None
        return self._rows.pop(0)

    def fetchall(self) -> list[dict[str, Any]]:
        if self._rows is None:
            return [_normalize_mysql_row(row) for row in self._cursor.fetchall()]
        rows = self._rows
        self._rows = []
        return rows


class MySQLCompatConnection:
    """Small DB-API adapter that lets the SQLite repository logic run on MySQL."""

    def __init__(self, connection: Any) -> None:
        self._connection = connection

    def execute(self, sql: str, params: Any = ()) -> MySQLCursorResult:
        translated_sql = _translate_sqlite_sql(sql)
        translated_params = tuple(_normalize_mysql_param(value) for value in (params or ()))
        cursor = self._connection.cursor(dictionary=True)
        try:
            cursor.execute(translated_sql, translated_params)
            rows = None
            if cursor.with_rows:
                rows = [_normalize_mysql_row(row) for row in cursor.fetchall()]
            return MySQLCursorResult(cursor, rows)
        except Exception:
            cursor.close()
            raise

    def commit(self) -> None:
        self._connection.commit()

    def close(self) -> None:
        self._connection.close()


class MySQLRepository(SQLiteActivityRepository):
    def __init__(self, connection: Any) -> None:
        self.raw_connection = connection
        self.connection = MySQLCompatConnection(connection)
        self._ensure_mysql_schema()
        self._seed_card_catalog()
        self.connection.commit()

    def _migrate_schema(self) -> None:
        return None

    def _ensure_mysql_schema(self) -> None:
        schema_sql = _load_mysql_schema_sql()
        cursor = self.raw_connection.cursor()
        try:
            for statement in _split_mysql_statements(schema_sql):
                cursor.execute(statement)
            self._migrate_wool_activities_schema(cursor)
            self._migrate_user_cards_schema(cursor)
            self.raw_connection.commit()
        finally:
            cursor.close()

    def _migrate_wool_activities_schema(self, cursor: Any) -> None:
        columns = self._mysql_columns(cursor, "wool_activities")
        nullable_columns = {
            "card_product_code": "VARCHAR(64)",
            "card_level_requirement": "VARCHAR(32)",
            "card_type_restriction": "VARCHAR(16)",
            "country_code": "VARCHAR(16)",
            "region_code": "VARCHAR(32)",
        }
        for column_name, column_type in nullable_columns.items():
            if column_name in columns:
                cursor.execute(f"ALTER TABLE wool_activities MODIFY COLUMN `{column_name}` {column_type} NULL")

    def _migrate_user_cards_schema(self, cursor: Any) -> None:
        columns = self._mysql_columns(cursor, "user_cards")
        if "card_code" not in columns:
            cursor.execute("ALTER TABLE user_cards ADD COLUMN card_code VARCHAR(64) NULL AFTER raw_data")
            columns.add("card_code")
        if "card_product" not in columns:
            cursor.execute("ALTER TABLE user_cards ADD COLUMN card_product VARCHAR(255) NULL AFTER card_code")
            columns.add("card_product")
        if "card_product_code" in columns:
            cursor.execute(
                """
                UPDATE user_cards
                SET card_code = COALESCE(NULLIF(card_code, ''), NULLIF(card_product_code, ''))
                WHERE card_code IS NULL OR card_code = ''
                """
            )
            cursor.execute(
                """
                UPDATE user_cards
                SET card_product = COALESCE(NULLIF(card_product, ''), NULLIF(card_product_code, ''))
                WHERE card_product IS NULL OR card_product = ''
                """
            )
        legacy_payload_columns = [
            name
            for name in (
                "issuer_bank_code",
                "country_code",
                "region_code",
                "card_network_code",
                "card_product_code",
                "card_level_code",
                "card_type_code",
            )
            if name in columns
        ]
        if legacy_payload_columns:
            json_args = ", ".join(f"'{name}', {name}" for name in legacy_payload_columns)
            cursor.execute(
                f"""
                UPDATE user_cards
                SET raw_data = JSON_OBJECT({json_args})
                WHERE raw_data IS NULL OR raw_data = ''
                """
            )
        for legacy_column in (
            "issuer_bank_code",
            "country_code",
            "region_code",
            "card_network_code",
            "card_product_code",
            "card_level_code",
            "card_type_code",
            "issuer_entity",
            "issuer_group",
            "card_network",
            "card_type",
            "card_level",
        ):
            if legacy_column in columns:
                cursor.execute(f"ALTER TABLE user_cards DROP COLUMN `{legacy_column}`")
        cursor.execute(
            """
            UPDATE user_cards
            SET card_code = COALESCE(NULLIF(card_code, ''), NULLIF(card_product, ''), CONCAT('legacy_', id))
            WHERE card_code IS NULL OR card_code = ''
            """
        )
        self._drop_user_cards_card_code_foreign_keys(cursor)
        cursor.execute("ALTER TABLE user_cards MODIFY COLUMN card_code VARCHAR(64) NOT NULL")
        cursor.execute("ALTER TABLE user_cards MODIFY COLUMN card_product VARCHAR(255) NULL")
        self._ensure_mysql_index(cursor, "user_cards", "idx_user_cards_lookup", "user_id, activity_type, card_code, is_deleted")
        self._ensure_mysql_index(cursor, "user_cards", "idx_user_cards_user_updated", "user_id, is_deleted, updated_at")

    @staticmethod
    def _mysql_columns(cursor: Any, table_name: str) -> set[str]:
        cursor.execute(f"SHOW COLUMNS FROM `{table_name}`")
        return {row[0] for row in cursor.fetchall()}

    def _drop_user_cards_card_code_foreign_keys(self, cursor: Any) -> None:
        cursor.execute(
            """
            SELECT CONSTRAINT_NAME
            FROM information_schema.KEY_COLUMN_USAGE
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = 'user_cards'
              AND COLUMN_NAME = 'card_code'
              AND REFERENCED_TABLE_NAME IS NOT NULL
            """
        )
        for (constraint_name,) in cursor.fetchall():
            cursor.execute(f"ALTER TABLE user_cards DROP FOREIGN KEY `{constraint_name}`")

    @staticmethod
    def _ensure_mysql_index(cursor: Any, table_name: str, index_name: str, columns_sql: str) -> None:
        cursor.execute(
            """
            SELECT COUNT(*)
            FROM information_schema.STATISTICS
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = %s
              AND INDEX_NAME = %s
            """,
            (table_name, index_name),
        )
        if int(cursor.fetchone()[0]) == 0:
            cursor.execute(f"CREATE INDEX `{index_name}` ON `{table_name}` ({columns_sql})")

    def query_activity_candidates(self, activity_type: str, query_keys: list[tuple[str, str]]) -> list[dict[str, Any]]:
        if not query_keys:
            return []
        selects = ["SELECT %s AS key_type, %s AS key_value"]
        selects.extend(["UNION ALL SELECT %s, %s"] * (len(query_keys) - 1))
        params: list[Any] = []
        for key_type, key_value in query_keys:
            params.extend([key_type, key_value])
        params.append(activity_type)
        cursor = self.raw_connection.cursor(dictionary=True)
        try:
            cursor.execute(
                f"""
                SELECT ark.activity_id, COUNT(*) AS matched_key_count
                FROM activity_recall_keys ark
                JOIN (
                  {' '.join(selects)}
                ) AS user_keys
                  ON ark.key_type = user_keys.key_type
                 AND ark.key_value = user_keys.key_value
                WHERE ark.activity_type = %s
                GROUP BY ark.activity_id
                ORDER BY matched_key_count DESC, ark.activity_id DESC
                """,
                params,
            )
            return [_normalize_mysql_row(row) for row in cursor.fetchall()]
        finally:
            cursor.close()


def create_mysql_repository_from_env() -> MySQLRepository:
    try:
        import mysql.connector
    except ImportError as error:
        raise RuntimeError("mysql-connector-python is required when DATABASE_BACKEND=mysql") from error
    connection = mysql.connector.connect(
        host=_required_env("MYSQL_HOST", "127.0.0.1"),
        port=int(_required_env("MYSQL_PORT", "3306")),
        database=_required_env("MYSQL_DATABASE"),
        user=_required_env("MYSQL_USER"),
        password=_required_env("MYSQL_PASSWORD"),
        charset=_required_env("MYSQL_CHARSET", "utf8mb4"),
        autocommit=False,
    )
    return MySQLRepository(connection)


def _required_env(name: str, default: str | None = None) -> str:
    import os

    value = os.getenv(name, default)
    if value is None or not value.strip():
        raise RuntimeError(f"{name} is required")
    return value


def _load_mysql_schema_sql() -> str:
    schema_path = Path(__file__).resolve().parents[1] / "docs" / "mysql-schema.sql"
    sql = schema_path.read_text(encoding="utf-8")
    sql = re.sub(r"CREATE DATABASE IF NOT EXISTS .*?;\s*", "", sql, flags=re.IGNORECASE | re.DOTALL)
    sql = re.sub(r"USE\s+`?\w+`?\s*;\s*", "", sql, flags=re.IGNORECASE)
    return sql


def _split_mysql_statements(sql: str) -> list[str]:
    statements: list[str] = []
    current: list[str] = []
    in_single = False
    in_double = False
    previous = ""
    for char in sql:
        if char == "'" and not in_double and previous != "\\":
            in_single = not in_single
        elif char == '"' and not in_single and previous != "\\":
            in_double = not in_double
        if char == ";" and not in_single and not in_double:
            statement = "".join(current).strip()
            if statement:
                statements.append(statement)
            current = []
        else:
            current.append(char)
        previous = char
    tail = "".join(current).strip()
    if tail:
        statements.append(tail)
    return statements


def _translate_sqlite_sql(sql: str) -> str:
    translated = sql.strip()
    translated = re.sub(r"\bINSERT\s+OR\s+IGNORE\s+INTO\b", "INSERT IGNORE INTO", translated, flags=re.IGNORECASE)
    translated = _translate_upsert(translated)
    return translated.replace("?", "%s")


def _translate_upsert(sql: str) -> str:
    if "ON CONFLICT" not in sql.upper():
        return sql
    sql = re.sub(
        r"ON CONFLICT\(code\) DO UPDATE SET\s+"
        r"issuer_code = excluded\.issuer_code,\s+"
        r"issuer_group = excluded\.issuer_group,\s+"
        r"display_name = excluded\.display_name,\s+"
        r"normalized_key = excluded\.normalized_key,\s+"
        r"network_code = excluded\.network_code,\s+"
        r"country_code = excluded\.country_code,\s+"
        r"region_code = excluded\.region_code,\s+"
        r"card_level_code = excluded\.card_level_code,\s+"
        r"card_type_code = excluded\.card_type_code,\s+"
        r"is_active = 1,\s+"
        r"updated_at = excluded\.updated_at",
        (
            "ON DUPLICATE KEY UPDATE "
            "issuer_code = VALUES(issuer_code), "
            "issuer_group = VALUES(issuer_group), "
            "display_name = VALUES(display_name), "
            "normalized_key = VALUES(normalized_key), "
            "network_code = VALUES(network_code), "
            "country_code = VALUES(country_code), "
            "region_code = VALUES(region_code), "
            "card_level_code = VALUES(card_level_code), "
            "card_type_code = VALUES(card_type_code), "
            "is_active = 1, "
            "updated_at = VALUES(updated_at)"
        ),
        sql,
        flags=re.IGNORECASE,
    )
    sql = re.sub(
        r"ON CONFLICT\(target_type, normalized_alias\) DO UPDATE SET\s+"
        r"target_code = excluded\.target_code,\s+"
        r"alias_text = excluded\.alias_text,\s+"
        r"created_by = excluded\.created_by",
        (
            "ON DUPLICATE KEY UPDATE "
            "target_code = VALUES(target_code), "
            "alias_text = VALUES(alias_text), "
            "created_by = VALUES(created_by)"
        ),
        sql,
        flags=re.IGNORECASE,
    )
    sql = re.sub(
        r"ON CONFLICT\(target_type, normalized_input\) DO UPDATE SET\s+"
        r"input_text = excluded\.input_text,\s+"
        r"occurrence_count = card_catalog_candidates\.occurrence_count \+ 1,\s+"
        r"last_seen_at = excluded\.last_seen_at,\s+"
        r"last_source = excluded\.last_source",
        (
            "ON DUPLICATE KEY UPDATE "
            "input_text = VALUES(input_text), "
            "occurrence_count = card_catalog_candidates.occurrence_count + 1, "
            "last_seen_at = VALUES(last_seen_at), "
            "last_source = VALUES(last_source)"
        ),
        sql,
        flags=re.IGNORECASE,
    )
    sql = re.sub(
        r"ON CONFLICT\(dict_type, code\) DO UPDATE SET\s+"
        r"display_name = excluded\.display_name,\s+"
        r"is_active = 1,\s+"
        r"updated_at = excluded\.updated_at",
        "ON DUPLICATE KEY UPDATE display_name = VALUES(display_name), is_active = 1, updated_at = VALUES(updated_at)",
        sql,
        flags=re.IGNORECASE,
    )
    if "ON CONFLICT" in sql.upper():
        raise RuntimeError(f"unsupported sqlite upsert for MySQL: {sql}")
    return sql


def _normalize_mysql_param(value: Any) -> Any:
    if isinstance(value, str) and _looks_like_iso_datetime(value):
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
        return parsed
    return value


def _normalize_mysql_row(row: dict[str, Any]) -> dict[str, Any]:
    normalized = dict(row)
    for key, value in list(normalized.items()):
        if isinstance(value, datetime):
            normalized[key] = value.replace(tzinfo=timezone.utc).isoformat(timespec="milliseconds")
        elif isinstance(value, Decimal):
            normalized[key] = float(value)
    return normalized


def _looks_like_iso_datetime(value: str) -> bool:
    if "T" not in value and not re.search(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}", value):
        return False
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return False
    return True
