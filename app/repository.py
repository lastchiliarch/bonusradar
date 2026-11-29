from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from typing import Any

from .models import (
    Account,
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
    UpdateAccountCommand,
    UpdateActivityCommand,
    UpdateUserCardCommand,
    UserCard,
    UserCardListQuery,
    UserCardListResult,
)


class ActivityRepository(ABC):
    @abstractmethod
    def create_activity(self, command: CreateActivityCommand) -> Activity:
        raise NotImplementedError

    @abstractmethod
    def get_activity(self, activity_id: int) -> Activity | None:
        raise NotImplementedError

    @abstractmethod
    def update_activity(self, activity_id: int, command: UpdateActivityCommand) -> Activity:
        raise NotImplementedError

    @abstractmethod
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
        raise NotImplementedError

    @abstractmethod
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
        raise NotImplementedError

    @abstractmethod
    def list_activities(self, query: ActivityListQuery) -> ActivityListResult:
        raise NotImplementedError

    @abstractmethod
    def list_online_activities(self) -> list[Activity]:
        raise NotImplementedError

    # -- 新 activity 表（索引 + 公共页的数据源，与旧的 wool_activities 并存） --

    @abstractmethod
    def count_activity_rows(self) -> int:
        raise NotImplementedError

    @abstractmethod
    def list_activity_rows(
        self,
        *,
        keyword: str | None = None,
        bank: str | None = None,
        network: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        """返回 (行, 总数)。行是 ``app/activity_row.py`` 契约里的形状。"""
        raise NotImplementedError

    @abstractmethod
    def get_activity_row(self, activity_id: int, *, only_online: bool = True) -> dict[str, Any] | None:
        """默认只返回 status=1（在线）的行；下线与不存在对公共调用方一致。

        ``only_online=False`` 给双写桥用：下线/删除时也要能找到已有行。
        """
        raise NotImplementedError

    @abstractmethod
    def upsert_activity_row(self, row: dict[str, Any]) -> None:
        raise NotImplementedError

    @abstractmethod
    def insert_activity_rejected(
        self,
        *,
        payload: dict[str, Any],
        errors: list[str],
        source_id: str | None = None,
        created_at: datetime | None = None,
    ) -> None:
        raise NotImplementedError

    # -- 新表推送 / 领奖提醒（独立 dispatch 表，避免与旧表 id 撞号） --

    @abstractmethod
    def load_activity_rows(self) -> list[dict[str, Any]]:
        """全量行（含下线），供 CLI 重新灌索引。"""
        raise NotImplementedError

    @abstractmethod
    def list_push_users(self) -> list[dict[str, Any]]:
        """开启推送且账户可用的用户，带省市与推送金额门槛。"""
        raise NotImplementedError

    @abstractmethod
    def list_index_push_dispatches(self, user_id: str) -> set[int]:
        raise NotImplementedError

    @abstractmethod
    def record_index_push_dispatch(
        self, activity_id: int, user_id: str, email_log_id: int | None, sent_at: datetime
    ) -> None:
        raise NotImplementedError

    @abstractmethod
    def list_index_claim_dispatches(self, user_id: str) -> set[int]:
        raise NotImplementedError

    @abstractmethod
    def record_index_claim_dispatch(
        self, activity_id: int, user_id: str, email_log_id: int | None, sent_at: datetime
    ) -> None:
        raise NotImplementedError

    @abstractmethod
    def set_activity_cards(self, activity_id: int, card_codes: list[str]) -> None:
        raise NotImplementedError

    @abstractmethod
    def list_activity_cards(self, activity_id: int) -> list[str]:
        raise NotImplementedError

    @abstractmethod
    def list_activities_for_card_codes(self, card_codes: list[str]) -> list[Activity]:
        raise NotImplementedError

    @abstractmethod
    def list_push_targets(self, activity_id: int | None, user_id: str | None) -> list[dict[str, Any]]:
        raise NotImplementedError

    @abstractmethod
    def record_push_dispatch(
        self, activity_id: int, user_id: str, email_log_id: int | None, sent_at: datetime
    ) -> None:
        raise NotImplementedError

    @abstractmethod
    def list_claim_targets(
        self, current_time: datetime, activity_id: int | None, user_id: str | None
    ) -> list[dict[str, Any]]:
        raise NotImplementedError

    @abstractmethod
    def record_claim_dispatch(
        self, activity_id: int, user_id: str, email_log_id: int | None, sent_at: datetime
    ) -> None:
        raise NotImplementedError

    @abstractmethod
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
        raise NotImplementedError

    @abstractmethod
    def get_file_asset(self, asset_id: int) -> FileAsset | None:
        raise NotImplementedError


class CatalogRepository(ABC):
    @abstractmethod
    def upsert_issuer(self, command: CreateIssuerCommand) -> Issuer:
        raise NotImplementedError

    @abstractmethod
    def get_issuer(self, code: str) -> Issuer | None:
        raise NotImplementedError

    @abstractmethod
    def list_issuers(self, include_inactive: bool = False) -> list[Issuer]:
        raise NotImplementedError

    @abstractmethod
    def upsert_card_product(self, command: CreateCardProductCommand) -> CardProduct:
        raise NotImplementedError

    @abstractmethod
    def get_card_product(self, code: str) -> CardProduct | None:
        raise NotImplementedError

    @abstractmethod
    def list_card_products(self, query: CardProductListQuery) -> CardProductListResult:
        raise NotImplementedError

    @abstractmethod
    def list_card_products_by_codes(self, codes: list[str]) -> list[CardProduct]:
        raise NotImplementedError

    @abstractmethod
    def create_card_request(self, command: CreateCardRequestCommand) -> CardRequest:
        raise NotImplementedError

    @abstractmethod
    def list_card_requests(self, status: str | None = None, limit: int = 50) -> list[CardRequest]:
        raise NotImplementedError

    @abstractmethod
    def review_card_request(
        self, request_id: int, status: str, reviewed_by: str | None, reviewed_at: datetime
    ) -> CardRequest:
        raise NotImplementedError


class UserCardRepository(ABC):
    @abstractmethod
    def create_user_card(self, command: CreateUserCardCommand) -> UserCard:
        raise NotImplementedError

    @abstractmethod
    def get_user_card(self, card_id: int, user_id: str) -> UserCard | None:
        raise NotImplementedError

    @abstractmethod
    def get_user_card_by_product(self, user_id: str, product_code: str) -> UserCard | None:
        raise NotImplementedError

    @abstractmethod
    def update_user_card(self, card_id: int, user_id: str, command: UpdateUserCardCommand) -> UserCard | None:
        raise NotImplementedError

    @abstractmethod
    def delete_user_card(self, card_id: int, user_id: str, deleted_at: datetime) -> UserCard | None:
        raise NotImplementedError

    @abstractmethod
    def list_user_cards(self, query: UserCardListQuery) -> UserCardListResult:
        raise NotImplementedError

    @abstractmethod
    def list_all_user_cards(self, user_id: str) -> list[UserCard]:
        raise NotImplementedError


class AccountRepository(ABC):
    @abstractmethod
    def create_account(self, command: CreateAccountCommand) -> Account:
        raise NotImplementedError

    @abstractmethod
    def get_account_by_email(self, email: str) -> Account | None:
        raise NotImplementedError

    @abstractmethod
    def get_account_by_user_uid(self, user_uid: str) -> Account | None:
        raise NotImplementedError

    @abstractmethod
    def get_account_by_username(self, username: str) -> Account | None:
        raise NotImplementedError

    @abstractmethod
    def list_accounts(self, keyword: str, limit: int = 20) -> list[Account]:
        raise NotImplementedError

    @abstractmethod
    def update_account(self, user_uid: str, command: UpdateAccountCommand) -> Account:
        raise NotImplementedError

    @abstractmethod
    def log_account_status_transition(
        self,
        user_uid: str,
        from_status: int | None,
        to_status: int,
        reason_code: str,
        operator_user_id: str | None,
        created_at: datetime,
    ) -> None:
        raise NotImplementedError

    @abstractmethod
    def save_resend_webhook_event(
        self,
        svix_id: str,
        svix_timestamp: str,
        event_type: str,
        resend_email_id: str | None,
        payload: str,
        received_at: datetime,
    ) -> bool:
        raise NotImplementedError

    @abstractmethod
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
        raise NotImplementedError

    @abstractmethod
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
        raise NotImplementedError

    @abstractmethod
    def get_email_send_log(self, email_log_id: int) -> EmailSendLog | None:
        raise NotImplementedError

    @abstractmethod
    def get_email_send_log_by_resend_email_id(self, resend_email_id: str) -> EmailSendLog | None:
        raise NotImplementedError


class AuthRepository(ABC):
    @abstractmethod
    def create_auth_session(self, command: CreateAuthSessionCommand) -> AuthSession:
        raise NotImplementedError

    @abstractmethod
    def get_auth_session_by_token_hash(self, session_token_hash: str) -> AuthSession | None:
        raise NotImplementedError

    @abstractmethod
    def touch_auth_session(self, session_id: int, last_seen_at: datetime) -> AuthSession:
        raise NotImplementedError

    @abstractmethod
    def revoke_auth_session(self, session_id: int, revoked_at: datetime) -> AuthSession:
        raise NotImplementedError
