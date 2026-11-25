from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from .models import (
    Account,
    AdminUser,
    AuthChallenge,
    AuthSession,
    CreateAdminUserCommand,
    CreateAuthChallengeCommand,
    EmailSendLog,
    Activity,
    ActivityListQuery,
    ActivityListResult,
    CreateAccountCommand,
    CreateActivityCommand,
    CreateAuthSessionCommand,
    CreateUserCardCommand,
    UpdateAccountCommand,
    UpdateUserCardCommand,
    UpdateActivityCommand,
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
        published_at: str | None,
        offline_at: str | None,
        deleted_at: str | None,
        updated_at: str,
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
        created_at: str,
    ) -> None:
        raise NotImplementedError

    @abstractmethod
    def fetch_activity_row(self, activity_id: int) -> dict[str, Any] | None:
        raise NotImplementedError

    @abstractmethod
    def list_activities(self, query: ActivityListQuery) -> ActivityListResult:
        raise NotImplementedError

    @abstractmethod
    def list_online_activities(self) -> list[Activity]:
        raise NotImplementedError


class UserCardRepository(ABC):
    @abstractmethod
    def create_user_card(self, command: CreateUserCardCommand) -> UserCard:
        raise NotImplementedError

    @abstractmethod
    def get_user_card(self, card_id: int, user_id: str) -> UserCard | None:
        raise NotImplementedError

    @abstractmethod
    def update_user_card(self, card_id: int, user_id: str, command: UpdateUserCardCommand) -> UserCard | None:
        raise NotImplementedError

    @abstractmethod
    def delete_user_card(self, card_id: int, user_id: str, deleted_at: str) -> UserCard | None:
        raise NotImplementedError

    @abstractmethod
    def list_user_cards(self, query: UserCardListQuery) -> UserCardListResult:
        raise NotImplementedError

    @abstractmethod
    def find_duplicate_user_card(
        self,
        user_id: str,
        issuer_bank_code: str,
        card_product_code: str | None,
    ) -> UserCard | None:
        raise NotImplementedError

    @abstractmethod
    def fetch_user_card_row(self, card_id: int, user_id: str) -> dict[str, Any] | None:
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
    def list_accounts(self, keyword: str, limit: int = 20) -> list[Account]:
        raise NotImplementedError

    @abstractmethod
    def update_account(self, user_uid: str, command: UpdateAccountCommand) -> Account:
        raise NotImplementedError

    @abstractmethod
    def delete_account(self, user_uid: str, deleted_at: str, anonymized_email: str) -> Account:
        raise NotImplementedError

    @abstractmethod
    def log_account_status_transition(
        self,
        user_uid: str,
        from_status: int | None,
        to_status: int,
        reason_code: str,
        operator_user_id: str | None,
        created_at: str,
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
        received_at: str,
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
        created_at: str,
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
        updated_at: str,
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
    def create_auth_challenge(self, command: CreateAuthChallengeCommand) -> AuthChallenge:
        raise NotImplementedError

    @abstractmethod
    def get_auth_challenge_by_token_hash(self, token_hash: str) -> AuthChallenge | None:
        raise NotImplementedError

    @abstractmethod
    def consume_auth_challenge(self, challenge_id: int, consumed_at: str) -> AuthChallenge:
        raise NotImplementedError

    @abstractmethod
    def create_auth_session(self, command: CreateAuthSessionCommand) -> AuthSession:
        raise NotImplementedError

    @abstractmethod
    def get_auth_session_by_token_hash(self, session_token_hash: str) -> AuthSession | None:
        raise NotImplementedError

    @abstractmethod
    def touch_auth_session(self, session_id: int, last_seen_at: str) -> AuthSession:
        raise NotImplementedError

    @abstractmethod
    def revoke_auth_session(self, session_id: int, revoked_at: str) -> AuthSession:
        raise NotImplementedError


class AdminRepository(ABC):
    @abstractmethod
    def create_admin_user(self, command: CreateAdminUserCommand) -> AdminUser:
        raise NotImplementedError

    @abstractmethod
    def get_admin_user_by_email(self, email: str) -> AdminUser | None:
        raise NotImplementedError

    @abstractmethod
    def get_admin_user_by_id(self, admin_user_id: int) -> AdminUser | None:
        raise NotImplementedError

    @abstractmethod
    def touch_admin_user_login(self, admin_user_id: int, last_login_at: str) -> AdminUser:
        raise NotImplementedError
