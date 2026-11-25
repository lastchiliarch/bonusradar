from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
import re
from urllib.parse import urlencode
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, ValidationError as PydanticValidationError, field_validator, model_validator

from .admin_service import AdminService, DuplicateAdminUserError
from .account_support import EmailDeliveryError
from .activity_parser import ActivityDraftParseResult, ActivityDraftParser
from .auth_service import (
    AuthChallengeError,
    AuthService,
    AuthenticationError,
    AuthorizationError,
)
from .email_validation import EmailValidationError
from .file_storage import FileStorage, StoredFile, build_file_storage_from_env
from .logging_config import configure_logging, get_logger
from .request_context import set_request_id
from .models import AccountStatus, LifecycleStatus
from .service import (
    AccountNotFoundError,
    AccountService,
    ActivityNotFoundError,
    ActivityService,
    DuplicateAccountError,
    DuplicateUserCardError,
    InvalidStateTransitionError,
    RateLimitError,
    ResendWebhookService,
    UserCardNotFoundError,
    UserCardService,
    ValidationError,
    VerificationCodeError,
    WebhookVerificationError,
)
from .user_card_catalog import (
    is_supported_user_card_level_for_network,
    is_supported_user_card_network,
    is_supported_user_card_type,
    normalize_user_card_network_code,
)

USER_CARD_CODE_MAX_LENGTH = 64


def _validate_user_card_text_code(
    value: str | None,
    field_name: str,
    *,
    required: bool,
    blank_as_none: bool = False,
) -> str | None:
    if value is None:
        if required:
            raise ValueError(f"{field_name} is required")
        return None
    normalized = value.strip()
    if not normalized:
        if required:
            raise ValueError(f"{field_name} is required")
        if blank_as_none:
            return None
        raise ValueError(f"{field_name} must not be blank")
    if len(normalized) > USER_CARD_CODE_MAX_LENGTH:
        raise ValueError(f"{field_name} must be at most {USER_CARD_CODE_MAX_LENGTH} characters")
    return normalized


class HealthResponse(BaseModel):
    status: str


class OkMessageResponse(BaseModel):
    ok: bool
    message: str
    debug_magic_link: str | None = None


class AdminAuthResponse(BaseModel):
    id: int
    email: str
    status: str
    role: str
    last_login_at: str | None = None
    created_at: str
    updated_at: str


class UploadImageResponse(BaseModel):
    image_url: str
    image_preview_url: str | None = None
    image_download_url: str | None = None
    image_asset_id: int
    content_type: str
    size_bytes: int
    md5_hex: str


class ActivityDraftParseResponse(BaseModel):
    parsed_fields: dict[str, Any]
    warnings: list[str]
    confidence: float
    parser_status: str
    extracted_text: str | None = None


class ActivityMetadataResponse(BaseModel):
    activity_types: list[dict[str, str]]
    event_types: list[dict[str, str]]
    urgency_levels: list[dict[str, str]]
    card_levels: list[dict[str, str]]
    card_types: list[dict[str, str]]


class ActivityResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: int
    title: str
    summary: str | None = None
    content: str | None = None
    source_url: str | None = None
    source_type: str | None = None
    source_note: str | None = None
    deep_link: str | None = None
    landing_page_url: str | None = None
    image_url: str | None = None
    image_preview_url: str | None = None
    image_download_url: str | None = None
    image_asset_id: int | None = None
    activity_type: str
    activity_type_label: str
    event_type_code: str
    issuer_bank_code: str
    issuer_bank_name: str | None = None
    card_network_code: str
    card_network_name: str | None = None
    card_product_code: str | None = None
    card_product_name: str | None = None
    card_level_requirement: str | None = None
    card_type_restriction: str | None = None
    country_code: str | None = None
    region_code: str | None = None
    reward_detail: str | None = None
    estimated_value_amount: float | None = None
    claim_reminder_enabled: int
    claim_delay_days: int | None = None
    claim_release_time: str | None = None
    claim_notify_at: str | None = None
    claim_starts_at: str | None = None
    claim_note: str | None = None
    participation_condition: str | None = None
    participation_steps: str | None = None
    risk_tip: str | None = None
    value_score: int | None = None
    urgency_level_code: str
    tags: str | None = None
    start_at: str
    end_at: str
    lifecycle_status: int
    verification_status: int
    review_note: str | None = None
    created_by: str
    reviewed_by: str | None = None
    published_at: str | None = None
    offline_at: str | None = None
    deleted_at: str | None = None
    created_at: str
    updated_at: str
    lifecycle_status_label: str
    verification_status_label: str
    event_type_label: str
    urgency_level_label: str
    card_level_requirement_label: str | None = None
    card_type_restriction_label: str | None = None
    has_full_access: bool = False


class ActivityListResponse(BaseModel):
    items: list[ActivityResponse]
    total: int
    page: int
    page_size: int


class ActivityMatchResponse(BaseModel):
    activity: ActivityResponse
    matched_cards: list["UserCardResponse"]
    match_reasons: list[str]
    match_score: int


class ActivityMatchListResponse(BaseModel):
    items: list[ActivityMatchResponse]
    total: int
    user_card_total: int


class ActivityNotificationResponse(BaseModel):
    ok: bool
    message: str
    sent: bool
    matched_total: int
    recipient_email: str | None = None


class PushDispatchResponse(BaseModel):
    dispatched: int
    skipped: int
    failed: int


class ActivityCreateRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    title: str
    summary: str | None = None
    content: str | None = None
    source_url: str | None = None
    source_type: str | None = None
    source_note: str | None = None
    deep_link: str | None = None
    landing_page_url: str | None = None
    image_url: str | None = None
    image_asset_id: int | None = None
    activity_type: str | None = "bank"
    event_type_code: str
    issuer_bank_code: str
    issuer_bank_name: str | None = None
    card_network_code: str
    card_network_name: str | None = None
    card_product_code: str | None = None
    card_product_name: str | None = None
    card_level_requirement: str | None = None
    card_type_restriction: str | None = None
    country_code: str | None = None
    region_code: str | None = None
    reward_detail: str | None = None
    estimated_value_amount: float | None = None
    claim_reminder_enabled: bool | None = False
    claim_delay_days: int | None = None
    claim_release_time: str | None = None
    claim_note: str | None = None
    participation_condition: str | None = None
    participation_steps: str | None = None
    risk_tip: str | None = None
    value_score: int | None = None
    urgency_level_code: str | None = None
    tags: str | None = None
    start_at: str
    end_at: str
    created_by: str
    submission_source: str | None = None

    @field_validator("title", "event_type_code", "issuer_bank_code", "card_network_code", "start_at", "end_at", "created_by")
    @classmethod
    def validate_required_text(cls, value: str, info) -> str:
        if not value:
            raise ValueError(f"{info.field_name} is required")
        return value

    @field_validator("activity_type")
    @classmethod
    def validate_activity_type(cls, value: str | None) -> str | None:
        if value is None:
            return value
        if not re.fullmatch(r"[a-z_]{2,32}", value):
            raise ValueError("activity_type format is invalid")
        return value


class ActivityUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    title: str | None = None
    summary: str | None = None
    content: str | None = None
    source_url: str | None = None
    source_type: str | None = None
    source_note: str | None = None
    deep_link: str | None = None
    landing_page_url: str | None = None
    image_url: str | None = None
    image_asset_id: int | None = None
    activity_type: str | None = None
    event_type_code: str | None = None
    issuer_bank_code: str | None = None
    issuer_bank_name: str | None = None
    card_network_code: str | None = None
    card_network_name: str | None = None
    card_product_code: str | None = None
    card_product_name: str | None = None
    card_level_requirement: str | None = None
    card_type_restriction: str | None = None
    country_code: str | None = None
    region_code: str | None = None
    reward_detail: str | None = None
    estimated_value_amount: float | None = None
    claim_reminder_enabled: bool | None = None
    claim_delay_days: int | None = None
    claim_release_time: str | None = None
    claim_note: str | None = None
    participation_condition: str | None = None
    participation_steps: str | None = None
    risk_tip: str | None = None
    value_score: int | None = None
    urgency_level_code: str | None = None
    tags: str | None = None
    start_at: str | None = None
    end_at: str | None = None


class ActivityListQueryRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    keyword: str | None = None
    activity_type: str | None = None
    issuer_bank_code: str | None = None
    card_network_code: str | None = None
    event_type_code: str | None = None
    lifecycle_status: int | None = None
    verification_status: int | None = None
    created_by: str | None = None
    page: int = Field(default=1, gt=0)
    page_size: int = Field(default=20, gt=0, le=100)


class ActivityReviewRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    reviewed_by: str
    review_note: str | None = None
    is_valid: bool

    @field_validator("reviewed_by")
    @classmethod
    def validate_reviewed_by(cls, value: str) -> str:
        if not value:
            raise ValueError("reviewed_by is required")
        return value


class ActivityOperatorRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    operator_user_id: str

    @field_validator("operator_user_id")
    @classmethod
    def validate_operator_user_id(cls, value: str) -> str:
        if not value:
            raise ValueError("operator_user_id is required")
        return value


class ActivityOfflineRequest(ActivityOperatorRequest):
    reason: str | None = None


class ActivityDeleteRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    operator_user_id: str | None = "system"
    reason: str | None = None


class UserCardCreateRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    user_id: str | None = None
    activity_type: str | None = "bank"
    issuer_bank_code: str
    country_code: str | None = None
    region_code: str | None = None
    card_network_code: str | None = None
    card_product_code: str
    card_level_code: str | None = None
    card_type_code: str | None = None
    alias: str | None = None

    @field_validator("user_id")
    @classmethod
    def validate_user_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not __import__("re").fullmatch(r"[A-Za-z0-9_-]{3,64}", value):
            raise ValueError("user_id format is invalid")
        return value

    @field_validator("activity_type")
    @classmethod
    def validate_activity_type(cls, value: str | None) -> str | None:
        if value is None:
            return value
        if not __import__("re").fullmatch(r"[a-z_]{2,32}", value):
            raise ValueError("activity_type format is invalid")
        return value

    @field_validator("issuer_bank_code", "card_product_code")
    @classmethod
    def validate_code(cls, value: str, info) -> str:
        return _validate_user_card_text_code(value, info.field_name, required=True)

    @field_validator("card_network_code")
    @classmethod
    def validate_network_code(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = normalize_user_card_network_code(value)
        if not __import__("re").fullmatch(r"[a-z0-9_]{2,64}", normalized):
            raise ValueError("card_network_code format is invalid")
        if not is_supported_user_card_network(normalized):
            raise ValueError("card_network_code is not supported")
        return normalized

    @field_validator("card_type_code")
    @classmethod
    def validate_card_type(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not is_supported_user_card_type(value):
            raise ValueError("card_type_code is not supported")
        return value

    @field_validator("country_code")
    @classmethod
    def validate_country(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not __import__("re").fullmatch(r"[A-Z]{2}", value):
            raise ValueError("country_code format is invalid")
        return value

    @field_validator("region_code")
    @classmethod
    def validate_region(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not __import__("re").fullmatch(r"[A-Z0-9]{2,8}", value):
            raise ValueError("region_code format is invalid")
        return value

    @field_validator("alias")
    @classmethod
    def validate_alias(cls, value: str | None) -> str | None:
        if value is not None and len(value) > 40:
            raise ValueError("alias must be at most 40 characters")
        return value

    @model_validator(mode="after")
    def validate_network_level_linkage(self) -> "UserCardCreateRequest":
        if self.card_level_code is None:
            return self
        if not self.card_network_code:
            raise ValueError("card_network_code is required when card_level_code is set")
        if not is_supported_user_card_level_for_network(self.card_network_code, self.card_level_code):
            raise ValueError("card_level_code is not supported for this card_network_code")
        return self


class UserCardUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    user_id: str | None = None
    activity_type: str | None = None
    issuer_bank_code: str | None = None
    country_code: str | None = None
    region_code: str | None = None
    card_network_code: str | None = None
    card_product_code: str | None = None
    card_level_code: str | None = None
    card_type_code: str | None = None
    alias: str | None = None

    @field_validator("user_id")
    @classmethod
    def validate_user_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not __import__("re").fullmatch(r"[A-Za-z0-9_-]{3,64}", value):
            raise ValueError("user_id format is invalid")
        return value

    @field_validator("issuer_bank_code", "card_product_code")
    @classmethod
    def validate_optional_code(cls, value: str | None, info) -> str | None:
        return _validate_user_card_text_code(value, info.field_name, required=False)

    @field_validator("card_network_code")
    @classmethod
    def validate_network_code(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = normalize_user_card_network_code(value)
        if not __import__("re").fullmatch(r"[a-z0-9_]{2,64}", normalized):
            raise ValueError("card_network_code format is invalid")
        if not is_supported_user_card_network(normalized):
            raise ValueError("card_network_code is not supported")
        return normalized

    @field_validator("card_type_code")
    @classmethod
    def validate_card_type(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not is_supported_user_card_type(value):
            raise ValueError("card_type_code is not supported")
        return value

    @field_validator("country_code")
    @classmethod
    def validate_country(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not __import__("re").fullmatch(r"[A-Z]{2}", value):
            raise ValueError("country_code format is invalid")
        return value

    @field_validator("region_code")
    @classmethod
    def validate_region(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not __import__("re").fullmatch(r"[A-Z0-9]{2,8}", value):
            raise ValueError("region_code format is invalid")
        return value

    @field_validator("alias")
    @classmethod
    def validate_alias(cls, value: str | None) -> str | None:
        if value is not None and len(value) > 40:
            raise ValueError("alias must be at most 40 characters")
        return value


class UserCardListQuery(BaseModel):
    model_config = ConfigDict(extra="ignore")

    user_id: str | None = None
    issuer_bank_code: str | None = None
    country_code: str | None = None
    region_code: str | None = None
    card_type_code: str | None = None
    page: int = Field(default=1, gt=0)
    page_size: int = Field(default=20, gt=0, le=100)

    @field_validator("user_id")
    @classmethod
    def validate_user_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not __import__("re").fullmatch(r"[A-Za-z0-9_-]{3,64}", value):
            raise ValueError("user_id format is invalid")
        return value

    @field_validator("issuer_bank_code")
    @classmethod
    def validate_issuer_bank_code(cls, value: str | None) -> str | None:
        return _validate_user_card_text_code(value, "issuer_bank_code", required=False, blank_as_none=True)

    @field_validator("country_code")
    @classmethod
    def validate_country(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not __import__("re").fullmatch(r"[A-Z]{2}", value):
            raise ValueError("country_code format is invalid")
        return value

    @field_validator("region_code")
    @classmethod
    def validate_region(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not __import__("re").fullmatch(r"[A-Z0-9]{2,8}", value):
            raise ValueError("region_code format is invalid")
        return value

    @field_validator("card_type_code")
    @classmethod
    def validate_card_type(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not is_supported_user_card_type(value):
            raise ValueError("card_type_code is not supported")
        return value


class UserCardIdentityQuery(BaseModel):
    model_config = ConfigDict(extra="ignore")

    user_id: str | None = None

    @field_validator("user_id")
    @classmethod
    def validate_user_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not __import__("re").fullmatch(r"[A-Za-z0-9_-]{3,64}", value):
            raise ValueError("user_id format is invalid")
        return value


class UserCardResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: int
    user_id: str
    activity_type: str
    card_code: str
    issuer_bank_code: str
    issuer_bank_label: str | None = None
    country_code: str | None = None
    region_code: str | None = None
    card_network_code: str | None = None
    card_network_label: str | None = None
    card_product_code: str | None = None
    card_product_label: str | None = None
    card_level_code: str | None = None
    card_level_label: str | None = None
    card_type_code: str | None = None
    card_type_label: str | None = None
    alias: str | None = None
    is_deleted: int
    created_at: str
    updated_at: str
    deleted_at: str | None = None


class UserCardListResponse(BaseModel):
    items: list[UserCardResponse]
    total: int
    page: int
    page_size: int


ActivityMatchResponse.model_rebuild()


class AccountResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: int
    user_uid: str
    email: str
    email_verified: int
    status: int
    status_label: str
    push_email_enabled: int
    push_min_value_amount: float | None = None
    activity_submission_permission: str
    pending_email: str | None = None
    pending_email_verified: int
    closed_at: str | None = None
    deleted_at: str | None = None
    created_at: str
    updated_at: str


class AccountListResponse(BaseModel):
    items: list[AccountResponse]
    total: int


class AdminAccountPermissionUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    activity_submission_permission: str

    @field_validator("activity_submission_permission")
    @classmethod
    def validate_permission(cls, value: str) -> str:
        normalized = value.strip()
        if normalized not in {"submit_only", "direct_publish"}:
            raise ValueError("activity_submission_permission is invalid")
        return normalized


class CardIssuerUpsertRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    code: str
    display_name: str
    country_code: str | None = None
    region_code: str | None = None


class CardProductUpsertRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    code: str
    issuer_code: str
    display_name: str
    network_code: str | None = None
    country_code: str | None = None
    region_code: str | None = None
    card_level_code: str | None = None
    card_type_code: str | None = None


class CardAliasCreateRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    target_type: str
    target_code: str
    alias_text: str


class CardCatalogCandidateResolveRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    target_code: str


class CardCatalogCandidateIgnoreRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    reason: str | None = None


class EmailRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    email: str


class VerifyEmailCodeRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    email: str
    code: str


class MagicLinkRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    email: str
    redirect_to: str | None = None


class AdminLoginRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    email: str
    password: str


class AccountIdentityRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    user_id: str | None = None

    @field_validator("user_id")
    @classmethod
    def validate_user_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not __import__("re").fullmatch(r"[A-Za-z0-9_-]{3,64}", value):
            raise ValueError("user_id format is invalid")
        return value


class ChangeEmailRequest(AccountIdentityRequest):
    new_email: str


class ConfirmChangeEmailRequest(ChangeEmailRequest):
    code: str


class PushPreferenceRequest(AccountIdentityRequest):
    push_email_enabled: bool
    push_min_value_amount: float | None = None


class DeleteAccountRequest(AccountIdentityRequest):
    code: str


ADMIN_PAGE_MAP = {
    "/admin/activities/new": "activity-create.html",
    "/admin/activities/manage": "activity-manage.html",
    "/admin/accounts/manage": "account-permission-manage.html",
    "/admin/card-catalog/manage": "card-catalog-manage.html",
    "/admin/user-cards/new": "user-card-form.html",
    "/admin/user-cards/manage": "user-card-manage.html",
    "/admin/user-cards/detail": "user-card-detail.html",
}

PUBLIC_PAGE_MAP = {
    "/": "home.html",
    "/register": "register.html",
    "/account": "account.html",
    "/cards/new": "user-card-self-service.html",
    "/activities": "activity-list.html",
    "/activities/submit": "activity-submit.html",
    "/admin/login": "admin-login.html",
}


def _coerce_pydantic_error(error: PydanticValidationError) -> ValidationError:
    issue = error.errors()[0]
    message = issue.get("msg", "invalid request")
    if message.startswith("Value error, "):
        message = message.removeprefix("Value error, ")
    elif message.startswith("Input should be greater than "):
        field_name = issue.get("loc", ["field"])[-1]
        threshold = message.removeprefix("Input should be greater than ")
        message = f"{field_name} must be greater than {threshold}"
    elif message.startswith("Input should be less than or equal to "):
        field_name = issue.get("loc", ["field"])[-1]
        threshold = message.removeprefix("Input should be less than or equal to ")
        message = f"{field_name} must be less than or equal to {threshold}"
    elif message.startswith("Input should be a valid integer"):
        field_name = issue.get("loc", ["field"])[-1]
        message = f"{field_name} must be an integer"
    elif message == "Field required":
        field_name = issue.get("loc", ["field"])[-1]
        message = f"{field_name} is required"
    return ValidationError(message)


def create_app(
    service: ActivityService,
    user_card_service: UserCardService | None = None,
    account_service: AccountService | None = None,
    resend_webhook_service: ResendWebhookService | None = None,
    auth_service: AuthService | None = None,
    admin_service: AdminService | None = None,
    activity_draft_parser: ActivityDraftParser | None = None,
) -> FastAPI:
    configure_logging()
    if user_card_service is None:
        user_card_service = UserCardService(service.repository, activity_repository=service.repository)
    elif getattr(user_card_service, "activity_repository", None) is None:
        user_card_service.activity_repository = service.repository

    static_dir = Path(__file__).with_name("static")
    file_storage_root = Path(__file__).resolve().parents[1] / "storage"
    file_storage = build_file_storage_from_env(file_storage_root)
    file_signing_secret = os.getenv("FILE_URL_SIGNING_SECRET", "dev-insecure-file-signing-secret").encode("utf-8")
    file_url_ttl_seconds = max(60, int(os.getenv("FILE_URL_TTL_SECONDS", "900")))

    app = FastAPI()
    logger = get_logger("bonusraders.http")
    app.state.service = service
    app.state.user_card_service = user_card_service
    app.state.account_service = account_service
    app.state.resend_webhook_service = resend_webhook_service
    app.state.auth_service = auth_service
    app.state.admin_service = admin_service
    app.state.activity_draft_parser = activity_draft_parser or ActivityDraftParser()
    app.state.file_storage = file_storage
    app.mount("/static", StaticFiles(directory=static_dir), name="static")
    auth_allow_explicit_user_id = os.getenv("AUTH_ALLOW_EXPLICIT_USER_ID", "true").strip().lower() != "false"

    @app.middleware("http")
    async def request_logging_middleware(request: Request, call_next):
        request_id = request.headers.get("X-Request-Id") or f"req_{uuid.uuid4().hex[:12]}"
        request.state.request_id = request_id
        set_request_id(request_id)
        started_at = datetime.now(timezone.utc)
        logger.info(
            "request started",
            extra={
                "event": "http.request.started",
                "request_id": request_id,
                "path": request.url.path,
                "method": request.method,
            },
        )
        try:
            response = await call_next(request)
        except Exception as error:
            duration_ms = int((datetime.now(timezone.utc) - started_at).total_seconds() * 1000)
            logger.exception(
                "request failed",
                extra={
                    "event": "http.request.failed",
                    "request_id": request_id,
                    "path": request.url.path,
                    "method": request.method,
                    "duration_ms": duration_ms,
                    "exception": error.__class__.__name__,
                },
            )
            set_request_id(None)
            raise
        duration_ms = int((datetime.now(timezone.utc) - started_at).total_seconds() * 1000)
        response.headers["X-Request-Id"] = request_id
        logger.info(
            "request completed",
            extra={
                "event": "http.request.completed",
                "request_id": request_id,
                "path": request.url.path,
                "method": request.method,
                "status_code": response.status_code,
                "duration_ms": duration_ms,
            },
        )
        set_request_id(None)
        return response

    @app.middleware("http")
    async def auth_session_middleware(request: Request, call_next):
        request.state.current_user_id = None
        request.state.current_session = None
        request.state.current_account = None
        request.state.current_admin = None
        if auth_service is not None:
            resolved = auth_service.resolve_user_session(request.cookies.get(AuthService.session_cookie_name))
            if resolved is not None:
                session, account = resolved
                request.state.current_session = session
                request.state.current_user_id = account.user_uid
                request.state.current_account = account
        if admin_service is not None:
            request.state.current_admin = admin_service.resolve_admin_session(
                request.cookies.get(AdminService.session_cookie_name)
            )
        return await call_next(request)

    @app.exception_handler(ActivityNotFoundError)
    async def handle_activity_not_found(_request: Request, error: ActivityNotFoundError) -> JSONResponse:
        return JSONResponse(status_code=404, content={"error": str(error)})

    @app.exception_handler(UserCardNotFoundError)
    async def handle_user_card_not_found(_request: Request, error: UserCardNotFoundError) -> JSONResponse:
        return JSONResponse(status_code=404, content={"error": str(error)})

    @app.exception_handler(AccountNotFoundError)
    async def handle_account_not_found(_request: Request, error: AccountNotFoundError) -> JSONResponse:
        return JSONResponse(status_code=404, content={"error": str(error)})

    @app.exception_handler(ValidationError)
    async def handle_validation_error(request: Request, error: ValidationError) -> JSONResponse:
        logger.warning(
            "request validation error",
            extra={
                "event": "http.request.validation_error",
                "request_id": getattr(request.state, "request_id", None),
                "path": request.url.path,
                "method": request.method,
                "status_code": 400,
                "error_code": str(error),
            },
        )
        return JSONResponse(status_code=400, content={"error": str(error)})

    @app.exception_handler(DuplicateUserCardError)
    async def handle_duplicate_user_card(request: Request, error: DuplicateUserCardError) -> JSONResponse:
        logger.warning(
            "duplicate user card",
            extra={
                "event": "http.request.duplicate_user_card",
                "request_id": getattr(request.state, "request_id", None),
                "path": request.url.path,
                "method": request.method,
                "status_code": 409,
                "error_code": str(error),
            },
        )
        return JSONResponse(status_code=409, content={"error": str(error)})

    @app.exception_handler(DuplicateAccountError)
    async def handle_duplicate_account(_request: Request, error: DuplicateAccountError) -> JSONResponse:
        return JSONResponse(status_code=409, content={"error": str(error), "error_code": "EMAIL_ALREADY_REGISTERED"})

    @app.exception_handler(InvalidStateTransitionError)
    async def handle_invalid_state(_request: Request, error: InvalidStateTransitionError) -> JSONResponse:
        return JSONResponse(status_code=409, content={"error": str(error)})

    @app.exception_handler(RateLimitError)
    async def handle_rate_limit(_request: Request, error: RateLimitError) -> JSONResponse:
        return JSONResponse(status_code=429, content={"error": str(error), "error_code": "EMAIL_SEND_RATE_LIMITED"})

    @app.exception_handler(VerificationCodeError)
    async def handle_verification_code(_request: Request, error: VerificationCodeError) -> JSONResponse:
        return JSONResponse(status_code=400, content={"error": str(error), "error_code": error.code})

    @app.exception_handler(EmailValidationError)
    async def handle_email_validation(_request: Request, error: EmailValidationError) -> JSONResponse:
        content: dict[str, Any] = {"error": str(error), "error_code": error.code}
        if error.suggestion is not None:
            content["suggestion"] = error.suggestion
        return JSONResponse(status_code=400, content=content)

    @app.exception_handler(WebhookVerificationError)
    async def handle_webhook_verification(_request: Request, error: WebhookVerificationError) -> JSONResponse:
        return JSONResponse(status_code=400, content={"error": str(error), "error_code": "WEBHOOK_INVALID"})

    @app.exception_handler(EmailDeliveryError)
    async def handle_email_delivery_error(_request: Request, error: EmailDeliveryError) -> JSONResponse:
        return JSONResponse(status_code=502, content={"error": str(error), "error_code": "EMAIL_SEND_FAILED"})

    @app.exception_handler(AuthChallengeError)
    async def handle_auth_challenge(_request: Request, error: AuthChallengeError) -> JSONResponse:
        return JSONResponse(status_code=400, content={"error": str(error), "error_code": error.code})

    @app.exception_handler(AuthenticationError)
    async def handle_authentication_error(_request: Request, error: AuthenticationError) -> JSONResponse:
        return JSONResponse(status_code=401, content={"error": str(error), "error_code": error.code})

    @app.exception_handler(AuthorizationError)
    async def handle_authorization_error(_request: Request, error: AuthorizationError) -> JSONResponse:
        return JSONResponse(status_code=403, content={"error": str(error), "error_code": error.code})

    @app.exception_handler(DuplicateAdminUserError)
    async def handle_duplicate_admin(_request: Request, error: DuplicateAdminUserError) -> JSONResponse:
        return JSONResponse(status_code=409, content={"error": str(error), "error_code": "ADMIN_ALREADY_EXISTS"})

    @app.exception_handler(KeyError)
    async def handle_key_error(_request: Request, error: KeyError) -> JSONResponse:
        return JSONResponse(status_code=400, content={"error": str(error)})

    @app.exception_handler(ValueError)
    async def handle_value_error(_request: Request, error: ValueError) -> JSONResponse:
        return JSONResponse(status_code=400, content={"error": str(error)})

    @app.get("/health", response_model=HealthResponse)
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/meta/activity-options", response_model=ActivityMetadataResponse)
    async def activity_metadata() -> dict[str, Any]:
        return service.metadata()

    @app.get("/api/meta/user-card-options")
    async def user_card_metadata() -> dict[str, Any]:
        return user_card_service.metadata()

    def require_account_service() -> AccountService:
        if account_service is None:
            raise ValidationError("account service is not configured")
        return account_service

    def require_resend_webhook_service() -> ResendWebhookService:
        if resend_webhook_service is None:
            raise ValidationError("resend webhook service is not configured")
        return resend_webhook_service

    def require_auth_service() -> AuthService:
        if auth_service is None:
            raise ValidationError("auth service is not configured")
        return auth_service

    def require_admin_service() -> AdminService:
        if admin_service is None:
            raise ValidationError("admin service is not configured")
        return admin_service

    def resolve_request_user_id(
        request: Request,
        explicit_user_id: str | None,
        *,
        required: bool,
        missing_message: str = "user_id is required",
    ) -> str | None:
        session_user_id = getattr(request.state, "current_user_id", None)
        if session_user_id and explicit_user_id and session_user_id != explicit_user_id:
            raise AuthorizationError("AUTH_USER_MISMATCH", "session user does not match explicit user_id")
        if session_user_id:
            return session_user_id
        if explicit_user_id:
            if not auth_allow_explicit_user_id:
                raise AuthenticationError("AUTH_REQUIRED", "authentication required")
            return explicit_user_id
        if required:
            raise ValidationError(missing_message) if auth_allow_explicit_user_id else AuthenticationError("AUTH_REQUIRED", "authentication required")
        return None

    def require_admin(request: Request):
        admin = getattr(request.state, "current_admin", None)
        if admin is None:
            raise AuthenticationError("ADMIN_AUTH_REQUIRED", "admin authentication required")
        return admin

    def require_file_asset_repository():
        if not hasattr(service.repository, "create_file_asset") or not hasattr(service.repository, "get_file_asset"):
            raise ValidationError("file asset repository is not configured")
        return service.repository

    def build_file_signature(*, asset_id: int, expires_at: int, disposition: str) -> str:
        payload = f"{asset_id}:{expires_at}:{disposition}".encode("utf-8")
        return hmac.new(file_signing_secret, payload, hashlib.sha256).hexdigest()

    def build_signed_file_url(request: Request, *, asset_id: int, disposition: str) -> str:
        expires_at = int(datetime.now(timezone.utc).timestamp()) + file_url_ttl_seconds
        query = urlencode(
            {
                "expires": str(expires_at),
                "disposition": disposition,
                "signature": build_file_signature(asset_id=asset_id, expires_at=expires_at, disposition=disposition),
            }
        )
        return f"{request.url_for('serve_file_asset', asset_id=asset_id)}?{query}"

    def attach_file_asset_urls(request: Request, payload: dict[str, Any], image_asset_id: int | None) -> dict[str, Any]:
        payload["image_asset_id"] = image_asset_id
        if image_asset_id is None:
            payload.setdefault("image_preview_url", payload.get("image_url"))
            payload.setdefault("image_download_url", payload.get("image_url"))
            return payload
        preview_url = build_signed_file_url(request, asset_id=image_asset_id, disposition="inline")
        download_url = build_signed_file_url(request, asset_id=image_asset_id, disposition="attachment")
        payload["image_url"] = preview_url
        payload["image_preview_url"] = preview_url
        payload["image_download_url"] = download_url
        return payload

    def serialize_activity_payload(request: Request, activity, *, audience: str) -> dict[str, Any]:
        if audience == "public":
            payload = activity.to_public_dict()
        elif audience == "member":
            payload = activity.to_member_dict()
        else:
            payload = activity.to_dict()
        return attach_file_asset_urls(request, payload, getattr(activity, "image_asset_id", None))

    async def persist_uploaded_image(
        request: Request,
        *,
        file: UploadFile,
        created_by: str | None,
    ) -> dict[str, Any]:
        if not file.content_type or not file.content_type.startswith("image/"):
            raise ValueError("only image uploads are supported")
        content = await file.read()
        stored_file = file_storage.save(
            content=content,
            content_type=file.content_type,
            original_filename=file.filename or "image.bin",
            category="activity-images",
        )
        asset = require_file_asset_repository().create_file_asset(
            storage_backend=stored_file.backend,
            bucket_name=stored_file.bucket_name,
            object_key=stored_file.object_key,
            file_category="activity_image",
            original_filename=file.filename or "image.bin",
            content_type=file.content_type,
            size_bytes=len(content),
            md5_hex=hashlib.md5(content).hexdigest(),
            created_by=created_by,
        )
        preview_url = build_signed_file_url(request, asset_id=asset.id, disposition="inline")
        download_url = build_signed_file_url(request, asset_id=asset.id, disposition="attachment")
        return {
            "image_url": preview_url,
            "image_preview_url": preview_url,
            "image_download_url": download_url,
            "image_asset_id": asset.id,
            "content_type": asset.content_type,
            "size_bytes": asset.size_bytes,
            "md5_hex": asset.md5_hex,
        }

    def require_activity_parse_access(request: Request) -> str:
        if getattr(request.state, "current_admin", None) is not None:
            return "admin"
        if getattr(request.state, "current_user_id", None) is not None:
            return "user"
        raise AuthenticationError("AUTH_REQUIRED", "authentication required")

    @app.post("/api/auth/register/request-code", response_model=AccountResponse)
    async def request_register_code(request: Request) -> dict[str, Any]:
        try:
            body = EmailRequest.model_validate(await request.json())
        except PydanticValidationError as error:
            raise _coerce_pydantic_error(error) from error
        return require_account_service().request_register_code(body.email).to_dict()

    @app.post("/api/auth/register/verify", response_model=AccountResponse)
    async def verify_register_code(request: Request) -> JSONResponse:
        try:
            body = VerifyEmailCodeRequest.model_validate(await request.json())
        except PydanticValidationError as error:
            raise _coerce_pydantic_error(error) from error
        account = require_account_service().verify_register_code(body.email, body.code)
        response = JSONResponse(status_code=200, content=account.to_dict())
        if auth_service is not None:
            raw_session_token = auth_service.create_user_session(
                account,
                ip_address=request.client.host if request.client is not None else None,
                user_agent=request.headers.get("user-agent"),
            )
            response.set_cookie(
                key=AuthService.session_cookie_name,
                value=raw_session_token,
                httponly=True,
                samesite="lax",
                secure=False,
                path="/",
                max_age=30 * 24 * 60 * 60,
            )
        return response

    @app.post("/api/auth/email-link/request", response_model=OkMessageResponse, response_model_exclude_none=True)
    async def request_magic_link(request: Request) -> dict[str, bool | str]:
        try:
            body = MagicLinkRequest.model_validate(await request.json())
        except PydanticValidationError as error:
            raise _coerce_pydantic_error(error) from error
        return require_auth_service().request_magic_link(body.email, body.redirect_to)

    @app.get("/auth/email-link/consume")
    async def consume_magic_link(token: str, request: Request) -> RedirectResponse:
        account, raw_session_token, redirect_to = require_auth_service().consume_magic_link(
            token,
            ip_address=request.client.host if request.client is not None else None,
            user_agent=request.headers.get("user-agent"),
        )
        _ = account
        response = RedirectResponse(url=redirect_to, status_code=302)
        response.set_cookie(
            key=AuthService.session_cookie_name,
            value=raw_session_token,
            httponly=True,
            samesite="lax",
            secure=False,
            path="/",
            max_age=30 * 24 * 60 * 60,
        )
        return response

    @app.post("/api/admin/auth/login", response_model=AdminAuthResponse)
    async def admin_login(request: Request, response: Response) -> dict[str, Any]:
        try:
            body = AdminLoginRequest.model_validate(await request.json())
        except PydanticValidationError as error:
            raise _coerce_pydantic_error(error) from error
        admin, raw_session_token = require_admin_service().login_admin(
            body.email,
            body.password,
            ip_address=request.client.host if request.client is not None else None,
            user_agent=request.headers.get("user-agent"),
        )
        response.set_cookie(
            key=AdminService.session_cookie_name,
            value=raw_session_token,
            httponly=True,
            samesite="lax",
            secure=False,
            path="/",
            max_age=7 * 24 * 60 * 60,
        )
        return admin.to_dict()

    @app.post("/api/admin/auth/email-link/request", response_model=OkMessageResponse, response_model_exclude_none=True)
    async def request_admin_magic_link(request: Request) -> dict[str, bool | str]:
        try:
            body = MagicLinkRequest.model_validate(await request.json())
        except PydanticValidationError as error:
            raise _coerce_pydantic_error(error) from error
        return require_admin_service().request_admin_magic_link(body.email, body.redirect_to)

    @app.get("/auth/admin/email-link/consume")
    async def consume_admin_magic_link(token: str, request: Request) -> RedirectResponse:
        admin, raw_session_token, redirect_to = require_admin_service().consume_admin_magic_link(
            token,
            ip_address=request.client.host if request.client is not None else None,
            user_agent=request.headers.get("user-agent"),
        )
        _ = admin
        response = RedirectResponse(url=redirect_to, status_code=302)
        response.set_cookie(
            key=AdminService.session_cookie_name,
            value=raw_session_token,
            httponly=True,
            samesite="lax",
            secure=False,
            path="/",
            max_age=7 * 24 * 60 * 60,
        )
        return response

    @app.get("/api/admin/auth/me", response_model=AdminAuthResponse)
    async def admin_me(request: Request) -> dict[str, Any]:
        return require_admin(request).to_dict()

    @app.post("/api/admin/auth/logout", response_model=OkMessageResponse)
    async def admin_logout(request: Request) -> JSONResponse:
        require_admin_service().logout_admin(request.cookies.get(AdminService.session_cookie_name))
        response = JSONResponse(status_code=200, content={"ok": True, "message": "logged out"})
        response.delete_cookie(AdminService.session_cookie_name, path="/")
        return response

    @app.get("/api/auth/me", response_model=AccountResponse)
    async def auth_me(request: Request) -> dict[str, Any]:
        user_id = getattr(request.state, "current_user_id", None)
        if user_id is None:
            raise AuthenticationError("AUTH_REQUIRED", "authentication required")
        account = require_account_service().get_profile(user_id)
        return account.to_dict()

    @app.post("/api/auth/logout", response_model=OkMessageResponse)
    async def auth_logout(request: Request) -> JSONResponse:
        require_auth_service().logout_user(request.cookies.get(AuthService.session_cookie_name))
        response = JSONResponse(status_code=200, content={"ok": True, "message": "logged out"})
        response.delete_cookie(AuthService.session_cookie_name, path="/")
        return response

    @app.get("/api/account/profile", response_model=AccountResponse)
    async def get_account_profile(request: Request) -> dict[str, Any]:
        try:
            query = AccountIdentityRequest.model_validate(dict(request.query_params))
        except PydanticValidationError as error:
            raise _coerce_pydantic_error(error) from error
        user_id = resolve_request_user_id(request, query.user_id, required=True)
        return require_account_service().get_profile(user_id).to_dict()

    @app.get("/api/account/activity-matches", response_model=ActivityMatchListResponse)
    async def get_account_activity_matches(request: Request) -> dict[str, Any]:
        try:
            query = AccountIdentityRequest.model_validate(dict(request.query_params))
        except PydanticValidationError as error:
            raise _coerce_pydantic_error(error) from error
        user_id = resolve_request_user_id(request, query.user_id, required=True)
        return user_card_service.list_matching_activities({"user_id": user_id}).to_dict()

    @app.post("/api/account/activity-matches/notify", response_model=ActivityNotificationResponse)
    async def notify_account_activity_matches(request: Request) -> dict[str, Any]:
        try:
            body = AccountIdentityRequest.model_validate(await request.json())
        except PydanticValidationError as error:
            raise _coerce_pydantic_error(error) from error
        user_id = resolve_request_user_id(request, body.user_id, required=True)
        return user_card_service.send_activity_match_notification({"user_id": user_id}).to_dict()

    @app.post("/api/account/email/request-change", response_model=AccountResponse)
    async def request_change_email(request: Request) -> dict[str, Any]:
        try:
            body = ChangeEmailRequest.model_validate(await request.json())
        except PydanticValidationError as error:
            raise _coerce_pydantic_error(error) from error
        user_id = resolve_request_user_id(request, body.user_id, required=True)
        return require_account_service().request_email_change(user_id, body.new_email).to_dict()

    @app.post("/api/account/email/confirm-change", response_model=AccountResponse)
    async def confirm_change_email(request: Request) -> dict[str, Any]:
        try:
            body = ConfirmChangeEmailRequest.model_validate(await request.json())
        except PydanticValidationError as error:
            raise _coerce_pydantic_error(error) from error
        user_id = resolve_request_user_id(request, body.user_id, required=True)
        return require_account_service().confirm_email_change(user_id, body.new_email, body.code).to_dict()

    @app.patch("/api/account/push-preferences", response_model=AccountResponse)
    async def update_push_preferences(request: Request) -> dict[str, Any]:
        try:
            body = PushPreferenceRequest.model_validate(await request.json())
        except PydanticValidationError as error:
            raise _coerce_pydantic_error(error) from error
        user_id = resolve_request_user_id(request, body.user_id, required=True)
        return require_account_service().update_push_preferences(
            user_id,
            body.push_email_enabled,
            body.push_min_value_amount,
        ).to_dict()

    @app.post("/api/account/close", response_model=AccountResponse)
    async def close_account(request: Request) -> dict[str, Any]:
        try:
            body = AccountIdentityRequest.model_validate(await request.json())
        except PydanticValidationError as error:
            raise _coerce_pydantic_error(error) from error
        user_id = resolve_request_user_id(request, body.user_id, required=True)
        return require_account_service().close_account(user_id).to_dict()

    @app.post("/api/account/reactivate/request-code", response_model=AccountResponse)
    async def request_reactivate(request: Request) -> dict[str, Any]:
        try:
            body = AccountIdentityRequest.model_validate(await request.json())
        except PydanticValidationError as error:
            raise _coerce_pydantic_error(error) from error
        user_id = resolve_request_user_id(request, body.user_id, required=True)
        return require_account_service().request_reactivate_code(user_id).to_dict()

    @app.post("/api/account/reactivate/verify", response_model=AccountResponse)
    async def verify_reactivate(request: Request) -> dict[str, Any]:
        try:
            body = DeleteAccountRequest.model_validate(await request.json())
        except PydanticValidationError as error:
            raise _coerce_pydantic_error(error) from error
        user_id = resolve_request_user_id(request, body.user_id, required=True)
        return require_account_service().verify_reactivate_code(user_id, body.code).to_dict()

    @app.post("/api/account/delete/request-code", response_model=AccountResponse)
    async def request_delete_account(request: Request) -> dict[str, Any]:
        try:
            body = AccountIdentityRequest.model_validate(await request.json())
        except PydanticValidationError as error:
            raise _coerce_pydantic_error(error) from error
        user_id = resolve_request_user_id(request, body.user_id, required=True)
        return require_account_service().request_delete_code(user_id).to_dict()

    @app.delete("/api/account", response_model=AccountResponse)
    async def delete_account(request: Request) -> dict[str, Any]:
        payload = await request.json() if await request.body() else {}
        try:
            body = DeleteAccountRequest.model_validate(payload)
        except PydanticValidationError as error:
            raise _coerce_pydantic_error(error) from error
        user_id = resolve_request_user_id(request, body.user_id, required=True)
        return require_account_service().delete_account(user_id, body.code).to_dict()

    @app.post("/api/webhooks/resend")
    async def resend_webhook(request: Request) -> dict[str, bool]:
        raw_payload = await request.body()
        headers = {key.lower(): value for key, value in request.headers.items()}
        return require_resend_webhook_service().process_event(raw_payload.decode("utf-8"), headers)

    @app.get("/api/activities/{activity_id}", response_model=ActivityResponse)
    async def get_public_activity(activity_id: int, request: Request) -> dict[str, Any]:
        activity = service.get_activity(activity_id)
        account = getattr(request.state, "current_account", None)
        if account is not None and account.status == int(AccountStatus.ACTIVE):
            return serialize_activity_payload(request, activity, audience="member")
        return serialize_activity_payload(request, activity, audience="public")

    @app.get("/api/activities", response_model=ActivityListResponse)
    async def list_public_activities(request: Request) -> dict[str, Any]:
        query_params = dict(request.query_params)
        query_params["lifecycle_status"] = "130"
        query_params.setdefault("page", "1")
        query_params.setdefault("page_size", "20")
        try:
            query = ActivityListQueryRequest.model_validate(query_params)
        except PydanticValidationError as error:
            raise _coerce_pydantic_error(error) from error
        result = service.list_activities(query.model_dump(exclude_none=True))
        return {
            "items": [serialize_activity_payload(request, item, audience="public") for item in result.items],
            "total": result.total,
            "page": result.page,
            "page_size": result.page_size,
        }

    @app.get("/api/user/cards", response_model=UserCardListResponse)
    async def list_user_cards(request: Request) -> dict[str, Any]:
        try:
            query = UserCardListQuery.model_validate(dict(request.query_params))
        except PydanticValidationError as error:
            raise _coerce_pydantic_error(error) from error
        user_id = resolve_request_user_id(request, query.user_id, required=True)
        return user_card_service.list_user_cards({**query.model_dump(exclude_none=True), "user_id": user_id}).to_dict()

    @app.get("/api/user/cards/{card_id}", response_model=UserCardResponse)
    async def get_user_card(card_id: int, request: Request) -> dict[str, Any]:
        try:
            query = UserCardIdentityQuery.model_validate(dict(request.query_params))
        except PydanticValidationError as error:
            raise _coerce_pydantic_error(error) from error
        user_id = resolve_request_user_id(request, query.user_id, required=True)
        return user_card_service.get_user_card(card_id, user_id).to_dict()

    @app.post("/api/user/cards", status_code=201, response_model=UserCardResponse)
    async def create_user_card(request: Request) -> dict[str, Any]:
        payload = await request.json()
        resolved_user_id = resolve_request_user_id(
            request,
            payload.get("user_id"),
            required=False,
            missing_message="missing required fields: user_id",
        )
        if resolved_user_id is not None:
            payload["user_id"] = resolved_user_id
        missing = [field_name for field_name in ("user_id", "issuer_bank_code") if not payload.get(field_name)]
        if missing:
            raise ValidationError(f"missing required fields: {', '.join(missing)}")
        try:
            body = UserCardCreateRequest.model_validate(payload)
        except PydanticValidationError as error:
            raise _coerce_pydantic_error(error) from error
        return user_card_service.create_user_card(body.model_dump()).to_dict()

    @app.put("/api/user/cards/{card_id}", response_model=UserCardResponse)
    async def update_user_card(card_id: int, request: Request) -> dict[str, Any]:
        payload = await request.json()
        resolved_user_id = resolve_request_user_id(request, payload.get("user_id"), required=True)
        payload["user_id"] = resolved_user_id
        try:
            body = UserCardUpdateRequest.model_validate(payload)
        except PydanticValidationError as error:
            raise _coerce_pydantic_error(error) from error
        return user_card_service.update_user_card(card_id, body.model_dump(exclude_none=True)).to_dict()

    @app.delete("/api/user/cards/{card_id}", response_model=UserCardResponse)
    async def delete_user_card(card_id: int, request: Request) -> dict[str, Any]:
        payload = await request.json() if await request.body() else {}
        try:
            body = UserCardIdentityQuery.model_validate(payload)
        except PydanticValidationError as error:
            raise _coerce_pydantic_error(error) from error
        user_id = resolve_request_user_id(request, body.user_id, required=True)
        return user_card_service.delete_user_card(card_id, user_id).to_dict()

    @app.post("/api/user/activities", status_code=201, response_model=ActivityResponse)
    async def submit_user_activity(request: Request) -> dict[str, Any]:
        payload = await request.json()
        resolved_user_id = resolve_request_user_id(
            request,
            payload.get("user_id"),
            required=True,
        )
        payload["created_by"] = resolved_user_id
        payload["submission_source"] = "user"
        missing = [
            field_name
            for field_name in ("title", "event_type_code", "issuer_bank_code", "card_network_code", "start_at", "end_at")
            if not payload.get(field_name)
        ]
        if missing:
            raise ValidationError(f"missing required fields: {', '.join(missing)}")
        try:
            body = ActivityCreateRequest.model_validate(payload)
        except PydanticValidationError as error:
            raise _coerce_pydantic_error(error) from error
        activity = service.submit_user_activity(
            resolved_user_id,
            body.model_dump(exclude_none=True),
            account_service=require_account_service(),
        )
        if activity.lifecycle_status == int(LifecycleStatus.ONLINE):
            try:
                user_card_service.dispatch_push_notifications(activity_id=activity.id)
            except Exception:
                pass
        return serialize_activity_payload(request, activity, audience="admin")

    @app.get("/api/user/activities", response_model=ActivityListResponse)
    async def list_user_submitted_activities(request: Request) -> dict[str, Any]:
        query_params = dict(request.query_params)
        explicit_user_id = query_params.pop("user_id", None)
        user_id = resolve_request_user_id(request, explicit_user_id, required=True)
        query_params["created_by"] = user_id
        query_params.setdefault("page", "1")
        query_params.setdefault("page_size", "20")
        try:
            query = ActivityListQueryRequest.model_validate(query_params)
        except PydanticValidationError as error:
            raise _coerce_pydantic_error(error) from error
        result = service.list_activities(query.model_dump(exclude_none=True))
        return {
            "items": [serialize_activity_payload(request, item, audience="admin") for item in result.items],
            "total": result.total,
            "page": result.page,
            "page_size": result.page_size,
        }

    @app.post("/api/admin/activities", status_code=201, response_model=ActivityResponse)
    async def create_activity(request: Request) -> dict[str, Any]:
        require_admin(request)
        payload = await request.json()
        missing = [
            field_name
            for field_name in ("title", "event_type_code", "issuer_bank_code", "card_network_code", "start_at", "end_at", "created_by")
            if not payload.get(field_name)
        ]
        if missing:
            raise ValidationError(f"missing required fields: {', '.join(missing)}")
        try:
            body = ActivityCreateRequest.model_validate(payload)
        except PydanticValidationError as error:
            raise _coerce_pydantic_error(error) from error
        activity = service.create_activity(body.model_dump(exclude_none=True))
        return serialize_activity_payload(request, activity, audience="admin")

    @app.get("/api/admin/activities", response_model=ActivityListResponse)
    async def list_activities(request: Request) -> dict[str, Any]:
        require_admin(request)
        try:
            query = ActivityListQueryRequest.model_validate(dict(request.query_params))
        except PydanticValidationError as error:
            raise _coerce_pydantic_error(error) from error
        result = service.list_activities(query.model_dump(exclude_none=True))
        return {
            "items": [serialize_activity_payload(request, item, audience="admin") for item in result.items],
            "total": result.total,
            "page": result.page,
            "page_size": result.page_size,
        }

    @app.get("/api/admin/activities/{activity_id}", response_model=ActivityResponse)
    async def get_activity(activity_id: int, request: Request) -> dict[str, Any]:
        require_admin(request)
        activity = service.get_activity(activity_id)
        return serialize_activity_payload(request, activity, audience="admin")

    @app.put("/api/admin/activities/{activity_id}", response_model=ActivityResponse)
    async def update_activity(activity_id: int, request: Request) -> dict[str, Any]:
        require_admin(request)
        try:
            body = ActivityUpdateRequest.model_validate(await request.json())
        except PydanticValidationError as error:
            raise _coerce_pydantic_error(error) from error
        activity = service.update_activity(activity_id, body.model_dump(exclude_none=True))
        return serialize_activity_payload(request, activity, audience="admin")

    @app.post("/api/admin/activities/{activity_id}/review", response_model=ActivityResponse)
    async def review_activity(activity_id: int, request: Request) -> dict[str, Any]:
        require_admin(request)
        try:
            body = ActivityReviewRequest.model_validate(await request.json())
        except PydanticValidationError as error:
            raise _coerce_pydantic_error(error) from error
        reviewed = service.review_activity(activity_id, body.model_dump(exclude_none=True))
        if body.is_valid and service.is_user_submission(reviewed):
            published = service.publish_activity(activity_id, body.reviewed_by)
            try:
                user_card_service.dispatch_push_notifications(activity_id=activity_id)
            except Exception:
                pass
            return serialize_activity_payload(request, published, audience="admin")
        return serialize_activity_payload(request, reviewed, audience="admin")

    @app.post("/api/admin/activities/{activity_id}/publish", response_model=ActivityResponse)
    async def publish_activity(activity_id: int, request: Request) -> dict[str, Any]:
        require_admin(request)
        try:
            body = ActivityOperatorRequest.model_validate(await request.json())
        except PydanticValidationError as error:
            raise _coerce_pydantic_error(error) from error
        result = service.publish_activity(activity_id, body.operator_user_id)
        try:
            user_card_service.dispatch_push_notifications(activity_id=activity_id)
        except Exception:
            pass
        return serialize_activity_payload(request, result, audience="admin")

    @app.post("/api/admin/activities/{activity_id}/offline", response_model=ActivityResponse)
    async def offline_activity(activity_id: int, request: Request) -> dict[str, Any]:
        require_admin(request)
        try:
            body = ActivityOfflineRequest.model_validate(await request.json())
        except PydanticValidationError as error:
            raise _coerce_pydantic_error(error) from error
        activity = service.offline_activity(activity_id, body.operator_user_id, body.reason)
        return serialize_activity_payload(request, activity, audience="admin")

    @app.delete("/api/admin/activities/{activity_id}", response_model=ActivityResponse)
    async def delete_activity(activity_id: int, request: Request) -> dict[str, Any]:
        require_admin(request)
        payload = await request.json() if await request.body() else {}
        try:
            body = ActivityDeleteRequest.model_validate(payload)
        except PydanticValidationError as error:
            raise _coerce_pydantic_error(error) from error
        activity = service.delete_activity(
            activity_id,
            body.operator_user_id or "system",
            body.reason,
        )
        return serialize_activity_payload(request, activity, audience="admin")

    @app.post("/api/admin/push-notifications/dispatch", response_model=PushDispatchResponse)
    async def dispatch_push_notifications(request: Request) -> dict[str, Any]:
        require_admin(request)
        body = await request.json() if await request.body() else {}
        activity_id = body.get("activity_id")
        user_id = body.get("user_id")
        return user_card_service.dispatch_push_notifications(
            activity_id=int(activity_id) if activity_id is not None else None,
            user_id=str(user_id) if user_id is not None else None,
        ).to_dict()

    @app.post("/api/admin/claim-reminders/dispatch", response_model=PushDispatchResponse)
    async def dispatch_claim_reminders(request: Request) -> dict[str, Any]:
        require_admin(request)
        body = await request.json() if await request.body() else {}
        activity_id = body.get("activity_id")
        user_id = body.get("user_id")
        current_time = body.get("current_time")
        return user_card_service.dispatch_claim_reminders(
            activity_id=int(activity_id) if activity_id is not None else None,
            user_id=str(user_id) if user_id is not None else None,
            current_time=str(current_time) if current_time is not None else None,
        ).to_dict()

    @app.get("/api/admin/accounts", response_model=AccountListResponse)
    async def list_admin_accounts(request: Request) -> dict[str, Any]:
        require_admin(request)
        keyword = str(request.query_params.get("keyword", "")).strip()
        items = require_account_service().list_accounts(keyword, limit=20)
        return {
            "items": [item.to_dict() for item in items],
            "total": len(items),
        }

    @app.patch(
        "/api/admin/accounts/{user_uid}/activity-submission-permission",
        response_model=AccountResponse,
    )
    async def update_admin_account_submission_permission(user_uid: str, request: Request) -> dict[str, Any]:
        require_admin(request)
        try:
            body = AdminAccountPermissionUpdateRequest.model_validate(await request.json())
        except PydanticValidationError as error:
            raise _coerce_pydantic_error(error) from error
        account = require_account_service().update_activity_submission_permission(
            user_uid,
            body.activity_submission_permission,
        )
        return account.to_dict()

    @app.get("/api/admin/card-catalog")
    async def get_admin_card_catalog(request: Request) -> dict[str, Any]:
        require_admin(request)
        return user_card_service.metadata()

    @app.post("/api/admin/card-catalog/issuers", status_code=201)
    async def upsert_admin_card_issuer(request: Request) -> dict[str, Any]:
        require_admin(request)
        try:
            body = CardIssuerUpsertRequest.model_validate(await request.json())
        except PydanticValidationError as error:
            raise _coerce_pydantic_error(error) from error
        return user_card_service.upsert_catalog_issuer(body.model_dump(exclude_none=True))

    @app.post("/api/admin/card-catalog/products", status_code=201)
    async def upsert_admin_card_product(request: Request) -> dict[str, Any]:
        require_admin(request)
        try:
            body = CardProductUpsertRequest.model_validate(await request.json())
        except PydanticValidationError as error:
            raise _coerce_pydantic_error(error) from error
        return user_card_service.upsert_catalog_product(body.model_dump(exclude_none=True))

    @app.post("/api/admin/card-catalog/aliases", status_code=201)
    async def create_admin_card_alias(request: Request) -> dict[str, Any]:
        admin = require_admin(request)
        try:
            body = CardAliasCreateRequest.model_validate(await request.json())
        except PydanticValidationError as error:
            raise _coerce_pydantic_error(error) from error
        return user_card_service.create_catalog_alias(
            body.model_dump(exclude_none=True),
            created_by=getattr(admin, "email", None),
        )

    @app.get("/api/admin/card-catalog/candidates")
    async def list_admin_card_catalog_candidates(request: Request) -> dict[str, Any]:
        require_admin(request)
        status = request.query_params.get("status", "pending")
        return user_card_service.list_catalog_candidates(status)

    @app.post("/api/admin/card-catalog/candidates/{candidate_id}/resolve")
    async def resolve_admin_card_catalog_candidate(candidate_id: int, request: Request) -> dict[str, Any]:
        admin = require_admin(request)
        try:
            body = CardCatalogCandidateResolveRequest.model_validate(await request.json())
        except PydanticValidationError as error:
            raise _coerce_pydantic_error(error) from error
        return user_card_service.resolve_catalog_candidate(
            candidate_id,
            body.model_dump(exclude_none=True),
            reviewed_by=getattr(admin, "email", None),
        )

    @app.post("/api/admin/card-catalog/candidates/{candidate_id}/ignore")
    async def ignore_admin_card_catalog_candidate(candidate_id: int, request: Request) -> dict[str, Any]:
        admin = require_admin(request)
        payload = await request.json() if await request.body() else {}
        try:
            body = CardCatalogCandidateIgnoreRequest.model_validate(payload)
        except PydanticValidationError as error:
            raise _coerce_pydantic_error(error) from error
        return user_card_service.ignore_catalog_candidate(
            candidate_id,
            body.model_dump(exclude_none=True),
            reviewed_by=getattr(admin, "email", None),
        )

    @app.post("/api/admin/uploads/images", status_code=201, response_model=UploadImageResponse)
    async def upload_image(request: Request, file: UploadFile = File(...)) -> dict[str, Any]:
        admin = require_admin(request)
        return await persist_uploaded_image(request, file=file, created_by=getattr(admin, "email", None))

    @app.post("/api/user/uploads/images", status_code=201, response_model=UploadImageResponse)
    async def upload_user_image(request: Request, file: UploadFile = File(...)) -> dict[str, Any]:
        user_id = resolve_request_user_id(request, None, required=True)
        return await persist_uploaded_image(request, file=file, created_by=user_id)

    @app.get("/api/files/{asset_id}/content", name="serve_file_asset")
    async def serve_file_asset(
        asset_id: int,
        request: Request,
        expires: int,
        disposition: str,
        signature: str,
    ) -> Response:
        if disposition not in {"inline", "attachment"}:
            raise ValidationError("invalid file disposition")
        now_ts = int(datetime.now(timezone.utc).timestamp())
        if expires < now_ts:
            raise AuthorizationError("FILE_URL_EXPIRED", "file url expired")
        expected_signature = build_file_signature(asset_id=asset_id, expires_at=expires, disposition=disposition)
        if not hmac.compare_digest(signature, expected_signature):
            raise AuthorizationError("FILE_URL_INVALID", "file url signature is invalid")
        asset = require_file_asset_repository().get_file_asset(asset_id)
        if asset is None:
            raise ActivityNotFoundError(f"file asset {asset_id} not found")
        content = file_storage.read_bytes(
            StoredFile(
                backend=asset.storage_backend,
                bucket_name=asset.bucket_name,
                object_key=asset.object_key,
            )
        )
        filename = Path(asset.original_filename).name or f"asset-{asset.id}"
        headers = {
            "Content-Disposition": f'{disposition}; filename="{filename}"',
            "Cache-Control": "private, max-age=60",
            "ETag": asset.md5_hex,
        }
        return Response(content=content, media_type=asset.content_type, headers=headers)

    @app.post("/api/activity-drafts/parse", response_model=ActivityDraftParseResponse)
    async def parse_activity_draft(
        request: Request,
        note: str | None = Form(default=None),
        file: UploadFile | None = File(default=None),
    ) -> dict[str, Any]:
        require_activity_parse_access(request)
        if file is not None and (not file.content_type or not file.content_type.startswith("image/")):
            raise ValueError("only image uploads are supported")
        parser: ActivityDraftParser = app.state.activity_draft_parser
        result: ActivityDraftParseResult = await parser.parse(
            note=note,
            image_bytes=await file.read() if file is not None else None,
            image_content_type=file.content_type if file is not None else None,
        )
        return result.to_dict()

    @app.get("/admin")
    async def admin_index(request: Request):
        if getattr(request.state, "current_admin", None) is None:
            return RedirectResponse(url="/admin/login", status_code=302)
        return FileResponse(static_dir / "admin.html", media_type="text/html")

    @app.get("/admin/activities/new")
    @app.get("/admin/activities/manage")
    @app.get("/admin/accounts/manage")
    @app.get("/admin/card-catalog/manage")
    @app.get("/admin/user-cards/new")
    @app.get("/admin/user-cards/manage")
    @app.get("/admin/user-cards/detail")
    async def admin_pages(request: Request):
        if getattr(request.state, "current_admin", None) is None:
            return RedirectResponse(url="/admin/login", status_code=302)
        return FileResponse(static_dir / ADMIN_PAGE_MAP[request.url.path], media_type="text/html")

    @app.get("/")
    @app.get("/register")
    @app.get("/account")
    @app.get("/cards/new")
    @app.get("/activities")
    @app.get("/activities/submit")
    @app.get("/admin/login")
    async def public_pages(request: Request) -> FileResponse:
        return FileResponse(static_dir / PUBLIC_PAGE_MAP[request.url.path], media_type="text/html")

    @app.get("/activities/{activity_id}")
    async def activity_detail_page(activity_id: int) -> FileResponse:
        _ = activity_id
        return FileResponse(static_dir / "activity-detail.html", media_type="text/html")

    return app


def create_server(*args, **kwargs):
    return create_app(*args, **kwargs)
