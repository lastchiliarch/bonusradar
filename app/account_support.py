from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import os
import secrets
from typing import Any, Callable

from .email_delivery import EmailDeliveryError, EmailSender, FakeEmailSender, ResendEmailSender, create_email_sender_from_env


@dataclass(slots=True)
class VerificationCodeRecord:
    email: str
    scene: str
    code_hash: str
    expires_at: str
    attempt_count: int = 0
    consumed_at: str | None = None
    last_sent_at: str | None = None
    locked_at: str | None = None


class VerificationCodeStore(ABC):
    @abstractmethod
    def save_code(self, record: VerificationCodeRecord) -> None:
        raise NotImplementedError

    @abstractmethod
    def get_active_code(self, email: str, scene: str) -> VerificationCodeRecord | None:
        raise NotImplementedError

    @abstractmethod
    def mark_consumed(self, email: str, scene: str, consumed_at: str) -> None:
        raise NotImplementedError

    @abstractmethod
    def increment_attempts(self, email: str, scene: str, locked_at: str | None = None) -> int:
        raise NotImplementedError

    @abstractmethod
    def delete_codes(self, email: str, scene: str | None = None) -> None:
        raise NotImplementedError


class InMemoryVerificationCodeStore(VerificationCodeStore):
    def __init__(self) -> None:
        self._records: dict[tuple[str, str], VerificationCodeRecord] = {}

    def save_code(self, record: VerificationCodeRecord) -> None:
        self._records[(record.email, record.scene)] = record

    def get_active_code(self, email: str, scene: str) -> VerificationCodeRecord | None:
        return self._records.get((email, scene))

    def mark_consumed(self, email: str, scene: str, consumed_at: str) -> None:
        record = self._records.get((email, scene))
        if record is not None:
            record.consumed_at = consumed_at

    def increment_attempts(self, email: str, scene: str, locked_at: str | None = None) -> int:
        record = self._records.get((email, scene))
        if record is None:
            return 0
        record.attempt_count += 1
        if locked_at is not None:
            record.locked_at = locked_at
        return record.attempt_count

    def delete_codes(self, email: str, scene: str | None = None) -> None:
        if scene is not None:
            self._records.pop((email, scene), None)
            return
        keys = [key for key in self._records if key[0] == email]
        for key in keys:
            self._records.pop(key, None)


