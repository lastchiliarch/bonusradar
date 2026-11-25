from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict
from typing import Any

from .models import (
    Account,
    AccountStatus,
    AdminUser,
    AuthChallenge,
    AuthSession,
    CreateAdminUserCommand,
    CreateAuthChallengeCommand,
    EmailSendLog,
    Activity,
    ActivityListQuery,
    ActivityListResult,
    FileAsset,
    CreateAccountCommand,
    CreateActivityCommand,
    CreateAuthSessionCommand,
    CreateUserCardCommand,
    LifecycleStatus,
    UpdateAccountCommand,
    UpdateActivityCommand,
    UpdateUserCardCommand,
    UserCard,
    UserCardListQuery,
    UserCardListResult,
    VerificationStatus,
    utc_now,
)
from .repository import AccountRepository, ActivityRepository, AdminRepository, AuthRepository, UserCardRepository
from .user_card_catalog import normalize_alias_text


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS wool_activities (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  title TEXT NOT NULL,
  summary TEXT,
  content TEXT,
  source_url TEXT,
  source_type TEXT,
  source_note TEXT,
  deep_link TEXT,
  landing_page_url TEXT,
  image_url TEXT,
  image_asset_id INTEGER,
  activity_type TEXT NOT NULL DEFAULT 'bank',
  event_type_code TEXT NOT NULL,
  issuer_bank_code TEXT NOT NULL,
  issuer_bank_name TEXT,
  card_network_code TEXT NOT NULL,
  card_network_name TEXT,
  card_product_code TEXT,
  card_product_name TEXT,
  card_level_requirement TEXT,
  card_type_restriction TEXT,
  country_code TEXT,
  region_code TEXT,
  reward_detail TEXT,
  estimated_value_amount REAL,
  claim_reminder_enabled INTEGER NOT NULL DEFAULT 0,
  claim_delay_days INTEGER,
  claim_release_time TEXT,
  claim_notify_at TEXT,
  claim_starts_at TEXT,
  claim_note TEXT,
  participation_condition TEXT,
  participation_steps TEXT,
  risk_tip TEXT,
  value_score INTEGER,
  urgency_level_code TEXT NOT NULL,
  tags TEXT,
  raw_data TEXT,
  issuer_entity TEXT,
  issuer_group TEXT,
  card_network TEXT,
  card_product TEXT,
  card_type_constraint TEXT,
  card_level_min TEXT,
  normalization_status TEXT,
  normalization_confidence REAL,
  normalization_version TEXT,
  normalized_at TEXT,
  start_at TEXT NOT NULL,
  end_at TEXT NOT NULL,
  lifecycle_status INTEGER NOT NULL,
  verification_status INTEGER NOT NULL,
  review_note TEXT,
  created_by TEXT NOT NULL,
  reviewed_by TEXT,
  published_at TEXT,
  offline_at TEXT,
  deleted_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_wool_activities_status
  ON wool_activities(lifecycle_status, verification_status, updated_at);

CREATE TABLE IF NOT EXISTS file_assets (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  storage_backend TEXT NOT NULL,
  bucket_name TEXT,
  object_key TEXT NOT NULL UNIQUE,
  file_category TEXT NOT NULL,
  original_filename TEXT NOT NULL,
  content_type TEXT NOT NULL,
  size_bytes INTEGER NOT NULL,
  md5_hex TEXT NOT NULL,
  created_by TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_file_assets_category_created
  ON file_assets(file_category, created_at);

CREATE TABLE IF NOT EXISTS wool_activity_status_logs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  activity_id INTEGER NOT NULL,
  from_status INTEGER,
  to_status INTEGER NOT NULL,
  reason_code TEXT NOT NULL,
  reason_detail TEXT,
  operator_user_id TEXT,
  created_at TEXT NOT NULL,
  FOREIGN KEY(activity_id) REFERENCES wool_activities(id)
);

CREATE TABLE IF NOT EXISTS activity_recall_keys (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  activity_id INTEGER NOT NULL,
  activity_type TEXT NOT NULL,
  key_type TEXT NOT NULL,
  key_value TEXT NOT NULL,
  created_at TEXT NOT NULL,
  FOREIGN KEY(activity_id) REFERENCES wool_activities(id)
);

CREATE INDEX IF NOT EXISTS idx_activity_recall_keys_lookup
  ON activity_recall_keys(activity_type, key_type, key_value, activity_id);

CREATE TABLE IF NOT EXISTS user_entity_recall_keys (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id TEXT NOT NULL,
  user_entity_id INTEGER NOT NULL,
  activity_type TEXT NOT NULL,
  key_type TEXT NOT NULL,
  key_value TEXT NOT NULL,
  created_at TEXT NOT NULL,
  FOREIGN KEY(user_entity_id) REFERENCES user_cards(id)
);

CREATE INDEX IF NOT EXISTS idx_user_entity_recall_keys_lookup
  ON user_entity_recall_keys(activity_type, key_type, key_value, user_entity_id);

CREATE INDEX IF NOT EXISTS idx_user_entity_recall_keys_user
  ON user_entity_recall_keys(user_id, activity_type, user_entity_id);

CREATE TABLE IF NOT EXISTS user_activity_matches (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id TEXT NOT NULL,
  activity_type TEXT NOT NULL,
  source_user_entity_id INTEGER NOT NULL,
  activity_id INTEGER NOT NULL,
  eligible INTEGER NOT NULL,
  match_score INTEGER,
  confidence_score REAL,
  failed_constraint_codes_json TEXT,
  passed_constraint_codes_json TEXT,
  explanation_codes_json TEXT,
  rule_version TEXT NOT NULL,
  computed_at TEXT NOT NULL,
  invalidated_at TEXT,
  FOREIGN KEY(activity_id) REFERENCES wool_activities(id),
  FOREIGN KEY(source_user_entity_id) REFERENCES user_cards(id)
);

CREATE INDEX IF NOT EXISTS idx_user_activity_matches_user
  ON user_activity_matches(user_id, activity_type, eligible, invalidated_at);

CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_uid TEXT NOT NULL UNIQUE,
  email TEXT NOT NULL UNIQUE,
  email_verified INTEGER NOT NULL DEFAULT 0,
  status INTEGER NOT NULL,
  push_email_enabled INTEGER NOT NULL DEFAULT 0,
  push_min_value_amount REAL,
  activity_submission_permission TEXT NOT NULL DEFAULT 'submit_only',
  pending_email TEXT,
  pending_email_verified INTEGER NOT NULL DEFAULT 0,
  closed_at TEXT,
  deleted_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_users_status_updated
  ON users(status, updated_at);

CREATE TABLE IF NOT EXISTS account_status_logs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL,
  from_status INTEGER,
  to_status INTEGER NOT NULL,
  reason_code TEXT NOT NULL,
  operator_user_id TEXT,
  created_at TEXT NOT NULL,
  FOREIGN KEY(user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS resend_webhook_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  svix_id TEXT NOT NULL UNIQUE,
  svix_timestamp TEXT NOT NULL,
  event_type TEXT NOT NULL,
  resend_email_id TEXT,
  payload TEXT NOT NULL,
  received_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_resend_webhook_events_type_received
  ON resend_webhook_events(event_type, received_at);

CREATE TABLE IF NOT EXISTS email_send_logs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  provider TEXT NOT NULL,
  scene TEXT NOT NULL,
  recipient_email TEXT NOT NULL,
  recipient_email_masked TEXT NOT NULL,
  subject TEXT,
  status TEXT NOT NULL,
  resend_email_id TEXT,
  error_code TEXT,
  error_message TEXT,
  last_webhook_event TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_email_send_logs_created
  ON email_send_logs(created_at);

CREATE INDEX IF NOT EXISTS idx_email_send_logs_resend_email_id
  ON email_send_logs(resend_email_id);

CREATE TABLE IF NOT EXISTS verification_codes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  email TEXT NOT NULL,
  scene TEXT NOT NULL,
  code_hash TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  attempt_count INTEGER NOT NULL DEFAULT 0,
  consumed_at TEXT,
  last_sent_at TEXT,
  locked_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(email, scene)
);

CREATE INDEX IF NOT EXISTS idx_verification_codes_expires_at
  ON verification_codes(expires_at);

CREATE TABLE IF NOT EXISTS auth_challenges (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  email TEXT NOT NULL,
  user_uid TEXT,
  intent TEXT NOT NULL,
  token_hash TEXT NOT NULL UNIQUE,
  redirect_to TEXT,
  email_send_log_id INTEGER,
  expires_at TEXT NOT NULL,
  consumed_at TEXT,
  created_at TEXT NOT NULL,
  FOREIGN KEY(email_send_log_id) REFERENCES email_send_logs(id)
);

CREATE INDEX IF NOT EXISTS idx_auth_challenges_email_intent_created
  ON auth_challenges(email, intent, created_at);

CREATE INDEX IF NOT EXISTS idx_auth_challenges_expires_at
  ON auth_challenges(expires_at);

CREATE TABLE IF NOT EXISTS auth_sessions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_token_hash TEXT NOT NULL UNIQUE,
  user_uid TEXT NOT NULL,
  session_type TEXT NOT NULL,
  status TEXT NOT NULL,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  revoked_at TEXT,
  last_seen_at TEXT,
  ip_address TEXT,
  user_agent TEXT
);

