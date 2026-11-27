from __future__ import annotations

from datetime import datetime, timezone
import re
import uuid

from .auth_support import future_utc_datetime, generate_auth_token, hash_auth_token
from .email_validation import validate_email_address
from .logging_config import mask_email
from .models import (
    Account,
    AccountStatus,
    AuthSession,
    CreateAccountCommand,
    CreateAuthSessionCommand,
    UpdateAccountCommand,
    utc_now,
)
from .repository import AccountRepository, AuthRepository
from .security import hash_password, verify_password


class AuthError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class AuthenticationError(AuthError):
    pass


class AuthorizationError(AuthError):
    pass


class DuplicateUsernameError(AuthError):
    pass


USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{2,31}$")
PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_LENGTH = 128


def normalize_username(raw_username: str) -> str:
    username = (raw_username or "").strip()
    if not username:
        raise AuthenticationError("USERNAME_REQUIRED", "请输入用户名")
    if not USERNAME_PATTERN.fullmatch(username):
        raise AuthenticationError(
            "USERNAME_INVALID", "用户名需为 3-32 位字母、数字、下划线、点或连字符，且以字母或数字开头"
        )
    return username


def validate_password_strength(password: str) -> str:
    if password is None or not password:
        raise AuthenticationError("PASSWORD_REQUIRED", "请输入密码")
    if len(password) < PASSWORD_MIN_LENGTH:
        raise AuthenticationError("PASSWORD_TOO_SHORT", f"密码至少 {PASSWORD_MIN_LENGTH} 位")
    if len(password) > PASSWORD_MAX_LENGTH:
        raise AuthenticationError("PASSWORD_TOO_LONG", f"密码最多 {PASSWORD_MAX_LENGTH} 位")
    if password.strip() != password:
        raise AuthenticationError("PASSWORD_INVALID", "密码首尾不能有空格")
    return password


class AuthService:
    """Username + password authentication.

    Email is optional and only used for notifications. Magic links and email
    verification codes are no longer part of registration or login.
    """

    session_type_user = "user"
    session_status_active = "active"
    session_cookie_name = "bonusraders_session"

    def __init__(
        self,
        account_repository: AccountRepository,
        auth_repository: AuthRepository,
    ) -> None:
        self.account_repository = account_repository
        self.auth_repository = auth_repository

    # ------------------------------------------------------------------
    # registration / login
    # ------------------------------------------------------------------

    def register(self, raw_username: str, password: str, raw_email: str | None = None) -> Account:
        username = normalize_username(raw_username)
        validate_password_strength(password)
        existing = self.account_repository.get_account_by_username(username)
        if existing is not None and existing.status != int(AccountStatus.DELETED):
            raise DuplicateUsernameError("USERNAME_TAKEN", "该用户名已被注册")

        email = None
        email_verified = 0
        if raw_email is not None and str(raw_email).strip():
            email = validate_email_address(raw_email).normalized_email
            duplicate_email = self.account_repository.get_account_by_email(email)
            if duplicate_email is not None and duplicate_email.status != int(AccountStatus.DELETED):
                raise DuplicateUsernameError("EMAIL_TAKEN", "该邮箱已被其他账户绑定")

        account = self.account_repository.create_account(
            CreateAccountCommand(
                user_uid=self._generate_user_uid(),
                username=username,
                password_hash=hash_password(password),
                email=email,
                email_verified=email_verified,
                status=int(AccountStatus.ACTIVE),
                push_email_enabled=0,
                push_min_value_amount=None,
                pending_email=None,
                pending_email_verified=0,
            )
        )
        self.account_repository.log_account_status_transition(
            account.user_uid,
            None,
            account.status,
            "registered",
            account.user_uid,
            utc_now(),
        )
        return account

    def login(self, raw_username: str, password: str) -> Account:
        username = (raw_username or "").strip()
        if not username or not password:
            raise AuthenticationError("LOGIN_INVALID", "用户名或密码不正确")
        account = self.account_repository.get_account_by_username(username)
        if account is None or not verify_password(password, account.password_hash):
            raise AuthenticationError("LOGIN_INVALID", "用户名或密码不正确")
        if account.status == int(AccountStatus.DELETED):
            raise AuthenticationError("ACCOUNT_UNAVAILABLE", "账户已注销")
        if account.status == int(AccountStatus.SUSPENDED):
            raise AuthenticationError("ACCOUNT_UNAVAILABLE", "账户已被停用")
        if account.status == int(AccountStatus.PENDING_VERIFICATION):
            account = self._activate_account(account, "login_activated")
        return account

    def change_password(self, user_uid: str, current_password: str, new_password: str) -> Account:
        account = self.account_repository.get_account_by_user_uid(user_uid)
        if account is None:
            raise AuthenticationError("ACCOUNT_UNAVAILABLE", "账户不存在")
        if not verify_password(current_password, account.password_hash):
            raise AuthenticationError("PASSWORD_INCORRECT", "当前密码不正确")
        validate_password_strength(new_password)
        return self.account_repository.update_account(
            user_uid, UpdateAccountCommand(password_hash=hash_password(new_password))
        )

    # ------------------------------------------------------------------
    # sessions
    # ------------------------------------------------------------------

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
                expires_at=future_utc_datetime(days=30),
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
        if session.expires_at < datetime.now(timezone.utc):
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

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------

    def _activate_account(self, account: Account, reason_code: str) -> Account:
        updated = self.account_repository.update_account(
            account.user_uid,
            UpdateAccountCommand(
                status=int(AccountStatus.ACTIVE),
                clear_closed_at=True,
                clear_pending_email=True,
                pending_email_verified=0,
            ),
        )
        self.account_repository.log_account_status_transition(
            account.user_uid,
            account.status,
            updated.status,
            reason_code,
            account.user_uid,
            utc_now(),
        )
        return updated

    @staticmethod
    def _generate_user_uid() -> str:
        return f"user_{uuid.uuid4().hex[:12]}"

    @staticmethod
    def mask_email_for_log(email: str | None) -> str | None:
        return mask_email(email)