class SQLiteVerificationCodeStore(VerificationCodeStore):
    def __init__(self, connection: Any) -> None:
        self.connection = connection
        self._ensure_schema()

    def _ensure_schema(self) -> None:
        self.connection.execute(
            """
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
            )
            """
        )
        self.connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_verification_codes_expires_at
              ON verification_codes(expires_at)
            """
        )
        self.connection.commit()

    def save_code(self, record: VerificationCodeRecord) -> None:
        now = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        self.connection.execute(
            """
            INSERT INTO verification_codes (
              email, scene, code_hash, expires_at, attempt_count,
              consumed_at, last_sent_at, locked_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(email, scene) DO UPDATE SET
              code_hash = excluded.code_hash,
              expires_at = excluded.expires_at,
              attempt_count = excluded.attempt_count,
              consumed_at = excluded.consumed_at,
              last_sent_at = excluded.last_sent_at,
              locked_at = excluded.locked_at,
              updated_at = excluded.updated_at
            """,
            (
                record.email,
                record.scene,
                record.code_hash,
                record.expires_at,
                record.attempt_count,
                record.consumed_at,
                record.last_sent_at,
                record.locked_at,
                now,
                now,
            ),
        )
        self.connection.commit()

    def get_active_code(self, email: str, scene: str) -> VerificationCodeRecord | None:
        row = self.connection.execute(
            """
            SELECT email, scene, code_hash, expires_at, attempt_count,
                   consumed_at, last_sent_at, locked_at
            FROM verification_codes
            WHERE email = ? AND scene = ?
            """,
            (email, scene),
        ).fetchone()
        return None if row is None else _verification_code_record_from_mapping(dict(row))

    def mark_consumed(self, email: str, scene: str, consumed_at: str) -> None:
        self.connection.execute(
            """
            UPDATE verification_codes
            SET consumed_at = ?, updated_at = ?
            WHERE email = ? AND scene = ?
            """,
            (consumed_at, consumed_at, email, scene),
        )
        self.connection.commit()

    def increment_attempts(self, email: str, scene: str, locked_at: str | None = None) -> int:
        updated_at = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        self.connection.execute(
            """
            UPDATE verification_codes
            SET attempt_count = attempt_count + 1,
                locked_at = COALESCE(?, locked_at),
                updated_at = ?
            WHERE email = ? AND scene = ?
            """,
            (locked_at, updated_at, email, scene),
        )
        self.connection.commit()
        row = self.connection.execute(
            "SELECT attempt_count FROM verification_codes WHERE email = ? AND scene = ?",
            (email, scene),
        ).fetchone()
        return 0 if row is None else int(row["attempt_count"])

    def delete_codes(self, email: str, scene: str | None = None) -> None:
        if scene is None:
            self.connection.execute("DELETE FROM verification_codes WHERE email = ?", (email,))
        else:
            self.connection.execute("DELETE FROM verification_codes WHERE email = ? AND scene = ?", (email, scene))
        self.connection.commit()


class MySQLVerificationCodeStore(VerificationCodeStore):
    def __init__(self, connection: Any, connection_factory: Callable[[], Any] | None = None) -> None:
        self.connection = connection
        self._connection_factory = connection_factory
        self._ensure_schema()

    def _ensure_connection(self) -> None:
        ping = getattr(self.connection, "ping", None)
        if ping is None:
            return
        try:
            ping(reconnect=True, attempts=1, delay=0)
        except TypeError:
            ping(reconnect=True)
        except Exception:
            if self._connection_factory is None:
                raise
            close = getattr(self.connection, "close", None)
            if close is not None:
                close()
            self.connection = self._connection_factory()

    def _cursor(self, dictionary: bool = False):
        self._ensure_connection()
        if dictionary:
            return self.connection.cursor(dictionary=True)
        return self.connection.cursor()

    def _ensure_schema(self) -> None:
        cursor = self._cursor()
        try:
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS verification_codes (
                  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
                  email VARCHAR(255) NOT NULL,
                  scene VARCHAR(64) NOT NULL,
                  code_hash CHAR(64) NOT NULL,
                  expires_at DATETIME(3) NOT NULL,
                  attempt_count INT NOT NULL DEFAULT 0,
                  consumed_at DATETIME(3) DEFAULT NULL,
                  last_sent_at DATETIME(3) DEFAULT NULL,
                  locked_at DATETIME(3) DEFAULT NULL,
                  created_at DATETIME(3) NOT NULL,
                  updated_at DATETIME(3) NOT NULL,
                  PRIMARY KEY (id),
                  UNIQUE KEY uniq_verification_codes_email_scene (email, scene),
                  KEY idx_verification_codes_expires_at (expires_at)
                )
                """
            )
            self.connection.commit()
        finally:
            cursor.close()

    def save_code(self, record: VerificationCodeRecord) -> None:
        now = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        cursor = self._cursor()
        try:
            cursor.execute(
                """
                INSERT INTO verification_codes (
                  email, scene, code_hash, expires_at, attempt_count,
                  consumed_at, last_sent_at, locked_at, created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON DUPLICATE KEY UPDATE
                  code_hash = VALUES(code_hash),
                  expires_at = VALUES(expires_at),
                  attempt_count = VALUES(attempt_count),
                  consumed_at = VALUES(consumed_at),
                  last_sent_at = VALUES(last_sent_at),
                  locked_at = VALUES(locked_at),
                  updated_at = VALUES(updated_at)
                """,
                (
                    record.email,
                    record.scene,
                    record.code_hash,
                    _mysql_datetime_value(record.expires_at),
                    record.attempt_count,
                    _mysql_datetime_value(record.consumed_at),
                    _mysql_datetime_value(record.last_sent_at),
                    _mysql_datetime_value(record.locked_at),
                    _mysql_datetime_value(now),
                    _mysql_datetime_value(now),
                ),
            )
            self.connection.commit()
        finally:
            cursor.close()

    def get_active_code(self, email: str, scene: str) -> VerificationCodeRecord | None:
        cursor = self._cursor(dictionary=True)
        try:
            cursor.execute(
                """
                SELECT email, scene, code_hash, expires_at, attempt_count,
                       consumed_at, last_sent_at, locked_at
                FROM verification_codes
                WHERE email = %s AND scene = %s
                """,
                (email, scene),
            )
            row = cursor.fetchone()
            return None if row is None else _verification_code_record_from_mapping(row)
        finally:
            cursor.close()

    def mark_consumed(self, email: str, scene: str, consumed_at: str) -> None:
        cursor = self._cursor()
        try:
            cursor.execute(
                """
                UPDATE verification_codes
                SET consumed_at = %s, updated_at = %s
                WHERE email = %s AND scene = %s
                """,
                (_mysql_datetime_value(consumed_at), _mysql_datetime_value(consumed_at), email, scene),
            )
            self.connection.commit()
        finally:
            cursor.close()

    def increment_attempts(self, email: str, scene: str, locked_at: str | None = None) -> int:
        updated_at = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        cursor = self._cursor(dictionary=True)
        try:
            cursor.execute(
                """
                UPDATE verification_codes
                SET attempt_count = attempt_count + 1,
                    locked_at = COALESCE(%s, locked_at),
                    updated_at = %s
                WHERE email = %s AND scene = %s
                """,
                (_mysql_datetime_value(locked_at), _mysql_datetime_value(updated_at), email, scene),
            )
            self.connection.commit()
            cursor.execute(
                "SELECT attempt_count FROM verification_codes WHERE email = %s AND scene = %s",
                (email, scene),
            )
            row = cursor.fetchone()
            return 0 if row is None else int(row["attempt_count"])
        finally:
            cursor.close()

    def delete_codes(self, email: str, scene: str | None = None) -> None:
        cursor = self._cursor()
        try:
            if scene is None:
                cursor.execute("DELETE FROM verification_codes WHERE email = %s", (email,))
            else:
                cursor.execute("DELETE FROM verification_codes WHERE email = %s AND scene = %s", (email, scene))
            self.connection.commit()
        finally:
            cursor.close()