CREATE INDEX IF NOT EXISTS idx_auth_sessions_user_type_status
  ON auth_sessions(user_uid, session_type, status);

CREATE INDEX IF NOT EXISTS idx_auth_sessions_expires_at
  ON auth_sessions(expires_at);

CREATE TABLE IF NOT EXISTS admin_users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  email TEXT NOT NULL UNIQUE,
  password_hash TEXT NOT NULL,
  status TEXT NOT NULL,
  role TEXT NOT NULL,
  last_login_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_admin_users_status_role
  ON admin_users(status, role);

CREATE TABLE IF NOT EXISTS activity_push_dispatches (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  activity_id INTEGER NOT NULL,
  user_id TEXT NOT NULL,
  email_log_id INTEGER,
  sent_at TEXT NOT NULL,
  UNIQUE(activity_id, user_id),
  FOREIGN KEY(activity_id) REFERENCES wool_activities(id),
  FOREIGN KEY(email_log_id) REFERENCES email_send_logs(id)
);

CREATE INDEX IF NOT EXISTS idx_activity_push_dispatches_activity
  ON activity_push_dispatches(activity_id, sent_at);

CREATE TABLE IF NOT EXISTS activity_claim_dispatches (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  activity_id INTEGER NOT NULL,
  user_id TEXT NOT NULL,
  email_log_id INTEGER,
  sent_at TEXT NOT NULL,
  UNIQUE(activity_id, user_id),
  FOREIGN KEY(activity_id) REFERENCES wool_activities(id),
  FOREIGN KEY(email_log_id) REFERENCES email_send_logs(id)
);

CREATE INDEX IF NOT EXISTS idx_activity_claim_dispatches_activity
  ON activity_claim_dispatches(activity_id, sent_at);

CREATE TABLE IF NOT EXISTS dictionary_items (
  dict_type TEXT NOT NULL,
  code TEXT NOT NULL,
  display_name TEXT NOT NULL,
  is_active INTEGER NOT NULL DEFAULT 1,
  sort_order INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (dict_type, code)
);

CREATE INDEX IF NOT EXISTS idx_dictionary_items_type_active
  ON dictionary_items(dict_type, is_active, display_name, code);

