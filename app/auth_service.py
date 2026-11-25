from __future__ import annotations

from datetime import datetime, timezone
import uuid

from .auth_support import (
    FakeMagicLinkEmailSender,
    MagicLinkEmailSender,
    build_magic_link,
    default_magic_link_path,
    future_utc_iso_days,
    future_utc_iso_minutes,
    generate_auth_token,
    hash_auth_token,
)
from .email_validation import validate_email_address
from .logging_config import mask_email
from .models import (
    Account,
    AccountStatus,
    AuthSession,
    CreateAccountCommand,
    CreateAuthChallengeCommand,
    CreateAuthSessionCommand,
    UpdateAccountCommand,
    utc_now,
)
from .repository import AccountRepository, AuthRepository


class AuthError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class AuthenticationError(AuthError):
    pass


class AuthorizationError(AuthError):
    pass


class AuthChallengeError(AuthError):
    pass


class AuthService:
    challenge_scene = "auth_magic_link"
    session_type_user = "user"
    session_status_active = "active"
    session_cookie_name = "bonusraders_session"

    def __init__(
        self,
        account_repository: AccountRepository,
        auth_repository: AuthRepository,
        magic_link_sender: MagicLinkEmailSender,
    ) -> None:
        self.account_repository = account_repository
        self.auth_repository = auth_repository
        self.magic_link_sender = magic_link_sender

    def request_magic_link(self, raw_email: str, redirect_to: str | None = None) -> dict[str, bool | str]:
        validated = validate_email_address(raw_email)
        email = validated.normalized_email
        account = self.account_repository.get_account_by_email(email)
        token = generate_auth_token()
        token_hash = hash_auth_token(token)
        email_log = self.account_repository.create_email_send_log(
            provider=self._email_provider_name(),
            scene=self.challenge_scene,
            recipient_email=email,
            recipient_email_masked=mask_email(email) or email,
            subject="Bonusraders 登录链接",
            status="sending",
            resend_email_id=None,
            error_code=None,
            error_message=None,
            last_webhook_event=None,
            created_at=utc_now(),
        )
        magic_link = default_magic_link_path(token)
        email_redirect_to = build_magic_link(redirect_to) if redirect_to else None
        try:
            send_result = self.magic_link_sender.send_magic_link(email, magic_link, email_redirect_to)
        except Exception as error:
            self.account_repository.update_email_send_log(
                email_log.id,
                status="failed",
                error_code=error.__class__.__name__,
                error_message=str(error),
                updated_at=utc_now(),
            )
            raise
        self.account_repository.update_email_send_log(
            email_log.id,
            status="sent",
            resend_email_id=send_result.external_message_id,
            updated_at=utc_now(),
        )
        self.auth_repository.create_auth_challenge(
            CreateAuthChallengeCommand(
                email=email,
                user_uid=account.user_uid if account is not None else None,
                intent="auth",
                token_hash=token_hash,
                redirect_to=redirect_to,
                email_send_log_id=email_log.id,
                expires_at=future_utc_iso_minutes(15),
            )
        )
        response: dict[str, bool | str] = {"ok": True, "message": "magic link sent"}
        if isinstance(self.magic_link_sender, FakeMagicLinkEmailSender):
            response["debug_magic_link"] = magic_link
        return response

    def consume_magic_link(
        self,
        token: str,
        *,
        ip_address: str | None,
        user_agent: str | None,
    ) -> tuple[Account, str, str]:
        challenge = self.auth_repository.get_auth_challenge_by_token_hash(hash_auth_token(token))
        if challenge is None:
            raise AuthChallengeError("AUTH_CHALLENGE_INVALID", "magic link is invalid")
        if challenge.consumed_at is not None:
            raise AuthChallengeError("AUTH_CHALLENGE_CONSUMED", "magic link was already used")
        if datetime.fromisoformat(challenge.expires_at) < datetime.now(timezone.utc):
            raise AuthChallengeError("AUTH_CHALLENGE_EXPIRED", "magic link has expired")

        account = self._activate_account_for_email(challenge.email)
        raw_session_token = self.create_user_session(
            account,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        self.auth_repository.consume_auth_challenge(challenge.id, utc_now())
        redirect_to = challenge.redirect_to or "/account"
        return account, raw_session_token, redirect_to

    def create_user_session(
        self,
        account: Account,
        *,
        ip_address: str | None,
        user_agent: str | None,
    ) -> str:
        raw_session_token = generate_auth_token()
        self.auth_repository.create_auth_session(
            CreateAuthSessionCommand(
                session_token_hash=hash_auth_token(raw_session_token),
                user_uid=account.user_uid,
                session_type=self.session_type_user,
                status=self.session_status_active,
                expires_at=future_utc_iso_days(30),
                ip_address=ip_address,
                user_agent=user_agent,
            )
        )
        return raw_session_token

    def resolve_user_session(self, raw_session_token: str | None) -> tuple[AuthSession, Account] | None:
        if not raw_session_token:
            return None
        session = self.auth_repository.get_auth_session_by_token_hash(hash_auth_token(raw_session_token))
        if session is None:
            return None
        if session.status != self.session_status_active or session.revoked_at is not None:
            return None
        if datetime.fromisoformat(session.expires_at) < datetime.now(timezone.utc):
            return None
        self.auth_repository.touch_auth_session(session.id, utc_now())
        account = self.account_repository.get_account_by_user_uid(session.user_uid)
        if account is None:
            return None
        return session, account

    def logout_user(self, raw_session_token: str | None) -> None:
        if not raw_session_token:
            return
        session = self.auth_repository.get_auth_session_by_token_hash(hash_auth_token(raw_session_token))
        if session is None:
            return
        if session.session_type != self.session_type_user:
            return
        if session.status != self.session_status_active or session.revoked_at is not None:
            return
        self.auth_repository.revoke_auth_session(session.id, utc_now())

    def _activate_account_for_email(self, email: str) -> Account:
        account = self.account_repository.get_account_by_email(email)
        if account is None:
            created = self.account_repository.create_account(
                CreateAccountCommand(
                    user_uid=self._generate_user_uid(),
                    email=email,
                    email_verified=1,
                    status=int(AccountStatus.ACTIVE),
                    push_email_enabled=1,
                    push_min_value_amount=None,
                    pending_email=None,
                    pending_email_verified=0,
                )
            )
            self.account_repository.log_account_status_transition(
                created.user_uid,
                None,
                created.status,
                "magic_link_registered",
                created.user_uid,
                utc_now(),
            )
            return created
        if account.status == int(AccountStatus.SUSPENDED):
            raise AuthenticationError("AUTH_ACCOUNT_UNAVAILABLE", "account is suspended")
        if account.status == int(AccountStatus.DELETED):
            raise AuthenticationError("AUTH_ACCOUNT_UNAVAILABLE", "account is deleted")
        if account.status in (int(AccountStatus.PENDING_VERIFICATION), int(AccountStatus.CLOSED)):
            updated = self.account_repository.update_account(
                account.user_uid,
                UpdateAccountCommand(
                    email_verified=1,
                    status=int(AccountStatus.ACTIVE),
                    push_email_enabled=1,
                    clear_closed_at=True,
                    clear_pending_email=True,
                    pending_email_verified=0,
                ),
            )
            self.account_repository.log_account_status_transition(
                account.user_uid,
                account.status,
                updated.status,
                "magic_link_activated",
                account.user_uid,
                utc_now(),
            )
            return updated
        return account

    @staticmethod
    def _generate_user_uid() -> str:
        return f"user_{uuid.uuid4().hex[:12]}"

    def _email_provider_name(self) -> str:
        sender = self.magic_link_sender
        provider = sender.__class__.__name__.removesuffix("EmailSender")
        normalized = provider.strip("_").lower()
        return normalized or "magic_link"
