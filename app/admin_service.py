from __future__ import annotations

from datetime import datetime, timezone

from .auth_support import FakeMagicLinkEmailSender, MagicLinkEmailSender, build_magic_link, future_utc_iso_minutes
from .auth_service import AuthChallengeError, AuthenticationError
from .auth_support import generate_auth_token, future_utc_iso_days, hash_auth_token
from .email_validation import validate_email_address
from .logging_config import mask_email
from .models import AdminUser, CreateAdminUserCommand, CreateAuthChallengeCommand, CreateAuthSessionCommand, utc_now
from .repository import AccountRepository, AdminRepository, AuthRepository
from .security import hash_password, verify_password


class DuplicateAdminUserError(Exception):
    pass


class AdminService:
    session_cookie_name = "bonusraders_admin_session"
    session_type_admin = "admin"
    session_status_active = "active"
    challenge_scene = "admin_magic_link"

    def __init__(
        self,
        admin_repository: AdminRepository,
        auth_repository: AuthRepository,
        email_log_repository: AccountRepository | None = None,
        magic_link_sender: MagicLinkEmailSender | None = None,
    ) -> None:
        self.admin_repository = admin_repository
        self.auth_repository = auth_repository
        self.email_log_repository = email_log_repository or auth_repository
        self.magic_link_sender = magic_link_sender

    def create_admin(self, raw_email: str, password: str, role: str = "super_admin") -> AdminUser:
        email = validate_email_address(raw_email).normalized_email
        if self.admin_repository.get_admin_user_by_email(email) is not None:
            raise DuplicateAdminUserError("admin email already exists")
        return self.admin_repository.create_admin_user(
            CreateAdminUserCommand(
                email=email,
                password_hash=hash_password(password),
                status="active",
                role=role,
            )
        )

    def login_admin(
        self,
        raw_email: str,
        password: str,
        *,
        ip_address: str | None,
        user_agent: str | None,
    ) -> tuple[AdminUser, str]:
        email = validate_email_address(raw_email).normalized_email
        admin = self.admin_repository.get_admin_user_by_email(email)
        if admin is None or admin.status != "active" or not verify_password(password, admin.password_hash):
            raise AuthenticationError("ADMIN_LOGIN_INVALID", "invalid admin credentials")
        self.admin_repository.touch_admin_user_login(admin.id, utc_now())
        raw_session_token = generate_auth_token()
        self.auth_repository.create_auth_session(
            CreateAuthSessionCommand(
                session_token_hash=hash_auth_token(raw_session_token),
                user_uid=f"admin:{admin.id}",
                session_type=self.session_type_admin,
                status=self.session_status_active,
                expires_at=future_utc_iso_days(7),
                ip_address=ip_address,
                user_agent=user_agent,
            )
        )
        return self.admin_repository.get_admin_user_by_email(email) or admin, raw_session_token

    def request_admin_magic_link(self, raw_email: str, redirect_to: str | None = None) -> dict[str, bool | str]:
        email = validate_email_address(raw_email).normalized_email
        admin = self.admin_repository.get_admin_user_by_email(email)
        if admin is None or admin.status != "active" or self.magic_link_sender is None:
            return {"ok": True, "message": "if the account exists, link sent"}

        token = generate_auth_token()
        token_hash = hash_auth_token(token)
        email_log = self.email_log_repository.create_email_send_log(
            provider=self._email_provider_name(),
            scene=self.challenge_scene,
            recipient_email=email,
            recipient_email_masked=mask_email(email) or email,
            subject="Bonusraders 管理员登录链接",
            status="sending",
            resend_email_id=None,
            error_code=None,
            error_message=None,
            last_webhook_event=None,
            created_at=utc_now(),
        )
        magic_link = build_magic_link(f"/auth/admin/email-link/consume?token={token}")
        email_redirect_to = build_magic_link(redirect_to) if redirect_to else None
        try:
            send_result = self.magic_link_sender.send_magic_link(email, magic_link, email_redirect_to)
        except Exception as error:
            self.email_log_repository.update_email_send_log(
                email_log.id,
                status="failed",
                error_code=error.__class__.__name__,
                error_message=str(error),
                updated_at=utc_now(),
            )
            raise
        self.email_log_repository.update_email_send_log(
            email_log.id,
            status="sent",
            resend_email_id=send_result.external_message_id,
            updated_at=utc_now(),
        )
        self.auth_repository.create_auth_challenge(
            CreateAuthChallengeCommand(
                email=email,
                user_uid=f"admin:{admin.id}",
                intent="admin_auth",
                token_hash=token_hash,
                redirect_to=redirect_to,
                email_send_log_id=email_log.id,
                expires_at=future_utc_iso_minutes(15),
            )
        )
        response: dict[str, bool | str] = {"ok": True, "message": "if the account exists, link sent"}
        if isinstance(self.magic_link_sender, FakeMagicLinkEmailSender):
            response["debug_magic_link"] = magic_link
        return response

    def consume_admin_magic_link(
        self,
        token: str,
        *,
        ip_address: str | None,
        user_agent: str | None,
    ) -> tuple[AdminUser, str, str]:
        challenge = self.auth_repository.get_auth_challenge_by_token_hash(hash_auth_token(token))
        if challenge is None or challenge.intent != "admin_auth":
            raise AuthChallengeError("AUTH_CHALLENGE_INVALID", "magic link is invalid")
        if challenge.consumed_at is not None:
            raise AuthChallengeError("AUTH_CHALLENGE_CONSUMED", "magic link was already used")
        if datetime.fromisoformat(challenge.expires_at) < datetime.now(timezone.utc):
            raise AuthChallengeError("AUTH_CHALLENGE_EXPIRED", "magic link has expired")
        admin = self.admin_repository.get_admin_user_by_email(challenge.email)
        if admin is None or admin.status != "active":
            raise AuthenticationError("ADMIN_LOGIN_INVALID", "invalid admin credentials")
        self.admin_repository.touch_admin_user_login(admin.id, utc_now())
        raw_session_token = generate_auth_token()
        self.auth_repository.create_auth_session(
            CreateAuthSessionCommand(
                session_token_hash=hash_auth_token(raw_session_token),
                user_uid=f"admin:{admin.id}",
                session_type=self.session_type_admin,
                status=self.session_status_active,
                expires_at=future_utc_iso_days(7),
                ip_address=ip_address,
                user_agent=user_agent,
            )
        )
        self.auth_repository.consume_auth_challenge(challenge.id, utc_now())
        return admin, raw_session_token, challenge.redirect_to or "/admin"

    def resolve_admin_session(self, raw_session_token: str | None) -> AdminUser | None:
        if not raw_session_token:
            return None
        session = self.auth_repository.get_auth_session_by_token_hash(hash_auth_token(raw_session_token))
        if session is None:
            return None
        if session.session_type != self.session_type_admin or session.status != self.session_status_active or session.revoked_at is not None:
            return None
        if datetime.fromisoformat(session.expires_at) < datetime.now(timezone.utc):
            return None
        self.auth_repository.touch_auth_session(session.id, utc_now())
        if not session.user_uid.startswith("admin:"):
            return None
        admin_id = session.user_uid.removeprefix("admin:")
        return self.admin_repository.get_admin_user_by_id(int(admin_id))

    def logout_admin(self, raw_session_token: str | None) -> None:
        if not raw_session_token:
            return
        session = self.auth_repository.get_auth_session_by_token_hash(hash_auth_token(raw_session_token))
        if session is None:
            return
        if session.session_type != self.session_type_admin:
            return
        if session.status != self.session_status_active or session.revoked_at is not None:
            return
        self.auth_repository.revoke_auth_session(session.id, utc_now())

    def _email_provider_name(self) -> str:
        if self.magic_link_sender is None:
            return "admin_magic_link"
        provider = self.magic_link_sender.__class__.__name__.removesuffix("EmailSender")
        normalized = provider.strip("_").lower()
        return normalized or "admin_magic_link"