def _verification_code_record_from_mapping(row: dict[str, Any]) -> VerificationCodeRecord:
    return VerificationCodeRecord(
        email=str(row["email"]),
        scene=str(row["scene"]),
        code_hash=str(row["code_hash"]),
        expires_at=_stringify_datetime(row["expires_at"]),
        attempt_count=int(row.get("attempt_count") or 0),
        consumed_at=_stringify_datetime(row.get("consumed_at")),
        last_sent_at=_stringify_datetime(row.get("last_sent_at")),
        locked_at=_stringify_datetime(row.get("locked_at")),
    )


def _stringify_datetime(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.isoformat(timespec="milliseconds")
    return str(value)


def _mysql_datetime_value(value: str | None) -> str | None:
    if value is None:
        return None
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed.isoformat(sep=" ", timespec="milliseconds")


def create_mysql_verification_code_store_from_env() -> MySQLVerificationCodeStore:
    try:
        import mysql.connector
    except ImportError as error:
        raise RuntimeError("mysql-connector-python is required when VERIFICATION_CODE_STORE=mysql") from error

    def connect():
        return mysql.connector.connect(
            host=os.getenv("MYSQL_HOST", "127.0.0.1"),
            port=int(os.getenv("MYSQL_PORT", "3306")),
            database=os.getenv("MYSQL_DATABASE", ""),
            user=os.getenv("MYSQL_USER", ""),
            password=os.getenv("MYSQL_PASSWORD", ""),
            charset=os.getenv("MYSQL_CHARSET", "utf8mb4"),
            autocommit=False,
        )

    return MySQLVerificationCodeStore(connect(), connection_factory=connect)


def create_verification_code_store_from_env(sqlite_connection: Any | None = None) -> VerificationCodeStore:
    backend = os.getenv("VERIFICATION_CODE_STORE", "sqlite").strip().lower() or "sqlite"
    if backend == "memory":
        return InMemoryVerificationCodeStore()
    if backend == "sqlite":
        if sqlite_connection is None:
            raise RuntimeError("sqlite connection is required when VERIFICATION_CODE_STORE=sqlite")
        return SQLiteVerificationCodeStore(sqlite_connection)
    if backend == "mysql":
        return create_mysql_verification_code_store_from_env()
    raise RuntimeError(f"unsupported VERIFICATION_CODE_STORE: {backend}")


def hash_verification_code(email: str, scene: str, code: str) -> str:
    payload = f"{email}:{scene}:{code}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def generate_verification_code() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


def future_utc_iso(minutes: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat(timespec="milliseconds")