CREATE TABLE IF NOT EXISTS cards (
  code TEXT PRIMARY KEY,
  display_name TEXT NOT NULL,
  normalized_key TEXT NOT NULL,
  issuer_code TEXT NOT NULL,
  issuer_group TEXT,
  network_code TEXT,
  product_code TEXT,
  country_code TEXT,
  region_code TEXT,
  card_level_code TEXT,
  card_type_code TEXT,
  is_active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_cards_normalized_key
  ON cards(normalized_key);

CREATE INDEX IF NOT EXISTS idx_cards_issuer
  ON cards(issuer_code, is_active);

CREATE TABLE IF NOT EXISTS catalog_aliases (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  target_type TEXT NOT NULL,
  target_code TEXT NOT NULL,
  alias_text TEXT NOT NULL,
  normalized_alias TEXT NOT NULL,
  created_by TEXT,
  created_at TEXT NOT NULL,
  UNIQUE(target_type, normalized_alias)
);

CREATE INDEX IF NOT EXISTS idx_catalog_aliases_lookup
  ON catalog_aliases(target_type, normalized_alias);

CREATE TABLE IF NOT EXISTS card_catalog_candidates (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  target_type TEXT NOT NULL,
  input_text TEXT NOT NULL,
  normalized_input TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',
  occurrence_count INTEGER NOT NULL DEFAULT 1,
  first_seen_at TEXT NOT NULL,
  last_seen_at TEXT NOT NULL,
  last_source TEXT,
  resolved_target_code TEXT,
  resolved_alias_id INTEGER,
  reviewed_by TEXT,
  reviewed_at TEXT,
  ignored_reason TEXT,
  UNIQUE(target_type, normalized_input)
);

CREATE INDEX IF NOT EXISTS idx_card_catalog_candidates_status
  ON card_catalog_candidates(status, last_seen_at);

CREATE TABLE IF NOT EXISTS user_cards (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id TEXT NOT NULL,
  activity_type TEXT NOT NULL DEFAULT 'bank',
  raw_data TEXT,
  card_code TEXT NOT NULL,
  card_product TEXT,
  normalization_status TEXT,
  normalization_confidence REAL,
  normalization_version TEXT,
  normalized_at TEXT,
  alias TEXT,
  is_deleted INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  deleted_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_user_cards_user_updated
  ON user_cards(user_id, is_deleted, updated_at);

"""


class SQLiteActivityRepository(ActivityRepository, UserCardRepository, AccountRepository, AuthRepository, AdminRepository):
    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection
        self.connection.row_factory = sqlite3.Row
        self.connection.create_function("JSON_UNQUOTE", 1, lambda value: value)
        self.connection.execute("PRAGMA foreign_keys = ON")
        self.connection.executescript(SCHEMA_SQL)
        self._migrate_schema()
        self._seed_card_catalog()
        self.connection.commit()

    def _migrate_schema(self) -> None:
        self._ensure_columns(
            "wool_activities",
            [
                ("activity_type", "TEXT NOT NULL DEFAULT 'bank'"),
                ("raw_data", "TEXT"),
                ("image_asset_id", "INTEGER"),
                ("issuer_entity", "TEXT"),
                ("issuer_group", "TEXT"),
                ("card_network", "TEXT"),
                ("card_product", "TEXT"),
                ("card_type_constraint", "TEXT"),
                ("card_level_min", "TEXT"),
                ("normalization_status", "TEXT"),
                ("normalization_confidence", "REAL"),
                ("normalization_version", "TEXT"),
                ("normalized_at", "TEXT"),
                ("estimated_value_amount", "REAL"),
                ("claim_reminder_enabled", "INTEGER NOT NULL DEFAULT 0"),
                ("claim_delay_days", "INTEGER"),
                ("claim_release_time", "TEXT"),
                ("claim_notify_at", "TEXT"),
                ("claim_starts_at", "TEXT"),
                ("claim_note", "TEXT"),
            ],
        )
        self._ensure_columns(
            "users",
            [
                ("push_min_value_amount", "REAL"),
                ("activity_submission_permission", "TEXT NOT NULL DEFAULT 'submit_only'"),
            ],
        )
        self._ensure_columns(
            "user_cards",
            [
                ("activity_type", "TEXT NOT NULL DEFAULT 'bank'"),
                ("raw_data", "TEXT"),
                ("card_code", "TEXT"),
                ("card_product", "TEXT"),
                ("normalization_status", "TEXT"),
                ("normalization_confidence", "REAL"),
                ("normalization_version", "TEXT"),
                ("normalized_at", "TEXT"),
            ],
        )
        self._ensure_columns(
            "cards",
            [
                ("issuer_group", "TEXT"),
                ("country_code", "TEXT"),
                ("region_code", "TEXT"),
                ("card_level_code", "TEXT"),
                ("card_type_code", "TEXT"),
            ],
        )
        self.connection.execute(
            """
            UPDATE cards
            SET issuer_group = COALESCE(issuer_group, lower(substr(issuer_code, 1, instr(issuer_code || '_', '_') - 1)))
            WHERE issuer_group IS NULL AND issuer_code IS NOT NULL
            """
        )
        self.connection.execute("DROP INDEX IF EXISTS idx_wool_activities_match_dims")
        self.connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_wool_activities_match_dims
              ON wool_activities(activity_type, issuer_bank_code, card_network_code, card_product_code, event_type_code)
            """
        )
        self.connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_wool_activities_claim_notify
              ON wool_activities(claim_reminder_enabled, claim_notify_at, lifecycle_status)
            """
        )
        self.connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_user_cards_lookup
              ON user_cards(user_id, activity_type, card_code, is_deleted)
            """
        )

    def _ensure_columns(self, table_name: str, columns: list[tuple[str, str]]) -> None:
        existing_columns = {
            row["name"]
            for row in self.connection.execute(f"PRAGMA table_info({table_name})").fetchall()
        }
        for column_name, column_definition in columns:
            if column_name in existing_columns:
                continue
            self.connection.execute(
                f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_definition}"
            )

    def _seed_card_catalog(self) -> None:
        return None

    def _seed_card_network(self, code: str, display_name: str, timestamp: str) -> None:
        self.connection.execute(
            """
            INSERT OR IGNORE INTO dictionary_items (
              dict_type, code, display_name, is_active, created_at, updated_at
            )
            VALUES ('network', ?, ?, 1, ?, ?)
            """,
            (code, display_name, timestamp, timestamp),
        )

    def _seed_card_issuer(self, code: str, display_name: str, timestamp: str) -> None:
        self.connection.execute(
            """
            INSERT OR IGNORE INTO dictionary_items (
              dict_type, code, display_name, is_active, created_at, updated_at
            )
            VALUES ('issuer', ?, ?, 1, ?, ?)
            """,
            (code, display_name, timestamp, timestamp),
        )

    def _seed_card_product(
        self,
        code: str,
        issuer_code: str,
        display_name: str,
        network_code: str | None,
        timestamp: str,
        country_code: str | None = None,
        region_code: str | None = None,
        card_level_code: str | None = None,
        card_type_code: str | None = None,
    ) -> None:
        self.connection.execute(
            """
            INSERT OR IGNORE INTO cards (
              code, display_name, normalized_key, issuer_code, issuer_group, network_code, country_code, region_code,
              card_level_code, card_type_code,
              is_active, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
            """,
            (
                code,
                display_name,
                normalize_alias_text(code),
                issuer_code,
                issuer_code.split("_", 1)[0].lower() if issuer_code else None,
                network_code,
                country_code,
                region_code,
                card_level_code,
                card_type_code,
                timestamp,
                timestamp,
            ),
        )

    def _seed_card_alias(self, target_type: str, target_code: str, alias_text: str, timestamp: str) -> None:
        self.connection.execute(
            """
            INSERT OR IGNORE INTO catalog_aliases (target_type, target_code, alias_text, normalized_alias, created_by, created_at)
            VALUES (?, ?, ?, ?, 'seed', ?)
            """,
            (target_type, target_code, alias_text.strip(), normalize_alias_text(alias_text), timestamp),
        )

    def upsert_card_network(self, code: str, display_name: str, *, timestamp: str | None = None) -> dict[str, Any]:
        now = timestamp or utc_now()
        self.connection.execute(
            """
            INSERT INTO dictionary_items (dict_type, code, display_name, is_active, created_at, updated_at)
            VALUES ('network', ?, ?, 1, ?, ?)
            ON CONFLICT(dict_type, code) DO UPDATE SET
              display_name = excluded.display_name,
              is_active = 1,
              updated_at = excluded.updated_at
            """,
            (code, display_name, now, now),
        )
        self.create_card_alias("network", code, code, created_by="system", timestamp=now)
        self.create_card_alias("network", code, display_name, created_by="system", timestamp=now)
        self.connection.commit()
        return self.get_card_network(code)

    def upsert_card_issuer(
        self,
        code: str,
        display_name: str,
        *,
        country_code: str | None = None,
        region_code: str | None = None,
        timestamp: str | None = None,
    ) -> dict[str, Any]:
        now = timestamp or utc_now()
        self.connection.execute(
            """
            INSERT INTO dictionary_items (
              dict_type, code, display_name, is_active, created_at, updated_at
            )
            VALUES ('issuer', ?, ?, 1, ?, ?)
            ON CONFLICT(dict_type, code) DO UPDATE SET
              display_name = excluded.display_name,
              is_active = 1,
              updated_at = excluded.updated_at
            """,
            (code, display_name, now, now),
        )
        self.create_card_alias("issuer", code, code, created_by="system", timestamp=now)
        self.create_card_alias("issuer", code, display_name, created_by="system", timestamp=now)
        self.connection.commit()
        return self.get_card_issuer(code)

    def upsert_card_product(
        self,
        code: str,
        issuer_code: str,
        display_name: str,
        network_code: str | None = None,
        *,
        country_code: str | None = None,
        region_code: str | None = None,
        card_level_code: str | None = None,
        card_type_code: str | None = None,
        timestamp: str | None = None,
    ) -> dict[str, Any]:
        now = timestamp or utc_now()
        self.connection.execute(
            """
            INSERT INTO cards (
              code, display_name, normalized_key, issuer_code, issuer_group, network_code, country_code, region_code,
              card_level_code, card_type_code,
              is_active, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
            ON CONFLICT(code) DO UPDATE SET
              issuer_code = excluded.issuer_code,
              issuer_group = excluded.issuer_group,
              display_name = excluded.display_name,
              normalized_key = excluded.normalized_key,
              network_code = excluded.network_code,
              country_code = excluded.country_code,
              region_code = excluded.region_code,
              card_level_code = excluded.card_level_code,
              card_type_code = excluded.card_type_code,
              is_active = 1,
              updated_at = excluded.updated_at
            """,
            (
                code,
                display_name,
                normalize_alias_text(code),
                issuer_code,
                issuer_code.split("_", 1)[0].lower() if issuer_code else None,
                network_code,
                country_code,
                region_code,
                card_level_code,
                card_type_code,
                now,
                now,
            ),
        )
        self.create_card_alias("product", code, code, created_by="system", timestamp=now)
        self.create_card_alias("product", code, display_name, created_by="system", timestamp=now)
        self.connection.commit()
        return self.get_card_product(code)

    def create_card_alias(
        self,
        target_type: str,
        target_code: str,
        alias_text: str,
        *,
        created_by: str | None = None,
        timestamp: str | None = None,
    ) -> dict[str, Any]:
        now = timestamp or utc_now()
        normalized_alias = normalize_alias_text(alias_text)
        self.connection.execute(
            """
            INSERT INTO catalog_aliases (target_type, target_code, alias_text, normalized_alias, created_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(target_type, normalized_alias) DO UPDATE SET
              target_code = excluded.target_code,
              alias_text = excluded.alias_text,
              created_by = excluded.created_by
            """,
            (target_type, target_code, alias_text.strip(), normalized_alias, created_by, now),
        )
        self.connection.commit()
        return self.get_card_alias(target_type, alias_text)

    def get_card_network(self, code: str) -> dict[str, Any]:
        row = self.connection.execute(
            "SELECT * FROM dictionary_items WHERE dict_type = 'network' AND code = ?",
            (code,),
        ).fetchone()
        return dict(row) if row is not None else {}

    def get_card_issuer(self, code: str) -> dict[str, Any]:
        row = self.connection.execute(
            "SELECT * FROM dictionary_items WHERE dict_type = 'issuer' AND code = ?",
            (code,),
        ).fetchone()
        return dict(row) if row is not None else {}

    def get_card_product(self, code: str) -> dict[str, Any]:
        row = self.connection.execute("SELECT * FROM cards WHERE code = ?", (code,)).fetchone()
        return dict(row) if row is not None else {}

    def get_card_alias(self, target_type: str, alias_text: str) -> dict[str, Any]:
        row = self.connection.execute(
            "SELECT * FROM catalog_aliases WHERE target_type = ? AND normalized_alias = ?",
            (target_type, normalize_alias_text(alias_text)),
        ).fetchone()
        return dict(row) if row is not None else {}

    def normalize_card_catalog_value(self, target_type: str, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        row = self.connection.execute(
            """
            SELECT target_code FROM catalog_aliases
            WHERE target_type = ? AND normalized_alias = ?
            LIMIT 1
            """,
            (target_type, normalize_alias_text(stripped)),
        ).fetchone()
        return row["target_code"] if row is not None else stripped

    def is_card_catalog_value_known(self, target_type: str, code: str | None) -> bool:
        if code is None:
            return False
        if target_type in {"issuer", "network"}:
            row = self.connection.execute(
                """
                SELECT 1 FROM dictionary_items
                WHERE dict_type = ? AND code = ? AND is_active = 1
                LIMIT 1
                """,
                (target_type, code),
            ).fetchone()
            return row is not None
        if target_type != "product":
            return False
        row = self.connection.execute(
            "SELECT 1 FROM cards WHERE code = ? AND is_active = 1 LIMIT 1",
            (code,),
        ).fetchone()
        return row is not None

    def record_card_catalog_candidate(
        self,
        target_type: str,
        input_text: str,
        *,
        source: str | None = None,
        timestamp: str | None = None,
    ) -> dict[str, Any]:
        now = timestamp or utc_now()
        normalized_input = normalize_alias_text(input_text)
        self.connection.execute(
            """
            INSERT INTO card_catalog_candidates (
              target_type, input_text, normalized_input, status, occurrence_count,
              first_seen_at, last_seen_at, last_source
            )
            VALUES (?, ?, ?, 'pending', 1, ?, ?, ?)
            ON CONFLICT(target_type, normalized_input) DO UPDATE SET
              input_text = excluded.input_text,
              occurrence_count = card_catalog_candidates.occurrence_count + 1,
              last_seen_at = excluded.last_seen_at,
              last_source = excluded.last_source
            """,
            (target_type, input_text.strip(), normalized_input, now, now, source),
        )
        self.connection.commit()
        return self.get_card_catalog_candidate_by_alias(target_type, input_text)

    def get_card_catalog_candidate(self, candidate_id: int) -> dict[str, Any]:
        row = self.connection.execute(
            "SELECT * FROM card_catalog_candidates WHERE id = ?",
            (candidate_id,),
        ).fetchone()
        return dict(row) if row is not None else {}

    def get_card_catalog_candidate_by_alias(self, target_type: str, input_text: str) -> dict[str, Any]:
        row = self.connection.execute(
            """
            SELECT * FROM card_catalog_candidates
            WHERE target_type = ? AND normalized_input = ?
            """,
            (target_type, normalize_alias_text(input_text)),
        ).fetchone()
        return dict(row) if row is not None else {}

    def list_card_catalog_candidates(self, status: str | None = "pending") -> list[dict[str, Any]]:
        if status:
            rows = self.connection.execute(
                """
                SELECT * FROM card_catalog_candidates
                WHERE status = ?
                ORDER BY last_seen_at DESC, occurrence_count DESC, id DESC
                """,
                (status,),
            ).fetchall()
        else:
            rows = self.connection.execute(
                """
                SELECT * FROM card_catalog_candidates
                ORDER BY last_seen_at DESC, occurrence_count DESC, id DESC
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def resolve_card_catalog_candidate(
        self,
        candidate_id: int,
        target_code: str,
        alias_id: int | None,
        *,
        reviewed_by: str | None = None,
        timestamp: str | None = None,
    ) -> dict[str, Any]:
        now = timestamp or utc_now()
        self.connection.execute(
            """
            UPDATE card_catalog_candidates
            SET status = 'resolved',
                resolved_target_code = ?,
                resolved_alias_id = ?,
                reviewed_by = ?,
                reviewed_at = ?,
                ignored_reason = NULL
            WHERE id = ?
            """,
            (target_code, alias_id, reviewed_by, now, candidate_id),
        )
        self.connection.commit()
        return self.get_card_catalog_candidate(candidate_id)

    def ignore_card_catalog_candidate(
        self,
        candidate_id: int,
        *,
        reason: str | None = None,
        reviewed_by: str | None = None,
        timestamp: str | None = None,
    ) -> dict[str, Any]:
        now = timestamp or utc_now()
        self.connection.execute(
            """
            UPDATE card_catalog_candidates
            SET status = 'ignored',
                reviewed_by = ?,
                reviewed_at = ?,
                ignored_reason = ?
            WHERE id = ?
            """,
            (reviewed_by, now, reason, candidate_id),
        )
        self.connection.commit()
        return self.get_card_catalog_candidate(candidate_id)

    def list_card_catalog_metadata(self) -> dict[str, Any]:
        issuers = [
            {
                "code": row["code"],
                "label": row["display_name"],
                "country_code": None,
                "region_code": None,
            }
            for row in self.connection.execute(
                """
                SELECT * FROM dictionary_items
                WHERE dict_type = 'issuer' AND is_active = 1
                ORDER BY display_name, code
                """
            ).fetchall()
        ]
        networks = [
            {"code": row["code"], "label": row["display_name"]}
            for row in self.connection.execute(
                """
                SELECT * FROM dictionary_items
                WHERE dict_type = 'network' AND is_active = 1
                ORDER BY display_name, code
                """
            ).fetchall()
        ]
        products = [
            {
                "code": row["code"],
                "label": row["display_name"],
                "issuer_bank_code": row["issuer_code"],
                "card_network_code": row["network_code"],
                "country_code": row["country_code"],
                "region_code": row["region_code"],
                "card_level_code": row["card_level_code"],
                "card_type_code": row["card_type_code"],
            }
            for row in self.connection.execute(
                "SELECT * FROM cards WHERE is_active = 1 ORDER BY display_name, code"
            ).fetchall()
        ]
        aliases = [
            {
                "id": row["id"],
                "target_type": row["target_type"],
                "target_code": row["target_code"],
                "alias_text": row["alias_text"],
                "normalized_alias": row["normalized_alias"],
                "created_by": row["created_by"],
                "created_at": row["created_at"],
            }
            for row in self.connection.execute(
                "SELECT * FROM catalog_aliases ORDER BY target_type, target_code, alias_text"
            ).fetchall()
        ]
        return {"banks": issuers, "networks": networks, "products": products, "aliases": aliases}

    def create_account(self, command: CreateAccountCommand) -> Account:
        timestamp = utc_now()
        cursor = self.connection.execute(
            """
            INSERT INTO users (
              user_uid, email, email_verified, status, push_email_enabled, push_min_value_amount,
              activity_submission_permission, pending_email, pending_email_verified, closed_at, deleted_at,
              created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                command.user_uid,
                command.email,
                command.email_verified,
                command.status,
                command.push_email_enabled,
                command.push_min_value_amount,
                command.activity_submission_permission,
                command.pending_email,
                command.pending_email_verified,
                None,
                None,
                timestamp,
                timestamp,
            ),
        )
        self.connection.commit()
        return self._must_get_account_by_id(int(cursor.lastrowid))

    def create_admin_user(self, command: CreateAdminUserCommand) -> AdminUser:
        timestamp = utc_now()
        cursor = self.connection.execute(
            """
            INSERT INTO admin_users (
              email, password_hash, status, role, last_login_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                command.email,
                command.password_hash,
                command.status,
                command.role,
                None,
                timestamp,
                timestamp,
            ),
        )
        self.connection.commit()
        return self._must_get_admin_user(int(cursor.lastrowid))

    def get_admin_user_by_email(self, email: str) -> AdminUser | None:
        row = self.connection.execute("SELECT * FROM admin_users WHERE email = ?", (email,)).fetchone()
        return None if row is None else self._to_admin_user(dict(row))

    def get_admin_user_by_id(self, admin_user_id: int) -> AdminUser | None:
        row = self.connection.execute("SELECT * FROM admin_users WHERE id = ?", (admin_user_id,)).fetchone()
        return None if row is None else self._to_admin_user(dict(row))

    def touch_admin_user_login(self, admin_user_id: int, last_login_at: str) -> AdminUser:
        self.connection.execute(
            "UPDATE admin_users SET last_login_at = ?, updated_at = ? WHERE id = ?",
            (last_login_at, last_login_at, admin_user_id),
        )
        self.connection.commit()
        return self._must_get_admin_user(admin_user_id)

    def create_auth_challenge(self, command: CreateAuthChallengeCommand) -> AuthChallenge:
        created_at = utc_now()
        cursor = self.connection.execute(
            """
            INSERT INTO auth_challenges (
              email, user_uid, intent, token_hash, redirect_to, email_send_log_id,
              expires_at, consumed_at, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                command.email,
                command.user_uid,
                command.intent,
                command.token_hash,
                command.redirect_to,
                command.email_send_log_id,
                command.expires_at,
                None,
                created_at,
            ),
        )
        self.connection.commit()
        return self._must_get_auth_challenge(int(cursor.lastrowid))

    def get_auth_challenge_by_token_hash(self, token_hash: str) -> AuthChallenge | None:
        row = self.connection.execute(
            "SELECT * FROM auth_challenges WHERE token_hash = ?",
            (token_hash,),
        ).fetchone()
        return None if row is None else self._to_auth_challenge(dict(row))

    def consume_auth_challenge(self, challenge_id: int, consumed_at: str) -> AuthChallenge:
        self.connection.execute(
            "UPDATE auth_challenges SET consumed_at = ? WHERE id = ?",
            (consumed_at, challenge_id),
        )
        self.connection.commit()
        return self._must_get_auth_challenge(challenge_id)

    def create_auth_session(self, command: CreateAuthSessionCommand) -> AuthSession:
        created_at = utc_now()
        cursor = self.connection.execute(
            """
            INSERT INTO auth_sessions (
              session_token_hash, user_uid, session_type, status, created_at,
              expires_at, revoked_at, last_seen_at, ip_address, user_agent
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                command.session_token_hash,
                command.user_uid,
                command.session_type,
                command.status,
                created_at,
                command.expires_at,
                None,
                created_at,
                command.ip_address,
                command.user_agent,
            ),
        )
        self.connection.commit()
        return self._must_get_auth_session(int(cursor.lastrowid))

    def get_auth_session_by_token_hash(self, session_token_hash: str) -> AuthSession | None:
        row = self.connection.execute(
            "SELECT * FROM auth_sessions WHERE session_token_hash = ?",
            (session_token_hash,),
        ).fetchone()
        return None if row is None else self._to_auth_session(dict(row))

    def touch_auth_session(self, session_id: int, last_seen_at: str) -> AuthSession:
        self.connection.execute(
            "UPDATE auth_sessions SET last_seen_at = ? WHERE id = ?",
            (last_seen_at, session_id),
        )
        self.connection.commit()
        return self._must_get_auth_session(session_id)

    def revoke_auth_session(self, session_id: int, revoked_at: str) -> AuthSession:
        self.connection.execute(
            "UPDATE auth_sessions SET status = ?, revoked_at = ? WHERE id = ?",
            ("revoked", revoked_at, session_id),
        )
        self.connection.commit()
        return self._must_get_auth_session(session_id)

    def get_account_by_email(self, email: str) -> Account | None:
        row = self.connection.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        return None if row is None else self._to_account(dict(row))

    def get_account_by_user_uid(self, user_uid: str) -> Account | None:
        row = self.connection.execute("SELECT * FROM users WHERE user_uid = ?", (user_uid,)).fetchone()
        return None if row is None else self._to_account(dict(row))

    def list_accounts(self, keyword: str, limit: int = 20) -> list[Account]:
        normalized = keyword.strip()
        if not normalized:
            return []
        like = f"%{normalized}%"
        rows = self.connection.execute(
            """
            SELECT * FROM users
            WHERE user_uid LIKE ? OR email LIKE ?
            ORDER BY updated_at DESC, id DESC
            LIMIT ?
            """,
            (like, like, limit),
        ).fetchall()
        return [self._to_account(dict(row)) for row in rows]

    def update_account(self, user_uid: str, command: UpdateAccountCommand) -> Account:
        current = self.get_account_by_user_uid(user_uid)
        if current is None:
            raise KeyError(f"account {user_uid} not found")
        command_payload = asdict(command)
        clear_pending_email = bool(command_payload.pop("clear_pending_email", False))
        clear_closed_at = bool(command_payload.pop("clear_closed_at", False))
        updates = {key: value for key, value in command_payload.items() if value is not None}
        if clear_pending_email:
            updates["pending_email"] = None
        if clear_closed_at:
            updates["closed_at"] = None
        if not updates:
            return current
        updates["updated_at"] = utc_now()
        assignments = ", ".join(f"{field} = ?" for field in updates)
        values = list(updates.values()) + [user_uid]
        self.connection.execute(f"UPDATE users SET {assignments} WHERE user_uid = ?", values)
        self.connection.commit()
        updated = self.get_account_by_user_uid(user_uid)
        if updated is None:
            raise KeyError(f"account {user_uid} not found")
        return updated

    def delete_account(self, user_uid: str, deleted_at: str, anonymized_email: str) -> Account:
        self.connection.execute(
            """
            UPDATE users
            SET email = ?, email_verified = 0, status = ?, push_email_enabled = 0,
                pending_email = NULL, pending_email_verified = 0, deleted_at = ?, updated_at = ?
            WHERE user_uid = ?
            """,
            (
                anonymized_email,
                int(AccountStatus.DELETED),
                deleted_at,
                deleted_at,
                user_uid,
            ),
        )
        self.connection.commit()
        updated = self.get_account_by_user_uid(user_uid)
        if updated is None:
            raise KeyError(f"account {user_uid} not found")
        return updated

    def log_account_status_transition(
        self,
        user_uid: str,
        from_status: int | None,
        to_status: int,
        reason_code: str,
        operator_user_id: str | None,
        created_at: str,
    ) -> None:
        account = self.get_account_by_user_uid(user_uid)
        if account is None:
            raise KeyError(f"account {user_uid} not found")
        self.connection.execute(
            """
            INSERT INTO account_status_logs (
              user_id, from_status, to_status, reason_code, operator_user_id, created_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (account.id, from_status, to_status, reason_code, operator_user_id, created_at),
        )
        self.connection.commit()

    def save_resend_webhook_event(
        self,
        svix_id: str,
        svix_timestamp: str,
        event_type: str,
        resend_email_id: str | None,
        payload: str,
        received_at: str,
    ) -> bool:
        cursor = self.connection.execute(
            """
            INSERT OR IGNORE INTO resend_webhook_events (
              svix_id, svix_timestamp, event_type, resend_email_id, payload, received_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (svix_id, svix_timestamp, event_type, resend_email_id, payload, received_at),
        )
        self.connection.commit()
        return cursor.rowcount > 0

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
        created_at: str,
    ) -> EmailSendLog:
        cursor = self.connection.execute(
            """
            INSERT INTO email_send_logs (
              provider, scene, recipient_email, recipient_email_masked, subject, status,
              resend_email_id, error_code, error_message, last_webhook_event, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
        self.connection.commit()
        return self._must_get_email_send_log(int(cursor.lastrowid))

    def update_email_send_log(
        self,
        email_log_id: int,
        *,
        status: str | None = None,
        resend_email_id: str | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
        last_webhook_event: str | None = None,
        updated_at: str,
    ) -> EmailSendLog:
        updates = {"updated_at": updated_at}
        if status is not None:
            updates["status"] = status
        if resend_email_id is not None:
            updates["resend_email_id"] = resend_email_id
        if error_code is not None:
            updates["error_code"] = error_code
        if error_message is not None:
            updates["error_message"] = error_message
        if last_webhook_event is not None:
            updates["last_webhook_event"] = last_webhook_event
        assignments = ", ".join(f"{field} = ?" for field in updates)
        self.connection.execute(
            f"UPDATE email_send_logs SET {assignments} WHERE id = ?",
            [*updates.values(), email_log_id],
        )
        self.connection.commit()
        return self._must_get_email_send_log(email_log_id)

    def get_email_send_log(self, email_log_id: int) -> EmailSendLog | None:
        row = self.connection.execute("SELECT * FROM email_send_logs WHERE id = ?", (email_log_id,)).fetchone()
        return None if row is None else self._to_email_send_log(dict(row))

    def get_email_send_log_by_resend_email_id(self, resend_email_id: str) -> EmailSendLog | None:
        row = self.connection.execute(
            "SELECT * FROM email_send_logs WHERE resend_email_id = ? ORDER BY id DESC LIMIT 1",
            (resend_email_id,),
        ).fetchone()
        return None if row is None else self._to_email_send_log(dict(row))

    def create_activity(self, command: CreateActivityCommand) -> Activity:
        timestamp = utc_now()
        cursor = self.connection.execute(
            """
            INSERT INTO wool_activities (
              title, summary, content, source_url, source_type, source_note,
              deep_link, landing_page_url, image_url, image_asset_id, activity_type, event_type_code, issuer_bank_code,
              issuer_bank_name, card_network_code, card_network_name, card_product_code,
              card_product_name, card_level_requirement, card_type_restriction, country_code, region_code, reward_detail,
              estimated_value_amount, claim_reminder_enabled, claim_delay_days, claim_release_time, claim_notify_at, claim_starts_at, claim_note,
              participation_condition, participation_steps, risk_tip, value_score,
              raw_data, issuer_entity, issuer_group, card_network, card_product, card_type_constraint,
              card_level_min, normalization_status, normalization_confidence, normalization_version, normalized_at,
              urgency_level_code, tags, start_at, end_at, lifecycle_status, verification_status,
              review_note, created_by, reviewed_by, published_at, offline_at,
              deleted_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                command.issuer_bank_name,
                command.card_network_code,
                command.card_network_name,
                command.card_product_code,
                command.card_product_name,
                command.card_level_requirement,
                command.card_type_restriction,
                command.country_code,
                command.region_code,
                command.reward_detail,
                command.estimated_value_amount,
                command.claim_reminder_enabled,
                command.claim_delay_days,
                command.claim_release_time,
                command.claim_notify_at,
                command.claim_starts_at,
                command.claim_note,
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
                int(LifecycleStatus.PENDING_REVIEW),
                int(VerificationStatus.PENDING),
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
        self.connection.commit()
        activity_id = int(cursor.lastrowid)
        return self._must_get(activity_id)

    def get_activity(self, activity_id: int) -> Activity | None:
        row = self.fetch_activity_row(activity_id)
        if row is None:
            return None
        return self._to_activity(row)

    def update_activity(self, activity_id: int, command: UpdateActivityCommand) -> Activity:
        current = self._must_get(activity_id)
        updates = {key: value for key, value in asdict(command).items() if value is not None}
        if not updates:
            return current
        updates["updated_at"] = utc_now()
        assignments = ", ".join(f"{field} = ?" for field in updates)
        values = list(updates.values()) + [activity_id]
        self.connection.execute(
            f"UPDATE wool_activities SET {assignments} WHERE id = ?",
            values,
        )
        self.connection.commit()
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
        self.connection.execute(
            """
            UPDATE wool_activities
            SET lifecycle_status = ?, verification_status = ?, review_note = ?,
                reviewed_by = COALESCE(?, reviewed_by),
                published_at = COALESCE(?, published_at),
                offline_at = COALESCE(?, offline_at),
                deleted_at = COALESCE(?, deleted_at),
                updated_at = ?
            WHERE id = ?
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
        self.connection.execute(
            """
            INSERT INTO wool_activity_status_logs (
              activity_id, from_status, to_status, reason_code, reason_detail, operator_user_id, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (activity_id, from_status, to_status, reason_code, reason_detail, operator_user_id, created_at),
        )
        self.connection.commit()

    def fetch_activity_row(self, activity_id: int) -> dict[str, Any] | None:
        cursor = self.connection.execute("SELECT * FROM wool_activities WHERE id = ?", (activity_id,))
        row = cursor.fetchone()
        return None if row is None else dict(row)

    def list_activities(self, query: ActivityListQuery) -> ActivityListResult:
        where_clauses: list[str] = []
        values: list[Any] = []
        if query.keyword:
            where_clauses.append("(title LIKE ? OR summary LIKE ? OR tags LIKE ?)")
            keyword = f"%{query.keyword}%"
            values.extend([keyword, keyword, keyword])
        if query.activity_type:
            where_clauses.append("activity_type = ?")
            values.append(query.activity_type)
        if query.issuer_bank_code:
            where_clauses.append("issuer_bank_code = ?")
            values.append(query.issuer_bank_code)
        if query.card_network_code:
            where_clauses.append("card_network_code = ?")
            values.append(query.card_network_code)
        if query.event_type_code:
            where_clauses.append("event_type_code = ?")
            values.append(query.event_type_code)
        if query.lifecycle_status is not None:
            where_clauses.append("lifecycle_status = ?")
            values.append(query.lifecycle_status)
        if query.verification_status is not None:
            where_clauses.append("verification_status = ?")
            values.append(query.verification_status)
        if query.created_by:
            where_clauses.append("created_by = ?")
            values.append(query.created_by)

        where_sql = ""
        if where_clauses:
            where_sql = "WHERE " + " AND ".join(where_clauses)

        total_cursor = self.connection.execute(f"SELECT COUNT(*) AS total FROM wool_activities {where_sql}", values)
        total = int(total_cursor.fetchone()["total"])
        limit = query.page_size
        offset = (query.page - 1) * query.page_size
        rows = self.connection.execute(
            f"""
            SELECT * FROM wool_activities
            {where_sql}
            ORDER BY updated_at DESC, id DESC
            LIMIT ? OFFSET ?
            """,
            [*values, limit, offset],
        ).fetchall()
        items = [self._to_activity(dict(row)) for row in rows]
        return ActivityListResult(items=items, total=total, page=query.page, page_size=query.page_size)

    def list_online_activities(self) -> list[Activity]:
        rows = self.connection.execute(
            """
            SELECT * FROM wool_activities
            WHERE lifecycle_status = ?
            ORDER BY updated_at DESC, id DESC
            """,
            (int(LifecycleStatus.ONLINE),),
        ).fetchall()
        return [self._to_activity(dict(row)) for row in rows]

    @staticmethod
    def _user_card_raw_product(raw_data: str | None) -> str | None:
        if not raw_data:
            return None
        try:
            payload = json.loads(raw_data)
        except json.JSONDecodeError:
            return None
        if not isinstance(payload, dict):
            return None
        value = payload.get("card_product_code")
        return value.strip() if isinstance(value, str) else value

    @staticmethod
    def _user_card_select_sql() -> str:
        return """
            SELECT
              uc.id,
              uc.user_id,
              uc.activity_type,
              uc.raw_data,
              uc.card_code,
              COALESCE(JSON_UNQUOTE(json_extract(uc.raw_data, '$.issuer_bank_code')), c.issuer_code) AS issuer_bank_code,
              COALESCE(JSON_UNQUOTE(json_extract(uc.raw_data, '$.country_code')), c.country_code) AS country_code,
              COALESCE(JSON_UNQUOTE(json_extract(uc.raw_data, '$.region_code')), c.region_code) AS region_code,
              COALESCE(JSON_UNQUOTE(json_extract(uc.raw_data, '$.card_network_code')), c.network_code) AS card_network_code,
              COALESCE(uc.card_product, JSON_UNQUOTE(json_extract(uc.raw_data, '$.card_product_code')), c.code, uc.card_code) AS card_product_code,
              COALESCE(JSON_UNQUOTE(json_extract(uc.raw_data, '$.card_level_code')), c.card_level_code) AS card_level_code,
              COALESCE(JSON_UNQUOTE(json_extract(uc.raw_data, '$.card_type_code')), c.card_type_code) AS card_type_code,
              COALESCE(JSON_UNQUOTE(json_extract(uc.raw_data, '$.issuer_bank_code')), c.issuer_code) AS issuer_entity,
              c.issuer_group,
              COALESCE(JSON_UNQUOTE(json_extract(uc.raw_data, '$.card_network_code')), c.network_code) AS card_network,
              COALESCE(uc.card_product, JSON_UNQUOTE(json_extract(uc.raw_data, '$.card_product_code')), c.code, uc.card_code) AS card_product,
              COALESCE(JSON_UNQUOTE(json_extract(uc.raw_data, '$.card_type_code')), c.card_type_code) AS card_type,
              COALESCE(JSON_UNQUOTE(json_extract(uc.raw_data, '$.card_level_code')), c.card_level_code) AS card_level,
              uc.normalization_status,
              uc.normalization_confidence,
              uc.normalization_version,
              uc.normalized_at,
              uc.alias,
              uc.is_deleted,
              uc.created_at,
              uc.updated_at,
              uc.deleted_at
            FROM user_cards uc
            LEFT JOIN cards c ON c.code = uc.card_code
        """

    def create_user_card(self, command: CreateUserCardCommand) -> UserCard:
        timestamp = utc_now()
        cursor = self.connection.execute(
            """
            INSERT INTO user_cards (
              user_id, activity_type, raw_data, card_code, card_product,
              normalization_status, normalization_confidence, normalization_version, normalized_at,
              alias, is_deleted, created_at, updated_at, deleted_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
            """,
            (
                command.user_id,
                command.activity_type,
                command.raw_data,
                command.card_code,
                self._user_card_raw_product(command.raw_data),
                command.normalization_status,
                command.normalization_confidence,
                command.normalization_version,
                command.normalized_at,
                command.alias,
                timestamp,
                timestamp,
                None,
            ),
        )
        self.connection.commit()
        card_id = int(cursor.lastrowid)
        return self._must_get_user_card(card_id, command.user_id)

    def get_user_card(self, card_id: int, user_id: str) -> UserCard | None:
        row = self.fetch_user_card_row(card_id, user_id)
        if row is None:
            return None
        return self._to_user_card(row)

    def update_user_card(self, card_id: int, user_id: str, command: UpdateUserCardCommand) -> UserCard | None:
        current = self.get_user_card(card_id, user_id)
        if current is None:
            return None
        updates = {key: value for key, value in asdict(command).items() if value is not None}
        if command.raw_data is not None:
            updates["card_product"] = self._user_card_raw_product(command.raw_data)
        if not updates:
            return current
        updates["updated_at"] = utc_now()
        assignments = ", ".join(f"{field} = ?" for field in updates)
        values = list(updates.values()) + [card_id, user_id]
        self.connection.execute(
            f"UPDATE user_cards SET {assignments} WHERE id = ? AND user_id = ? AND is_deleted = 0",
            values,
        )
        self.connection.commit()
        return self._must_get_user_card(card_id, user_id)

    def delete_user_card(self, card_id: int, user_id: str, deleted_at: str) -> UserCard | None:
        current = self.get_user_card(card_id, user_id)
        if current is None:
            return None
        self.connection.execute(
            """
            UPDATE user_cards
            SET is_deleted = 1, deleted_at = ?, updated_at = ?
            WHERE id = ? AND user_id = ? AND is_deleted = 0
            """,
            (deleted_at, deleted_at, card_id, user_id),
        )
        self.connection.commit()
        row = self._fetch_user_card_row(card_id, user_id, include_deleted=True)
        return None if row is None else self._to_user_card(row)

    def list_user_cards(self, query: UserCardListQuery) -> UserCardListResult:
        where_clauses = ["uc.user_id = ?", "uc.is_deleted = 0"]
        values: list[Any] = [query.user_id]
        if query.issuer_bank_code:
            where_clauses.append("COALESCE(JSON_UNQUOTE(json_extract(uc.raw_data, '$.issuer_bank_code')), c.issuer_code) = ?")
            values.append(query.issuer_bank_code)
        if query.country_code:
            where_clauses.append("COALESCE(JSON_UNQUOTE(json_extract(uc.raw_data, '$.country_code')), c.country_code) = ?")
            values.append(query.country_code)
        if query.region_code:
            where_clauses.append("COALESCE(JSON_UNQUOTE(json_extract(uc.raw_data, '$.region_code')), c.region_code) = ?")
            values.append(query.region_code)
        if query.card_type_code:
            where_clauses.append("COALESCE(JSON_UNQUOTE(json_extract(uc.raw_data, '$.card_type_code')), c.card_type_code) = ?")
            values.append(query.card_type_code)
        where_sql = "WHERE " + " AND ".join(where_clauses)
        total_cursor = self.connection.execute(
            f"SELECT COUNT(*) AS total FROM user_cards uc LEFT JOIN cards c ON c.code = uc.card_code {where_sql}",
            values,
        )
        total = int(total_cursor.fetchone()["total"])
        offset = (query.page - 1) * query.page_size
        rows = self.connection.execute(
            f"""
            {self._user_card_select_sql()}
            {where_sql}
            ORDER BY uc.updated_at DESC, uc.id DESC
            LIMIT ? OFFSET ?
            """,
            [*values, query.page_size, offset],
        ).fetchall()
        items = [self._to_user_card(dict(row)) for row in rows]
        return UserCardListResult(items=items, total=total, page=query.page, page_size=query.page_size)

    def find_duplicate_user_card(
        self,
        user_id: str,
        issuer_bank_code: str,
        card_product_code: str | None,
    ) -> UserCard | None:
        row = self.connection.execute(
            f"""
            {self._user_card_select_sql()}
            WHERE uc.user_id = ?
              AND COALESCE(JSON_UNQUOTE(json_extract(uc.raw_data, '$.issuer_bank_code')), c.issuer_code) = ?
              AND uc.is_deleted = 0
              AND ((uc.card_code = ?) OR (uc.card_code IS NULL AND ? IS NULL))
            ORDER BY uc.id DESC
            LIMIT 1
            """,
            (
                user_id,
                issuer_bank_code,
                card_product_code,
                card_product_code,
            ),
        ).fetchone()
        return None if row is None else self._to_user_card(dict(row))

    def fetch_user_card_row(self, card_id: int, user_id: str) -> dict[str, Any] | None:
        return self._fetch_user_card_row(card_id, user_id)

    def _fetch_user_card_row(
        self,
        card_id: int,
        user_id: str,
        *,
        include_deleted: bool = False,
    ) -> dict[str, Any] | None:
        deleted_sql = "" if include_deleted else "AND uc.is_deleted = 0"
        cursor = self.connection.execute(
            f"""
            {self._user_card_select_sql()}
            WHERE uc.id = ? AND uc.user_id = ? {deleted_sql}
            """,
            (card_id, user_id),
        )
        row = cursor.fetchone()
        return None if row is None else dict(row)

    def list_all_user_cards(self, user_id: str) -> list[UserCard]:
        rows = self.connection.execute(
            f"""
            {self._user_card_select_sql()}
            WHERE uc.user_id = ? AND uc.is_deleted = 0
            ORDER BY uc.updated_at DESC, uc.id DESC
            """,
            (user_id,),
        ).fetchall()
        return [self._to_user_card(dict(row)) for row in rows]

    def rebuild_activity_recall_keys(self, activity_id: int) -> None:
        activity = self._must_get(activity_id)
        self.connection.execute("DELETE FROM activity_recall_keys WHERE activity_id = ?", (activity_id,))
        timestamp = utc_now()
        for key_type, key_value in self._activity_recall_pairs(activity):
            self.connection.execute(
                """
                INSERT INTO activity_recall_keys (
                  activity_id, activity_type, key_type, key_value, created_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (activity.id, activity.activity_type, key_type, key_value, timestamp),
            )
        self.connection.commit()

    def rebuild_user_card_recall_keys(self, card_id: int, user_id: str) -> None:
        self.connection.execute("DELETE FROM user_entity_recall_keys WHERE user_entity_id = ?", (card_id,))
        card = self.get_user_card(card_id, user_id)
        if card is None:
            self.connection.commit()
            return
        timestamp = utc_now()
        for key_type, key_value in self._user_card_recall_pairs(card):
            self.connection.execute(
                """
                INSERT INTO user_entity_recall_keys (
                  user_id, user_entity_id, activity_type, key_type, key_value, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (card.user_id, card.id, card.activity_type, key_type, key_value, timestamp),
            )
        self.connection.commit()

    def query_activity_candidates(self, activity_type: str, query_keys: list[tuple[str, str]]) -> list[dict[str, Any]]:
        if not query_keys:
            return []
        selects = ["SELECT ? AS key_type, ? AS key_value"]
        selects.extend(["UNION ALL SELECT ?, ?"] * (len(query_keys) - 1))
        params: list[Any] = []
        for key_type, key_value in query_keys:
            params.extend([key_type, key_value])
        params.append(activity_type)
        rows = self.connection.execute(
            f"""
            SELECT ark.activity_id, COUNT(*) AS matched_key_count
            FROM activity_recall_keys ark
            JOIN (
              {' '.join(selects)}
            ) AS user_keys
              ON ark.key_type = user_keys.key_type
             AND ark.key_value = user_keys.key_value
            WHERE ark.activity_type = ?
            GROUP BY ark.activity_id
            ORDER BY matched_key_count DESC, ark.activity_id DESC
            """,
            params,
        ).fetchall()
        return [dict(row) for row in rows]

    def replace_user_activity_matches(
        self,
        user_id: str,
        source_user_entity_id: int,
        activity_type: str,
        results: list[dict[str, Any]],
    ) -> None:
        now = utc_now()
        self.connection.execute(
            """
            UPDATE user_activity_matches
            SET invalidated_at = COALESCE(invalidated_at, ?)
            WHERE user_id = ? AND source_user_entity_id = ? AND activity_type = ? AND invalidated_at IS NULL
            """,
            (now, user_id, source_user_entity_id, activity_type),
        )
        for result in results:
            self.connection.execute(
                """
                INSERT INTO user_activity_matches (
                  user_id, activity_type, source_user_entity_id, activity_id, eligible,
                  match_score, confidence_score, failed_constraint_codes_json,
                  passed_constraint_codes_json, explanation_codes_json, rule_version,
                  computed_at, invalidated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
                """,
                (
                    result["user_id"],
                    result["activity_type"],
                    result["source_user_entity_id"],
                    result["activity_id"],
                    1 if result["eligible"] else 0,
                    result.get("match_score"),
                    result.get("confidence_score"),
                    result.get("failed_constraint_codes_json"),
                    result.get("passed_constraint_codes_json"),
                    result.get("explanation_codes_json"),
                    result.get("rule_version", "v2"),
                    result.get("computed_at", now),
                ),
            )
        self.connection.commit()

    def list_active_user_activity_matches(self, user_id: str) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            """
            SELECT * FROM user_activity_matches
            WHERE user_id = ? AND invalidated_at IS NULL
            ORDER BY eligible DESC, match_score DESC, activity_id DESC
            """,
            (user_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    def query_user_card_candidates_for_activity(self, activity_id: int) -> list[dict[str, Any]]:
        """Return (user_entity_id, user_id) for user cards whose recall keys overlap with an activity."""
        rows = self.connection.execute(
            """
            SELECT DISTINCT uerk.user_entity_id, uerk.user_id
            FROM activity_recall_keys ark
            JOIN user_entity_recall_keys uerk
              ON uerk.activity_type = ark.activity_type
              AND uerk.key_type = ark.key_type
              AND uerk.key_value = ark.key_value
            WHERE ark.activity_id = ?
            """,
            (activity_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    def list_pending_push_targets(
        self, activity_id: int | None = None, user_id: str | None = None
    ) -> list[dict[str, Any]]:
        """Return (user_id, activity_id) pairs for eligible matches not yet dispatched.

        Both filters are optional and combinable:
        - activity_id: limit to a specific activity (used after publish)
        - user_id: limit to a specific user (used after card create/update)
        """
        conditions = [
            "m.eligible = 1",
            "m.invalidated_at IS NULL",
            "a.lifecycle_status = 130",
            "u.status = 20",
            "u.push_email_enabled = 1",
            "(u.push_min_value_amount IS NULL OR a.estimated_value_amount IS NULL OR a.estimated_value_amount >= u.push_min_value_amount)",
            "d.id IS NULL",
        ]
        params: list = []
        if activity_id is not None:
            conditions.append("m.activity_id = ?")
            params.append(activity_id)
        if user_id is not None:
            conditions.append("m.user_id = ?")
            params.append(user_id)
        rows = self.connection.execute(
            f"""
            SELECT m.user_id, m.activity_id
            FROM user_activity_matches m
            JOIN users u ON u.user_uid = m.user_id
            LEFT JOIN activity_push_dispatches d
              ON d.activity_id = m.activity_id AND d.user_id = m.user_id
            JOIN wool_activities a ON a.id = m.activity_id
            WHERE {" AND ".join(conditions)}
            """,
            params,
        ).fetchall()
        return [dict(row) for row in rows]

    def record_push_dispatch(self, activity_id: int, user_id: str, email_log_id: int | None, sent_at: str) -> None:
        self.connection.execute(
            """
            INSERT OR IGNORE INTO activity_push_dispatches (activity_id, user_id, email_log_id, sent_at)
            VALUES (?, ?, ?, ?)
            """,
            (activity_id, user_id, email_log_id, sent_at),
        )
        self.connection.commit()

    def list_pending_claim_targets(
        self,
        *,
        current_time: str,
        activity_id: int | None = None,
        user_id: str | None = None,
    ) -> list[dict[str, Any]]:
        conditions = [
            "m.eligible = 1",
            "m.invalidated_at IS NULL",
            "a.lifecycle_status = 130",
            "u.status = 20",
            "u.push_email_enabled = 1",
            "a.claim_reminder_enabled = 1",
            "a.claim_notify_at IS NOT NULL",
            "a.claim_notify_at <= ?",
            "d.id IS NULL",
        ]
        params: list[Any] = [current_time]
        if activity_id is not None:
            conditions.append("a.id = ?")
            params.append(activity_id)
        if user_id is not None:
            conditions.append("m.user_id = ?")
            params.append(user_id)
        rows = self.connection.execute(
            f"""
            SELECT m.user_id, m.activity_id
            FROM user_activity_matches m
            JOIN users u ON u.user_uid = m.user_id
            JOIN wool_activities a ON a.id = m.activity_id
            LEFT JOIN activity_claim_dispatches d
              ON d.activity_id = m.activity_id AND d.user_id = m.user_id
            WHERE {" AND ".join(conditions)}
            """,
            params,
        ).fetchall()
        return [dict(row) for row in rows]

    def record_claim_dispatch(self, activity_id: int, user_id: str, email_log_id: int | None, sent_at: str) -> None:
        self.connection.execute(
            """
            INSERT OR IGNORE INTO activity_claim_dispatches (activity_id, user_id, email_log_id, sent_at)
            VALUES (?, ?, ?, ?)
            """,
            (activity_id, user_id, email_log_id, sent_at),
        )
        self.connection.commit()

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

    @staticmethod
    def _user_card_recall_pairs(card: UserCard) -> list[tuple[str, str]]:
        pairs: list[tuple[str, str]] = []
        if card.activity_type:
            pairs.append(("activity_type", card.activity_type))
        if card.issuer_entity:
            pairs.append(("issuer_entity", card.issuer_entity))
        if card.issuer_group:
            pairs.append(("issuer_group", card.issuer_group))
        if card.card_network:
            pairs.append(("card_network", card.card_network))
        if card.card_code:
            pairs.append(("card_product", card.card_code))
        if card.card_product:
            pairs.append(("card_product", card.card_product))
        if card.region_code:
            pairs.append(("region", card.region_code))
        elif card.country_code:
            pairs.append(("country", card.country_code))
        return pairs

    def _must_get(self, activity_id: int) -> Activity:
        row = self.fetch_activity_row(activity_id)
        if row is None:
            raise KeyError(f"activity {activity_id} not found")
        return self._to_activity(row)

    def _must_get_user_card(self, card_id: int, user_id: str) -> UserCard:
        row = self.fetch_user_card_row(card_id, user_id)
        if row is None:
            raise KeyError(f"user card {card_id} not found")
        return self._to_user_card(row)

    def _must_get_account_by_id(self, account_id: int) -> Account:
        row = self.connection.execute("SELECT * FROM users WHERE id = ?", (account_id,)).fetchone()
        if row is None:
            raise KeyError(f"account {account_id} not found")
        return self._to_account(dict(row))

    def _must_get_email_send_log(self, email_log_id: int) -> EmailSendLog:
        row = self.connection.execute("SELECT * FROM email_send_logs WHERE id = ?", (email_log_id,)).fetchone()
        if row is None:
            raise KeyError(f"email send log {email_log_id} not found")
        return self._to_email_send_log(dict(row))

    def _must_get_auth_challenge(self, challenge_id: int) -> AuthChallenge:
        row = self.connection.execute("SELECT * FROM auth_challenges WHERE id = ?", (challenge_id,)).fetchone()
        if row is None:
            raise KeyError(f"auth challenge {challenge_id} not found")
        return self._to_auth_challenge(dict(row))

    def _must_get_auth_session(self, session_id: int) -> AuthSession:
        row = self.connection.execute("SELECT * FROM auth_sessions WHERE id = ?", (session_id,)).fetchone()
        if row is None:
            raise KeyError(f"auth session {session_id} not found")
        return self._to_auth_session(dict(row))

    def _must_get_admin_user(self, admin_user_id: int) -> AdminUser:
        row = self.connection.execute("SELECT * FROM admin_users WHERE id = ?", (admin_user_id,)).fetchone()
        if row is None:
            raise KeyError(f"admin user {admin_user_id} not found")
        return self._to_admin_user(dict(row))

    def _must_get_file_asset(self, asset_id: int) -> FileAsset:
        row = self.connection.execute("SELECT * FROM file_assets WHERE id = ?", (asset_id,)).fetchone()
        if row is None:
            raise KeyError(f"file asset {asset_id} not found")
        return self._to_file_asset(dict(row))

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
        cursor = self.connection.execute(
            """
            INSERT INTO file_assets (
              storage_backend, bucket_name, object_key, file_category, original_filename,
              content_type, size_bytes, md5_hex, created_by, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
        self.connection.commit()
        return self._must_get_file_asset(int(cursor.lastrowid))

    def get_file_asset(self, asset_id: int) -> FileAsset | None:
        row = self.connection.execute("SELECT * FROM file_assets WHERE id = ?", (asset_id,)).fetchone()
        return None if row is None else self._to_file_asset(dict(row))

    @staticmethod
    def _to_activity(row: dict[str, Any]) -> Activity:
        row.setdefault("estimated_value_amount", None)
        row.setdefault("image_asset_id", None)
        return Activity(**row)

    @staticmethod
    def _to_file_asset(row: dict[str, Any]) -> FileAsset:
        return FileAsset(**dict(row))

    @staticmethod
    def _to_user_card(row: dict[str, Any]) -> UserCard:
        return UserCard(**dict(row))

    @staticmethod
    def _to_account(row: dict[str, Any]) -> Account:
        row.setdefault("push_min_value_amount", None)
        row.setdefault("activity_submission_permission", "submit_only")
        return Account(**dict(row))

    @staticmethod
    def _to_email_send_log(row: dict[str, Any]) -> EmailSendLog:
        return EmailSendLog(**dict(row))

    @staticmethod
    def _to_auth_challenge(row: dict[str, Any]) -> AuthChallenge:
        return AuthChallenge(**dict(row))

    @staticmethod
    def _to_auth_session(row: dict[str, Any]) -> AuthSession:
        return AuthSession(**dict(row))

    @staticmethod
    def _to_admin_user(row: dict[str, Any]) -> AdminUser:
        return AdminUser(**dict(row))


def create_sqlite_repository(database_url: str = ":memory:") -> SQLiteActivityRepository:
    connection = sqlite3.connect(database_url, check_same_thread=False)
    return SQLiteActivityRepository(connection)
