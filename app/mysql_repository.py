from __future__ import annotations

from dataclasses import asdict
from datetime import datetime
import json
import os
import threading
from typing import Any

from .models import (
    Account,
    AccountStatus,
    Activity,
    ActivityListQuery,
    ActivityListResult,
    AuthSession,
    CardProduct,
    CardProductListQuery,
    CardProductListResult,
    CardRequest,
    CreateAccountCommand,
    CreateActivityCommand,
    CreateAuthSessionCommand,
    CreateCardProductCommand,
    CreateCardRequestCommand,
    CreateIssuerCommand,
    CreateUserCardCommand,
    EmailSendLog,
    FileAsset,
    Issuer,
    LifecycleStatus,
    UpdateAccountCommand,
    UpdateActivityCommand,
    UpdateUserCardCommand,
    UserCard,
    UserCardListQuery,
    UserCardListResult,
    VerificationStatus,
    parse_datetime,
    utc_now,
)
from .mysql_schema import (
    MYSQL_COLUMN_DROPS,
    MYSQL_COLUMN_MIGRATIONS,
    MYSQL_COLUMN_RENAMES,
    MYSQL_SCHEMA_SQL,
)
from .repository import (
    AccountRepository,
    ActivityRepository,
    AuthRepository,
    CatalogRepository,
    UserCardRepository,
)


ACTIVITY_COLUMNS = """
  id, title, summary, content, source_url, deep_link, landing_page_url, image_url, image_asset_id,
  activity_type, event_type_code, issuer_bank_code, issuer_bank_name, country_code, region_code,
  card_network_code, card_type_restriction, card_level_requirement, source_type,
  reward_detail, estimated_value_amount, claim_reminder_enabled, claim_delay_days, claim_release_time,
  claim_notify_at, claim_starts_at, claim_note, participation_condition, participation_steps, risk_tip,
  value_score, urgency_level_code, tags, submission_source, start_at, end_at, lifecycle_status,
  verification_status, review_note, created_by, reviewed_by, published_at, offline_at, deleted_at,
  created_at, updated_at
"""

ACTIVITY_INSERT_COLUMNS = """
  title, summary, content, source_url, deep_link, landing_page_url, image_url, image_asset_id,
  activity_type, event_type_code, issuer_bank_code, issuer_bank_name, country_code, region_code,
  card_network_code, card_type_restriction, card_level_requirement, source_type,
  reward_detail, estimated_value_amount, claim_reminder_enabled, claim_delay_days, claim_release_time,
  claim_notify_at, claim_starts_at, claim_note, participation_condition, participation_steps, risk_tip,
  value_score, urgency_level_code, tags, submission_source, start_at, end_at, lifecycle_status,
  verification_status, review_note, created_by, reviewed_by, published_at, offline_at, deleted_at,
  created_at, updated_at
"""

#: 新 activity 表的列（写入 / 读取共用，顺序即 INSERT 顺序）
ACTIVITY_ROW_COLUMNS: tuple[str, ...] = (
    "id",
    "group_id",
    "title",
    "status",
    "merchants",
    "countries",
    "regions",
    "issue_regions",
    "merchant_regions",
    "banks",
    "networks",
    "card_types",
    "product_ids",
    "min_level_weight",
    "threshold_amount",
    "discount_amount",
    "discount_max",
    "monthly_value",
    "reward_form",
    "frequency",
    "max_times",
    "audience",
    "scenario",
    "stack_group",
    "risk_level",
    "need_location_change",
    "quota_status",
    "quota_checked_at",
    "start_time",
    "end_time",
    "raw_json",
    "created_at",
    "updated_at",
)

#: 这些列在库里是 JSON 类型，需要先 json.dumps
ACTIVITY_ROW_JSON_COLUMNS = frozenset(
    {
        "merchants",
        "countries",
        "regions",
        "issue_regions",
        "merchant_regions",
        "banks",
        "networks",
        "card_types",
        "product_ids",
        "raw_json",
    }
)

#: 这些列在契约里是 list[str]，库里是单值 VARCHAR
ACTIVITY_ROW_SCALAR_COLUMNS = frozenset({"audience", "quota_status"})


USER_CARD_SELECT = """
  SELECT uc.id, uc.user_id, uc.product_code, uc.nickname, uc.issue_region,
         uc.created_at, uc.updated_at, uc.deleted_at,
         cp.display_name AS product_name, cp.alias AS product_alias,
         cp.issuer_code, cp.network_code, cp.level_code, cp.type_code,
         i.name AS issuer_name
  FROM user_cards uc
  LEFT JOIN card_products cp ON cp.code = uc.product_code
  LEFT JOIN issuers i ON i.code = cp.issuer_code
"""


class MySQLRepository(
    ActivityRepository,
    CatalogRepository,
    UserCardRepository,
    AccountRepository,
    AuthRepository,
):
    def __init__(self, connection: Any) -> None:
        self.connection = connection
        # 只有一条 MySQL 连接：把语句串行化，避免并发调用打乱协议（含将来的后台任务）。
        self._lock = threading.RLock()

    # ------------------------------------------------------------------
    # plumbing
    # ------------------------------------------------------------------

    def _cursor(self, *, dictionary: bool = True):
        return self.connection.cursor(dictionary=dictionary)

    def _fetch_all(self, sql: str, params: tuple | list = ()) -> list[dict[str, Any]]:
        with self._lock:
            cursor = self._cursor()
            try:
                cursor.execute(sql, tuple(params))
                return list(cursor.fetchall())
            finally:
                cursor.close()

    def _fetch_one(self, sql: str, params: tuple | list = ()) -> dict[str, Any] | None:
        rows = self._fetch_all(sql, params)
        return rows[0] if rows else None

    def _execute(self, sql: str, params: tuple | list = ()) -> int:
        with self._lock:
            cursor = self._cursor(dictionary=False)
            try:
                cursor.execute(sql, tuple(params))
                last_id = cursor.lastrowid or 0
                return int(last_id)
            finally:
                cursor.close()

    def _commit(self) -> None:
        with self._lock:
            self.connection.commit()

    def ensure_schema(self) -> None:
        with self._lock:
            try:
                cursor = self.connection.cursor()
            except Exception as error:  # pragma: no cover - driver specific
                raise RuntimeError("mysql connection is not available") from error
            try:
                for statement in split_statements(MYSQL_SCHEMA_SQL):
                    cursor.execute(statement)
                self._apply_schema_migrations(cursor)
                self.connection.commit()
            finally:
                cursor.close()

    def _apply_schema_migrations(self, cursor: Any) -> None:
        """把老库升级到当前 schema，避免部署新代码后写库直接报 Unknown column。"""

        columns: dict[str, set[str]] = {}

        def table_columns(table: str) -> set[str]:
            if table not in columns:
                cursor.execute(
                    "SELECT COLUMN_NAME FROM information_schema.COLUMNS "
                    "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s",
                    (table,),
                )
                columns[table] = {str(row[0]).lower() for row in cursor.fetchall()}
            return columns[table]

        def drop(table: str, column: str) -> None:
            cursor.execute(f"ALTER TABLE `{table}` DROP COLUMN `{column}`")
            columns[table].discard(column)

        for table, legacy_column, current_column in MYSQL_COLUMN_RENAMES:
            existing = table_columns(table)
            if current_column in existing:
                if legacy_column in existing:
                    drop(table, legacy_column)
                continue
            if legacy_column in existing:
                cursor.execute(
                    f"ALTER TABLE `{table}` CHANGE COLUMN `{legacy_column}` "
                    f"`{current_column}` VARCHAR(64) DEFAULT NULL"
                )
                columns[table].discard(legacy_column)
                columns[table].add(current_column)

        for table, column, ddl in MYSQL_COLUMN_MIGRATIONS:
            if column not in table_columns(table):
                cursor.execute(ddl)
                columns[table].add(column)

        for table, column in MYSQL_COLUMN_DROPS:
            if column in table_columns(table):
                drop(table, column)

    # ------------------------------------------------------------------
    # activities
    # ------------------------------------------------------------------

    def create_activity(self, command: CreateActivityCommand) -> Activity:
        now = utc_now()
        payload = asdict(command)
        card_codes = payload.pop("card_codes", [])
        payload.update(
            {
                "lifecycle_status": int(LifecycleStatus.PENDING_REVIEW),
                "verification_status": int(VerificationStatus.PENDING),
                "review_note": None,
                "reviewed_by": None,
                "published_at": None,
                "offline_at": None,
                "deleted_at": None,
                "created_at": now,
                "updated_at": now,
            }
        )
        columns = [column.strip() for column in ACTIVITY_INSERT_COLUMNS.replace("\n", " ").split(",") if column.strip()]
        placeholders = ", ".join(["%s"] * len(columns))
        activity_id = self._execute(
            f"INSERT INTO wool_activities ({', '.join(columns)}) VALUES ({placeholders})",
            [payload.get(column) for column in columns],
        )
        self._replace_activity_cards(activity_id, card_codes)
        self.log_status_transition(
            activity_id, None, payload["lifecycle_status"], "created", None, payload["created_by"], now
        )
        self._commit()
        activity = self.get_activity(activity_id)
        assert activity is not None
        return activity

    def get_activity(self, activity_id: int) -> Activity | None:
        row = self._fetch_one(f"SELECT {ACTIVITY_COLUMNS} FROM wool_activities WHERE id = %s", (activity_id,))
        return None if row is None else self._to_activity(row)

    def update_activity(self, activity_id: int, command: UpdateActivityCommand) -> Activity:
        payload = {key: value for key, value in asdict(command).items() if value is not None}
        card_codes = payload.pop("card_codes", None)
        if payload:
            payload["updated_at"] = utc_now()
            assignments = ", ".join(f"{column} = %s" for column in payload)
            self._execute(
                f"UPDATE wool_activities SET {assignments} WHERE id = %s",
                [*payload.values(), activity_id],
            )
        if card_codes is not None:
            self._replace_activity_cards(activity_id, card_codes)
        self._commit()
        activity = self.get_activity(activity_id)
        if activity is None:
            raise KeyError(f"activity {activity_id} not found")
        return activity

    def update_status(
        self,
        activity_id: int,
        lifecycle_status: int,
        verification_status: int | None,
        review_note: str | None,
        reviewed_by: str | None,
        published_at: datetime | None,
        offline_at: datetime | None,
        deleted_at: datetime | None,
        updated_at: datetime,
    ) -> Activity:
        assignments = ["lifecycle_status = %s", "updated_at = %s"]
        values: list[Any] = [lifecycle_status, updated_at]
        if verification_status is not None:
            assignments.append("verification_status = %s")
            values.append(verification_status)
        if review_note is not None:
            assignments.append("review_note = %s")
            values.append(review_note)
        if reviewed_by is not None:
            assignments.append("reviewed_by = %s")
            values.append(reviewed_by)
        if published_at is not None:
            assignments.append("published_at = %s")
            values.append(published_at)
        if offline_at is not None:
            assignments.append("offline_at = %s")
            values.append(offline_at)
        if deleted_at is not None:
            assignments.append("deleted_at = %s")
            values.append(deleted_at)
        values.append(activity_id)
        self._execute(f"UPDATE wool_activities SET {', '.join(assignments)} WHERE id = %s", values)
        self._commit()
        activity = self.get_activity(activity_id)
        if activity is None:
            raise KeyError(f"activity {activity_id} not found")
        return activity

    def log_status_transition(
        self,
        activity_id: int,
        from_status: int | None,
        to_status: int,
        reason_code: str,
        reason_detail: str | None,
        operator_user_id: str | None,
        created_at: datetime,
    ) -> None:
        self._execute(
            """
            INSERT INTO wool_activity_status_logs
              (activity_id, from_status, to_status, reason_code, reason_detail, operator_user_id, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (activity_id, from_status, to_status, reason_code, reason_detail, operator_user_id, created_at),
        )
        self._commit()

    def list_activities(self, query: ActivityListQuery) -> ActivityListResult:
        where = ["1 = 1"]
        values: list[Any] = []
        if query.lifecycle_status is not None:
            where.append("a.lifecycle_status = %s")
            values.append(int(query.lifecycle_status))
        if query.verification_status is not None:
            where.append("a.verification_status = %s")
            values.append(int(query.verification_status))
        if query.activity_type:
            where.append("a.activity_type = %s")
            values.append(query.activity_type)
        if query.issuer_bank_code:
            where.append("a.issuer_bank_code = %s")
            values.append(query.issuer_bank_code)
        if query.event_type_code:
            where.append("a.event_type_code = %s")
            values.append(query.event_type_code)
        if query.created_by:
            where.append("a.created_by = %s")
            values.append(query.created_by)
        if query.ends_before is not None:
            where.append("a.end_at <= %s")
            values.append(query.ends_before)
        if query.card_code:
            where.append("EXISTS (SELECT 1 FROM activity_cards ac WHERE ac.activity_id = a.id AND ac.product_code = %s)")
            values.append(query.card_code)
        if query.card_network_code:
            # 卡组织筛选：活动声明的卡组织限制，或挂在的卡里出现该卡组织的卡。
            where.append(
                "(a.card_network_code = %s OR EXISTS ("
                "SELECT 1 FROM activity_cards ac JOIN card_products cp ON cp.code = ac.product_code "
                "WHERE ac.activity_id = a.id AND cp.network_code = %s))"
            )
            values.extend([query.card_network_code, query.card_network_code])
        if query.keyword:
            where.append("(a.title LIKE %s OR a.summary LIKE %s)")
            keyword = f"%{query.keyword.strip()}%"
            values.extend([keyword, keyword])
        where_sql = " AND ".join(where)
        total_row = self._fetch_one(
            f"SELECT COUNT(*) AS total FROM wool_activities a WHERE {where_sql}", values
        )
        total = int(total_row["total"]) if total_row else 0
        offset = (query.page - 1) * query.page_size
        rows = self._fetch_all(
            f"""
            SELECT {ACTIVITY_COLUMNS} FROM wool_activities a
            WHERE {where_sql}
            ORDER BY a.updated_at DESC, a.id DESC
            LIMIT %s OFFSET %s
            """,
            [*values, query.page_size, offset],
        )
        return ActivityListResult(
            items=self._to_activities(rows),
            total=total,
            page=query.page,
            page_size=query.page_size,
        )

    def list_online_activities(self) -> list[Activity]:
        rows = self._fetch_all(
            f"""
            SELECT {ACTIVITY_COLUMNS} FROM wool_activities
            WHERE lifecycle_status = %s
            ORDER BY end_at ASC, value_score DESC, id DESC
            """,
            (int(LifecycleStatus.ONLINE),),
        )
        return self._to_activities(rows)

    def set_activity_cards(self, activity_id: int, card_codes: list[str]) -> None:
        self._replace_activity_cards(activity_id, card_codes)

    # ------------------------------------------------------------------
    # 新 activity 表
    # ------------------------------------------------------------------

    def count_activity_rows(self) -> int:
        row = self._fetch_one("SELECT COUNT(*) AS total FROM activity") or {"total": 0}
        return int(row["total"])

    def list_activity_rows(
        self,
        *,
        keyword: str | None = None,
        bank: str | None = None,
        network: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        where = ["status = 1"]
        values: list[Any] = []
        if keyword:
            where.append("(title LIKE %s OR JSON_UNQUOTE(JSON_EXTRACT(raw_json, '$.description')) LIKE %s)")
            like = f"%{keyword.strip()}%"
            values.extend([like, like])
        if bank:
            where.append("JSON_CONTAINS(banks, JSON_QUOTE(%s))")
            values.append(bank.strip().upper())
        if network:
            where.append("JSON_CONTAINS(networks, JSON_QUOTE(%s))")
            values.append(network.strip().upper())
        where_sql = " AND ".join(where)
        total_row = self._fetch_one(f"SELECT COUNT(*) AS total FROM activity WHERE {where_sql}", values)
        rows = self._fetch_all(
            f"""
            SELECT * FROM activity
            WHERE {where_sql}
            ORDER BY end_time ASC, id DESC
            LIMIT %s OFFSET %s
            """,
            [*values, max(1, int(limit)), max(0, int(offset))],
        )
        return rows, int(total_row["total"]) if total_row else 0

    def get_activity_row(self, activity_id: int, *, only_online: bool = True) -> dict[str, Any] | None:
        if only_online:
            return self._fetch_one("SELECT * FROM activity WHERE id = %s AND status = 1", (activity_id,))
        return self._fetch_one("SELECT * FROM activity WHERE id = %s", (activity_id,))

    def upsert_activity_row(self, row: dict[str, Any]) -> None:
        now = utc_now()
        payload: dict[str, Any] = {**row, "created_at": row.get("created_at") or now, "updated_at": now}
        values: list[Any] = []
        for column in ACTIVITY_ROW_COLUMNS:
            value = payload.get(column)
            if column in ACTIVITY_ROW_JSON_COLUMNS:
                value = json.dumps(value if value is not None else {}, ensure_ascii=False)
            elif column in ACTIVITY_ROW_SCALAR_COLUMNS:
                value = value[0] if isinstance(value, (list, tuple)) and value else (value or "ALL")
            values.append(value)
        placeholders = ", ".join(["%s"] * len(ACTIVITY_ROW_COLUMNS))
        updates = ", ".join(
            f"`{column}` = VALUES(`{column}`)"
            for column in ACTIVITY_ROW_COLUMNS
            if column not in {"id", "created_at"}
        )
        self._execute(
            f"INSERT INTO activity ({', '.join(f'`{column}`' for column in ACTIVITY_ROW_COLUMNS)}) "
            f"VALUES ({placeholders}) ON DUPLICATE KEY UPDATE {updates}",
            values,
        )
        self._commit()

    def load_activity_rows(self) -> list[dict[str, Any]]:
        return self._fetch_all("SELECT * FROM activity ORDER BY id")

    def list_push_users(self) -> list[dict[str, Any]]:
        return self._fetch_all(
            """
            SELECT user_uid, email, province_code, city_code, push_min_value_amount
            FROM users
            WHERE push_email_enabled = 1 AND status = %s AND deleted_at IS NULL AND email IS NOT NULL
            """,
            (int(AccountStatus.ACTIVE),),
        )

    def list_index_push_dispatches(self, user_id: str) -> set[int]:
        rows = self._fetch_all(
            "SELECT activity_id FROM activity_index_push_dispatches WHERE user_id = %s", (user_id,)
        )
        return {int(row["activity_id"]) for row in rows}

    def record_index_push_dispatch(
        self, activity_id: int, user_id: str, email_log_id: int | None, sent_at: datetime
    ) -> None:
        self._execute(
            """
            INSERT INTO activity_index_push_dispatches (activity_id, user_id, email_log_id, sent_at)
            VALUES (%s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE sent_at = VALUES(sent_at), email_log_id = VALUES(email_log_id)
            """,
            (activity_id, user_id, email_log_id, sent_at),
        )
        self._commit()

    def list_index_claim_dispatches(self, user_id: str) -> set[int]:
        rows = self._fetch_all(
            "SELECT activity_id FROM activity_index_claim_dispatches WHERE user_id = %s", (user_id,)
        )
        return {int(row["activity_id"]) for row in rows}

    def record_index_claim_dispatch(
        self, activity_id: int, user_id: str, email_log_id: int | None, sent_at: datetime
    ) -> None:
        self._execute(
            """
            INSERT INTO activity_index_claim_dispatches (activity_id, user_id, email_log_id, sent_at)
            VALUES (%s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE sent_at = VALUES(sent_at), email_log_id = VALUES(email_log_id)
            """,
            (activity_id, user_id, email_log_id, sent_at),
        )
        self._commit()

    def insert_activity_rejected(
        self,
        *,
        payload: dict[str, Any],
        errors: list[str],
        source_id: str | None = None,
        created_at: datetime | None = None,
    ) -> None:
        self._execute(
            """
            INSERT INTO activity_rejected (source_id, payload, errors, created_at)
            VALUES (%s, %s, %s, %s)
            """,
            (
                source_id,
                json.dumps(payload, ensure_ascii=False, default=str),
                json.dumps(list(errors), ensure_ascii=False),
                created_at or utc_now(),
            ),
        )
        self._commit()
        self._commit()

    def list_activity_cards(self, activity_id: int) -> list[str]:
        rows = self._fetch_all(
            "SELECT product_code FROM activity_cards WHERE activity_id = %s ORDER BY product_code",
            (activity_id,),
        )
        return [row["product_code"] for row in rows]

    def list_activities_for_card_codes(self, card_codes: list[str]) -> list[Activity]:
        if not card_codes:
            return []
        placeholders = ", ".join(["%s"] * len(card_codes))
        rows = self._fetch_all(
            f"""
            SELECT DISTINCT {ACTIVITY_COLUMNS}
            FROM wool_activities a
            JOIN activity_cards ac ON ac.activity_id = a.id
            WHERE a.lifecycle_status = %s AND ac.product_code IN ({placeholders})
            ORDER BY a.end_at ASC, a.value_score DESC, a.id DESC
            """,
            [int(LifecycleStatus.ONLINE), *card_codes],
        )
        return self._to_activities(rows)

    def list_push_targets(self, activity_id: int | None, user_id: str | None) -> list[dict[str, Any]]:
        where = ["a.lifecycle_status = %s", "d.activity_id IS NULL"]
        values: list[Any] = [int(LifecycleStatus.ONLINE)]
        if activity_id is not None:
            where.append("a.id = %s")
            values.append(activity_id)
        if user_id is not None:
            where.append("uc.user_id = %s")
            values.append(user_id)
        rows = self._fetch_all(
            f"""
            SELECT DISTINCT a.id AS activity_id, uc.user_id AS user_id
            FROM wool_activities a
            JOIN activity_cards ac ON ac.activity_id = a.id
            JOIN user_cards uc ON uc.product_code = ac.product_code AND uc.deleted_at IS NULL
            LEFT JOIN activity_push_dispatches d ON d.activity_id = a.id AND d.user_id = uc.user_id
            WHERE {' AND '.join(where)}
            """,
            values,
        )
        return rows

    def record_push_dispatch(
        self, activity_id: int, user_id: str, email_log_id: int | None, sent_at: datetime
    ) -> None:
        self._execute(
            """
            INSERT INTO activity_push_dispatches (activity_id, user_id, email_log_id, sent_at)
            VALUES (%s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE sent_at = VALUES(sent_at), email_log_id = VALUES(email_log_id)
            """,
            (activity_id, user_id, email_log_id, sent_at),
        )
        self._commit()

    def list_claim_targets(
        self, current_time: datetime, activity_id: int | None, user_id: str | None
    ) -> list[dict[str, Any]]:
        where = [
            "a.claim_reminder_enabled = 1",
            "a.claim_starts_at IS NOT NULL",
            "a.claim_starts_at <= %s",
            "a.lifecycle_status IN (%s, %s)",
            "d.activity_id IS NULL",
        ]
        values: list[Any] = [current_time, int(LifecycleStatus.ONLINE), int(LifecycleStatus.OFFLINE)]
        if activity_id is not None:
            where.append("a.id = %s")
            values.append(activity_id)
        if user_id is not None:
            where.append("uc.user_id = %s")
            values.append(user_id)
        rows = self._fetch_all(
            f"""
            SELECT DISTINCT a.id AS activity_id, uc.user_id AS user_id
            FROM wool_activities a
            JOIN activity_cards ac ON ac.activity_id = a.id
            JOIN user_cards uc ON uc.product_code = ac.product_code AND uc.deleted_at IS NULL
            LEFT JOIN activity_claim_dispatches d ON d.activity_id = a.id AND d.user_id = uc.user_id
            WHERE {' AND '.join(where)}
            """,
            values,
        )
        return rows

    def record_claim_dispatch(
        self, activity_id: int, user_id: str, email_log_id: int | None, sent_at: datetime
    ) -> None:
        self._execute(
            """
            INSERT INTO activity_claim_dispatches (activity_id, user_id, email_log_id, sent_at)
            VALUES (%s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE sent_at = VALUES(sent_at), email_log_id = VALUES(email_log_id)
            """,
            (activity_id, user_id, email_log_id, sent_at),
        )
        self._commit()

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
        created_at: datetime,
        updated_at: datetime,
    ) -> FileAsset:
        asset_id = self._execute(
            """
            INSERT INTO file_assets
              (storage_backend, bucket_name, object_key, file_category, original_filename, content_type,
               size_bytes, md5_hex, created_by, created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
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
                created_at,
                updated_at,
            ),
        )
        self._commit()
        asset = self.get_file_asset(asset_id)
        if asset is None:
            raise KeyError(f"file asset {asset_id} not found")
        return asset

    def get_file_asset(self, asset_id: int) -> FileAsset | None:
        row = self._fetch_one("SELECT * FROM file_assets WHERE id = %s", (asset_id,))
        if row is None:
            return None
        return FileAsset(
            id=row["id"],
            storage_backend=row["storage_backend"],
            bucket_name=row["bucket_name"],
            object_key=row["object_key"],
            file_category=row["file_category"],
            original_filename=row["original_filename"],
            content_type=row["content_type"],
            size_bytes=int(row["size_bytes"]),
            md5_hex=row["md5_hex"],
            created_by=row["created_by"],
            created_at=parse_datetime(row["created_at"]),
            updated_at=parse_datetime(row["updated_at"]),
        )

    # ------------------------------------------------------------------
    # catalog
    # ------------------------------------------------------------------

    def upsert_issuer(self, command: CreateIssuerCommand) -> Issuer:
        now = utc_now()
        self._execute(
            """
            INSERT INTO issuers (code, name, country_code, is_active, created_at, updated_at)
            VALUES (%s, %s, %s, 1, %s, %s)
            ON DUPLICATE KEY UPDATE name = VALUES(name), country_code = VALUES(country_code),
              updated_at = VALUES(updated_at)
            """,
            (command.code, command.name, command.country_code, now, now),
        )
        self._commit()
        issuer = self.get_issuer(command.code)
        if issuer is None:
            raise KeyError(f"issuer {command.code} not found")
        return issuer

    def get_issuer(self, code: str) -> Issuer | None:
        row = self._fetch_one("SELECT * FROM issuers WHERE code = %s", (code,))
        return None if row is None else self._to_issuer(row)

    def list_issuers(self, include_inactive: bool = False) -> list[Issuer]:
        sql = "SELECT * FROM issuers"
        if not include_inactive:
            sql += " WHERE is_active = 1"
        sql += " ORDER BY name, code"
        return [self._to_issuer(row) for row in self._fetch_all(sql)]

    def upsert_card_product(self, command: CreateCardProductCommand) -> CardProduct:
        now = utc_now()
        self._execute(
            """
            INSERT INTO card_products
              (code, display_name, alias, issuer_code, network_code, level_code, type_code, is_active, created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, 1, %s, %s)
            ON DUPLICATE KEY UPDATE display_name = VALUES(display_name), alias = VALUES(alias),
              issuer_code = VALUES(issuer_code),
              network_code = VALUES(network_code), level_code = VALUES(level_code), type_code = VALUES(type_code),
              updated_at = VALUES(updated_at)
            """,
            (
                command.code,
                command.display_name,
                command.alias,
                command.issuer_code,
                command.network_code,
                command.level_code,
                command.type_code,
                now,
                now,
            ),
        )
        self._commit()
        product = self.get_card_product(command.code)
        if product is None:
            raise KeyError(f"card product {command.code} not found")
        return product

    def get_card_product(self, code: str) -> CardProduct | None:
        row = self._fetch_one(
            """
            SELECT cp.*, i.name AS issuer_name
            FROM card_products cp LEFT JOIN issuers i ON i.code = cp.issuer_code
            WHERE cp.code = %s
            """,
            (code,),
        )
        return None if row is None else self._to_card_product(row)

    def list_card_products(self, query: CardProductListQuery) -> CardProductListResult:
        where = ["1 = 1"]
        values: list[Any] = []
        if not query.include_inactive:
            where.append("cp.is_active = 1")
        if query.issuer_code:
            where.append("cp.issuer_code = %s")
            values.append(query.issuer_code)
        if query.network_code:
            where.append("cp.network_code = %s")
            values.append(query.network_code)
        if query.keyword:
            where.append("(cp.display_name LIKE %s OR cp.alias LIKE %s OR cp.code LIKE %s OR i.name LIKE %s)")
            keyword = f"%{query.keyword.strip()}%"
            values.extend([keyword, keyword, keyword, keyword])
        where_sql = " AND ".join(where)
        total_row = self._fetch_one(
            f"""
            SELECT COUNT(*) AS total FROM card_products cp
            LEFT JOIN issuers i ON i.code = cp.issuer_code WHERE {where_sql}
            """,
            values,
        )
        total = int(total_row["total"]) if total_row else 0
        offset = (query.page - 1) * query.page_size
        rows = self._fetch_all(
            f"""
            SELECT cp.*, i.name AS issuer_name
            FROM card_products cp LEFT JOIN issuers i ON i.code = cp.issuer_code
            WHERE {where_sql}
            ORDER BY cp.display_name, cp.code
            LIMIT %s OFFSET %s
            """,
            [*values, query.page_size, offset],
        )
        return CardProductListResult(
            items=[self._to_card_product(row) for row in rows],
            total=total,
            page=query.page,
            page_size=query.page_size,
        )

    def list_card_products_by_codes(self, codes: list[str]) -> list[CardProduct]:
        if not codes:
            return []
        placeholders = ", ".join(["%s"] * len(codes))
        rows = self._fetch_all(
            f"""
            SELECT cp.*, i.name AS issuer_name
            FROM card_products cp LEFT JOIN issuers i ON i.code = cp.issuer_code
            WHERE cp.code IN ({placeholders})
            """,
            codes,
        )
        return [self._to_card_product(row) for row in rows]

    def create_card_request(self, command: CreateCardRequestCommand) -> CardRequest:
        request_id = self._execute(
            """
            INSERT INTO card_requests (user_id, input_text, nickname, note, status, reviewed_by, reviewed_at, created_at)
            VALUES (%s, %s, %s, %s, 'pending', NULL, NULL, %s)
            """,
            (command.user_id, command.input_text, command.nickname, command.note, utc_now()),
        )
        self._commit()
        return self._must_card_request(request_id)

    def list_card_requests(self, status: str | None = None, limit: int = 50) -> list[CardRequest]:
        if status:
            rows = self._fetch_all(
                "SELECT * FROM card_requests WHERE status = %s ORDER BY id DESC LIMIT %s", (status, limit)
            )
        else:
            rows = self._fetch_all("SELECT * FROM card_requests ORDER BY id DESC LIMIT %s", (limit,))
        return [self._to_card_request(row) for row in rows]

    def review_card_request(
        self, request_id: int, status: str, reviewed_by: str | None, reviewed_at: datetime
    ) -> CardRequest:
        self._execute(
            "UPDATE card_requests SET status = %s, reviewed_by = %s, reviewed_at = %s WHERE id = %s",
            (status, reviewed_by, reviewed_at, request_id),
        )
        self._commit()
        return self._must_card_request(request_id)

    # ------------------------------------------------------------------
    # user cards
    # ------------------------------------------------------------------

    def create_user_card(self, command: CreateUserCardCommand) -> UserCard:
        now = utc_now()
        card_id = self._execute(
            """
            INSERT INTO user_cards
              (user_id, product_code, nickname, issue_region, created_at, updated_at, deleted_at)
            VALUES (%s, %s, %s, %s, %s, %s, NULL)
            """,
            (
                command.user_id,
                command.product_code,
                command.nickname,
                command.issue_region,
                now,
                now,
            ),
        )
        self._commit()
        card = self.get_user_card(card_id, command.user_id)
        if card is None:
            raise KeyError(f"user card {card_id} not found")
        return card

    def get_user_card(self, card_id: int, user_id: str) -> UserCard | None:
        row = self._fetch_one(
            f"{USER_CARD_SELECT} WHERE uc.id = %s AND uc.user_id = %s AND uc.deleted_at IS NULL",
            (card_id, user_id),
        )
        return None if row is None else self._to_user_card(row)

    def get_user_card_by_product(self, user_id: str, product_code: str) -> UserCard | None:
        row = self._fetch_one(
            f"{USER_CARD_SELECT} WHERE uc.user_id = %s AND uc.product_code = %s AND uc.deleted_at IS NULL",
            (user_id, product_code),
        )
        return None if row is None else self._to_user_card(row)

    def update_user_card(self, card_id: int, user_id: str, command: UpdateUserCardCommand) -> UserCard | None:
        current = self.get_user_card(card_id, user_id)
        if current is None:
            return None
        payload = {
            key: value
            for key, value in asdict(command).items()
            if value is not None and key not in {"clear_nickname", "clear_issue_region"}
        }
        if command.clear_nickname:
            payload["nickname"] = None
        if command.clear_issue_region:
            payload["issue_region"] = None
        if payload:
            payload["updated_at"] = utc_now()
            assignments = ", ".join(f"{column} = %s" for column in payload)
            self._execute(
                f"UPDATE user_cards SET {assignments} WHERE id = %s AND user_id = %s AND deleted_at IS NULL",
                [*payload.values(), card_id, user_id],
            )
            self._commit()
        return self.get_user_card(card_id, user_id)

    def delete_user_card(self, card_id: int, user_id: str, deleted_at: datetime) -> UserCard | None:
        current = self.get_user_card(card_id, user_id)
        if current is None:
            return None
        self._execute(
            "UPDATE user_cards SET deleted_at = %s, updated_at = %s WHERE id = %s AND user_id = %s",
            (deleted_at, deleted_at, card_id, user_id),
        )
        self._commit()
        return current

    def list_user_cards(self, query: UserCardListQuery) -> UserCardListResult:
        where = ["uc.user_id = %s", "uc.deleted_at IS NULL"]
        values: list[Any] = [query.user_id]
        if query.issuer_code:
            where.append("cp.issuer_code = %s")
            values.append(query.issuer_code)
        if query.network_code:
            where.append("cp.network_code = %s")
            values.append(query.network_code)
        if query.type_code:
            where.append("cp.type_code = %s")
            values.append(query.type_code)
        where_sql = " AND ".join(where)
        total_row = self._fetch_one(
            f"""
            SELECT COUNT(*) AS total FROM user_cards uc
            LEFT JOIN card_products cp ON cp.code = uc.product_code
            WHERE {where_sql}
            """,
            values,
        )
        total = int(total_row["total"]) if total_row else 0
        offset = (query.page - 1) * query.page_size
        rows = self._fetch_all(
            f"""
            {USER_CARD_SELECT}
            WHERE {where_sql}
            ORDER BY uc.updated_at DESC, uc.id DESC
            LIMIT %s OFFSET %s
            """,
            [*values, query.page_size, offset],
        )
        return UserCardListResult(
            items=[self._to_user_card(row) for row in rows],
            total=total,
            page=query.page,
            page_size=query.page_size,
        )

    def list_all_user_cards(self, user_id: str) -> list[UserCard]:
        rows = self._fetch_all(
            f"{USER_CARD_SELECT} WHERE uc.user_id = %s AND uc.deleted_at IS NULL ORDER BY uc.id",
            (user_id,),
        )
        return [self._to_user_card(row) for row in rows]

    # ------------------------------------------------------------------
    # accounts
    # ------------------------------------------------------------------

    def create_account(self, command: CreateAccountCommand) -> Account:
        now = utc_now()
        self._execute(
            """
            INSERT INTO users
              (user_uid, username, password_hash, email, email_verified, status, push_email_enabled,
               push_min_value_amount, activity_submission_permission, pending_email,
               pending_email_verified, closed_at, deleted_at, created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NULL, NULL, %s, %s)
            """,
            (
                command.user_uid,
                command.username,
                command.password_hash,
                command.email,
                command.email_verified,
                command.status,
                command.push_email_enabled,
                command.push_min_value_amount,
                command.activity_submission_permission,
                command.pending_email,
                command.pending_email_verified,
                now,
                now,
            ),
        )
        self._commit()
        account = self.get_account_by_user_uid(command.user_uid)
        if account is None:
            raise KeyError(f"account {command.user_uid} not found")
        return account

    def get_account_by_email(self, email: str) -> Account | None:
        normalized = email.strip().lower()
        row = self._fetch_one(
            "SELECT * FROM users WHERE LOWER(email) = %s OR LOWER(pending_email) = %s LIMIT 1",
            (normalized, normalized),
        )
        return None if row is None else self._to_account(row)

    def get_account_by_user_uid(self, user_uid: str) -> Account | None:
        row = self._fetch_one("SELECT * FROM users WHERE user_uid = %s", (user_uid,))
        return None if row is None else self._to_account(row)

    def get_account_by_username(self, username: str) -> Account | None:
        row = self._fetch_one("SELECT * FROM users WHERE LOWER(username) = %s", (username.strip().lower(),))
        return None if row is None else self._to_account(row)

    def list_accounts(self, keyword: str, limit: int = 20) -> list[Account]:
        if keyword:
            pattern = f"%{keyword.strip()}%"
            rows = self._fetch_all(
                """
                SELECT * FROM users
                WHERE username LIKE %s OR email LIKE %s OR user_uid LIKE %s
                ORDER BY updated_at DESC LIMIT %s
                """,
                (pattern, pattern, pattern, limit),
            )
        else:
            rows = self._fetch_all("SELECT * FROM users ORDER BY updated_at DESC LIMIT %s", (limit,))
        return [self._to_account(row) for row in rows]

    def update_account(self, user_uid: str, command: UpdateAccountCommand) -> Account:
        payload = {
            key: value
            for key, value in asdict(command).items()
            if value is not None and key not in {"clear_pending_email", "clear_closed_at", "clear_region", "clear_city"}
        }
        if command.clear_pending_email:
            payload["pending_email"] = None
        if command.clear_closed_at:
            payload["closed_at"] = None
        if command.clear_region:
            payload["province_code"] = None
            payload["city_code"] = None
        elif command.clear_city:
            payload["city_code"] = None
        payload["updated_at"] = utc_now()
        assignments = ", ".join(f"{column} = %s" for column in payload)
        self._execute(f"UPDATE users SET {assignments} WHERE user_uid = %s", [*payload.values(), user_uid])
        self._commit()
        account = self.get_account_by_user_uid(user_uid)
        if account is None:
            raise KeyError(f"account {user_uid} not found")
        return account

    def log_account_status_transition(
        self,
        user_uid: str,
        from_status: int | None,
        to_status: int,
        reason_code: str,
        operator_user_id: str | None,
        created_at: datetime,
    ) -> None:
        self._execute(
            """
            INSERT INTO account_status_logs
              (user_uid, from_status, to_status, reason_code, operator_user_id, created_at)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (user_uid, from_status, to_status, reason_code, operator_user_id, created_at),
        )
        self._commit()

    def save_resend_webhook_event(
        self,
        svix_id: str,
        svix_timestamp: str,
        event_type: str,
        resend_email_id: str | None,
        payload: str,
        received_at: datetime,
    ) -> bool:
        existing = self._fetch_one("SELECT id FROM resend_webhook_events WHERE svix_id = %s", (svix_id,))
        if existing is not None:
            return False
        self._execute(
            """
            INSERT INTO resend_webhook_events
              (svix_id, svix_timestamp, event_type, resend_email_id, payload, received_at)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (svix_id, svix_timestamp, event_type, resend_email_id, payload, received_at),
        )
        self._commit()
        return True

    def create_email_send_log(
        self,
        provider: str,
        scene: str,
        recipient_email: str,
        recipient_email_masked: str,
        subject: str | None,
        status: str,
        resend_email_id: str | None,
        error_code: str | None,
        error_message: str | None,
        last_webhook_event: str | None,
        created_at: datetime,
    ) -> EmailSendLog:
        log_id = self._execute(
            """
            INSERT INTO email_send_logs
              (provider, scene, recipient_email, recipient_email_masked, subject, status, resend_email_id,
               error_code, error_message, last_webhook_event, created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                provider,
                scene,
                recipient_email,
                recipient_email_masked,
                subject,
                status,
                resend_email_id,
                error_code,
                error_message,
                last_webhook_event,
                created_at,
                created_at,
            ),
        )
        self._commit()
        log = self.get_email_send_log(log_id)
        if log is None:
            raise KeyError(f"email log {log_id} not found")
        return log

    def update_email_send_log(
        self,
        email_log_id: int,
        *,
        status: str | None = None,
        resend_email_id: str | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
        last_webhook_event: str | None = None,
        updated_at: datetime,
    ) -> EmailSendLog:
        payload: dict[str, Any] = {"updated_at": updated_at}
        for key, value in (
            ("status", status),
            ("resend_email_id", resend_email_id),
            ("error_code", error_code),
            ("error_message", error_message),
            ("last_webhook_event", last_webhook_event),
        ):
            if value is not None:
                payload[key] = value
        assignments = ", ".join(f"{column} = %s" for column in payload)
        self._execute(
            f"UPDATE email_send_logs SET {assignments} WHERE id = %s",
            [*payload.values(), email_log_id],
        )
        self._commit()
        log = self.get_email_send_log(email_log_id)
        if log is None:
            raise KeyError(f"email log {email_log_id} not found")
        return log

    def get_email_send_log(self, email_log_id: int) -> EmailSendLog | None:
        row = self._fetch_one("SELECT * FROM email_send_logs WHERE id = %s", (email_log_id,))
        return None if row is None else self._to_email_log(row)

    def get_email_send_log_by_resend_email_id(self, resend_email_id: str) -> EmailSendLog | None:
        row = self._fetch_one("SELECT * FROM email_send_logs WHERE resend_email_id = %s LIMIT 1", (resend_email_id,))
        return None if row is None else self._to_email_log(row)

    # ------------------------------------------------------------------
    # auth
    # ------------------------------------------------------------------

    def create_auth_session(self, command: CreateAuthSessionCommand) -> AuthSession:
        session_id = self._execute(
            """
            INSERT INTO auth_sessions
              (session_token_hash, user_uid, session_type, status, created_at, expires_at, revoked_at,
               last_seen_at, ip_address, user_agent)
            VALUES (%s, %s, %s, %s, %s, %s, NULL, NULL, %s, %s)
            """,
            (
                command.session_token_hash,
                command.user_uid,
                command.session_type,
                command.status,
                utc_now(),
                command.expires_at,
                command.ip_address,
                command.user_agent,
            ),
        )
        self._commit()
        return self._must_session(session_id)

    def get_auth_session_by_token_hash(self, session_token_hash: str) -> AuthSession | None:
        row = self._fetch_one("SELECT * FROM auth_sessions WHERE session_token_hash = %s", (session_token_hash,))
        return None if row is None else self._to_session(row)

    def touch_auth_session(self, session_id: int, last_seen_at: datetime) -> AuthSession:
        self._execute("UPDATE auth_sessions SET last_seen_at = %s WHERE id = %s", (last_seen_at, session_id))
        self._commit()
        return self._must_session(session_id)

    def revoke_auth_session(self, session_id: int, revoked_at: datetime) -> AuthSession:
        self._execute(
            "UPDATE auth_sessions SET revoked_at = %s, status = 'revoked' WHERE id = %s",
            (revoked_at, session_id),
        )
        self._commit()
        return self._must_session(session_id)

    # ------------------------------------------------------------------
    # conversions
    # ------------------------------------------------------------------

    def _replace_activity_cards(self, activity_id: int, card_codes: list[str]) -> None:
        self._execute("DELETE FROM activity_cards WHERE activity_id = %s", (activity_id,))
        unique_codes = list(dict.fromkeys(card_codes or []))
        for code in unique_codes:
            self._execute(
                "INSERT INTO activity_cards (activity_id, product_code) VALUES (%s, %s)",
                (activity_id, code),
            )

    def _to_activity(self, row: dict[str, Any], card_codes: list[str] | None = None) -> Activity:
        payload = dict(row)
        payload["estimated_value_amount"] = (
            float(payload["estimated_value_amount"]) if payload.get("estimated_value_amount") is not None else None
        )
        payload["card_codes"] = (
            self.list_activity_cards(payload["id"]) if card_codes is None else card_codes
        )
        return Activity(**payload)

    def _to_activities(self, rows: list[dict[str, Any]]) -> list[Activity]:
        """批量转 Activity：一次取完整页的 card_codes（消灭 N+1）。"""

        cards = self.list_activity_cards_many([row["id"] for row in rows])
        return [self._to_activity(row, cards.get(row["id"], [])) for row in rows]

    def list_activity_cards_many(self, activity_ids: list[int]) -> dict[int, list[str]]:
        if not activity_ids:
            return {}
        unique_ids = list(dict.fromkeys(int(value) for value in activity_ids))
        placeholders = ", ".join(["%s"] * len(unique_ids))
        rows = self._fetch_all(
            f"""
            SELECT activity_id, product_code FROM activity_cards
            WHERE activity_id IN ({placeholders})
            ORDER BY activity_id, product_code
            """,
            unique_ids,
        )
        grouped: dict[int, list[str]] = {activity_id: [] for activity_id in unique_ids}
        for row in rows:
            grouped.setdefault(int(row["activity_id"]), []).append(row["product_code"])
        return grouped

    def _to_issuer(self, row: dict[str, Any]) -> Issuer:
        return Issuer(
            code=row["code"],
            name=row["name"],
            country_code=row["country_code"],
            is_active=int(row["is_active"]),
            created_at=parse_datetime(row["created_at"]),
            updated_at=parse_datetime(row["updated_at"]),
        )

    def _to_card_product(self, row: dict[str, Any]) -> CardProduct:
        return CardProduct(
            code=row["code"],
            display_name=row["display_name"],
            alias=row.get("alias"),
            issuer_code=row["issuer_code"],
            network_code=row["network_code"],
            level_code=row["level_code"],
            type_code=row["type_code"],
            is_active=int(row["is_active"]),
            created_at=parse_datetime(row["created_at"]),
            updated_at=parse_datetime(row["updated_at"]),
            issuer_name=row.get("issuer_name"),
        )

    def _to_card_request(self, row: dict[str, Any]) -> CardRequest:
        return CardRequest(
            id=row["id"],
            user_id=row["user_id"],
            input_text=row["input_text"],
            nickname=row.get("nickname"),
            note=row["note"],
            status=row["status"],
            reviewed_by=row["reviewed_by"],
            reviewed_at=parse_datetime(row["reviewed_at"]),
            created_at=parse_datetime(row["created_at"]),
        )

    def _to_user_card(self, row: dict[str, Any]) -> UserCard:
        return UserCard(
            id=row["id"],
            user_id=row["user_id"],
            product_code=row["product_code"],
            nickname=row["nickname"],
            created_at=parse_datetime(row["created_at"]),
            updated_at=parse_datetime(row["updated_at"]),
            deleted_at=parse_datetime(row["deleted_at"]),
            alias=row.get("product_alias"),
            product_name=row.get("product_name"),
            issuer_code=row.get("issuer_code"),
            issuer_name=row.get("issuer_name"),
            network_code=row.get("network_code"),
            level_code=row.get("level_code"),
            type_code=row.get("type_code"),
            issue_region=row.get("issue_region"),
        )

    def _to_account(self, row: dict[str, Any]) -> Account:
        return Account(
            id=row["id"],
            user_uid=row["user_uid"],
            username=row["username"],
            password_hash=row["password_hash"],
            email=row["email"],
            email_verified=int(row["email_verified"]),
            status=int(row["status"]),
            push_email_enabled=int(row["push_email_enabled"]),
            push_min_value_amount=(
                float(row["push_min_value_amount"]) if row["push_min_value_amount"] is not None else None
            ),
            activity_submission_permission=row["activity_submission_permission"],
            pending_email=row["pending_email"],
            pending_email_verified=int(row["pending_email_verified"]),
            closed_at=parse_datetime(row["closed_at"]),
            deleted_at=parse_datetime(row["deleted_at"]),
            created_at=parse_datetime(row["created_at"]),
            updated_at=parse_datetime(row["updated_at"]),
            province_code=row.get("province_code"),
            city_code=row.get("city_code"),
        )

    def _to_email_log(self, row: dict[str, Any]) -> EmailSendLog:
        return EmailSendLog(
            id=row["id"],
            provider=row["provider"],
            scene=row["scene"],
            recipient_email=row["recipient_email"],
            recipient_email_masked=row["recipient_email_masked"],
            subject=row["subject"],
            status=row["status"],
            resend_email_id=row["resend_email_id"],
            error_code=row["error_code"],
            error_message=row["error_message"],
            last_webhook_event=row["last_webhook_event"],
            created_at=parse_datetime(row["created_at"]),
            updated_at=parse_datetime(row["updated_at"]),
        )

    def _to_session(self, row: dict[str, Any]) -> AuthSession:
        return AuthSession(
            id=row["id"],
            session_token_hash=row["session_token_hash"],
            user_uid=row["user_uid"],
            session_type=row["session_type"],
            status=row["status"],
            created_at=parse_datetime(row["created_at"]),
            expires_at=parse_datetime(row["expires_at"]),
            revoked_at=parse_datetime(row["revoked_at"]),
            last_seen_at=parse_datetime(row["last_seen_at"]),
            ip_address=row["ip_address"],
            user_agent=row["user_agent"],
        )

    def _must_card_request(self, request_id: int) -> CardRequest:
        row = self._fetch_one("SELECT * FROM card_requests WHERE id = %s", (request_id,))
        if row is None:
            raise KeyError(f"card request {request_id} not found")
        return self._to_card_request(row)

    def _must_session(self, session_id: int) -> AuthSession:
        row = self._fetch_one("SELECT * FROM auth_sessions WHERE id = %s", (session_id,))
        if row is None:
            raise KeyError(f"auth session {session_id} not found")
        return self._to_session(row)


def create_mysql_repository_from_env() -> MySQLRepository:
    try:
        import mysql.connector
    except ImportError as error:  # pragma: no cover - dependency guard
        raise RuntimeError("mysql-connector-python is required for the mysql backend") from error

    host = _required_env("MYSQL_HOST", "127.0.0.1")
    port = int(_required_env("MYSQL_PORT", "3306"))
    database = _required_env("MYSQL_DATABASE")
    try:
        connection = mysql.connector.connect(
            host=host,
            port=port,
            database=database,
            user=_required_env("MYSQL_USER"),
            password=_required_env("MYSQL_PASSWORD"),
            charset=os.getenv("MYSQL_CHARSET", "utf8mb4"),
            autocommit=False,
        )
    except Exception as error:
        raise RuntimeError(
            f"cannot connect to MySQL at {host}:{port}/{database}: {error}. "
            "Start MySQL, or run with --backend memory for a local in-memory instance."
        ) from error
    repository = MySQLRepository(connection)
    repository.ensure_schema()
    return repository


def _required_env(name: str, default: str | None = None) -> str:
    value = os.getenv(name, default)
    if not value:
        raise RuntimeError(f"{name} must be configured for the mysql backend")
    return value


def split_statements(sql: str) -> list[str]:
    statements: list[str] = []
    buffer: list[str] = []
    for line in sql.splitlines():
        if line.strip().startswith("--"):
            continue
        buffer.append(line)
        if line.strip().endswith(";"):
            statement = "\n".join(buffer).strip().rstrip(";").strip()
            if statement:
                statements.append(statement)
            buffer = []
    tail = "\n".join(buffer).strip().rstrip(";").strip()
    if tail:
        statements.append(tail)
    return statements


