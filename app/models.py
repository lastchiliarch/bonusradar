from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from enum import IntEnum
from typing import Any

from .user_card_catalog import (
    get_user_card_bank_label,
    get_user_card_level_label,
    get_user_card_network_label,
    get_user_card_product_label,
    get_user_card_type_label,
    user_card_metadata,
)


class LifecycleStatus(IntEnum):
    DRAFT = 100
    PENDING_REVIEW = 110
    READY = 120
    ONLINE = 130
    OFFLINE = 140
    INVALID = 150
    DELETED = 190


class VerificationStatus(IntEnum):
    PENDING = 10
    VALID = 20
    INVALID = 30


class AccountStatus(IntEnum):
    PENDING_VERIFICATION = 10
    ACTIVE = 20
    SUSPENDED = 30
    CLOSED = 40
    DELETED = 90


LIFECYCLE_STATUS_LABELS = {
    LifecycleStatus.DRAFT: "draft",
    LifecycleStatus.PENDING_REVIEW: "pending_review",
    LifecycleStatus.READY: "ready",
    LifecycleStatus.ONLINE: "online",
    LifecycleStatus.OFFLINE: "offline",
    LifecycleStatus.INVALID: "invalid",
    LifecycleStatus.DELETED: "deleted",
}

VERIFICATION_STATUS_LABELS = {
    VerificationStatus.PENDING: "pending",
    VerificationStatus.VALID: "valid",
    VerificationStatus.INVALID: "invalid",
}

ACCOUNT_STATUS_LABELS = {
    AccountStatus.PENDING_VERIFICATION: "pending_verification",
    AccountStatus.ACTIVE: "active",
    AccountStatus.SUSPENDED: "suspended",
    AccountStatus.CLOSED: "closed",
    AccountStatus.DELETED: "deleted",
}

ACTIVITY_TYPE_OPTIONS = [
    {"code": "bank", "label": "银行活动"},
    {"code": "ecommerce", "label": "电商活动"},
    {"code": "hotel", "label": "酒店活动"},
    {"code": "airline", "label": "航司活动"},
]

EVENT_TYPE_OPTIONS = [
    {"code": "cashback", "label": "返现"},
    {"code": "lottery", "label": "抽奖"},
    {"code": "points", "label": "积分兑换"},
    {"code": "welcome_bonus", "label": "迎新礼"},
    {"code": "spend_target", "label": "消费达标"},
    {"code": "travel", "label": "出行权益"},
    {"code": "shopping", "label": "购物优惠"},
]

URGENCY_LEVEL_OPTIONS = [
    {"code": "normal", "label": "常规关注"},
    {"code": "soon", "label": "近期结束"},
    {"code": "urgent", "label": "紧急提醒"},
    {"code": "flash", "label": "限时秒杀"},
]

CARD_LEVEL_OPTIONS = [
    {"code": "standard", "label": "普卡/Standard 及以上"},
    {"code": "classic", "label": "Classic 及以上"},
    {"code": "green", "label": "Green 及以上"},
    {"code": "gold", "label": "金卡/Gold 及以上"},
    {"code": "platinum", "label": "白金/Platinum 及以上"},
    {"code": "signature", "label": "Signature 及以上"},
    {"code": "world", "label": "World 及以上"},
    {"code": "diamond", "label": "钻石卡及以上"},
    {"code": "world_elite", "label": "World Elite 及以上"},
    {"code": "infinite", "label": "Infinite 及以上"},
    {"code": "centurion", "label": "Centurion 及以上"},
]

CARD_TYPE_OPTIONS = [
    {"code": "credit", "label": "仅信用卡"},
    {"code": "debit", "label": "仅借记卡"},
]

ACTIVITY_TYPE_LABELS = {item["code"]: item["label"] for item in ACTIVITY_TYPE_OPTIONS}
EVENT_TYPE_LABELS = {item["code"]: item["label"] for item in EVENT_TYPE_OPTIONS}
URGENCY_LEVEL_LABELS = {item["code"]: item["label"] for item in URGENCY_LEVEL_OPTIONS}
CARD_LEVEL_LABELS = {item["code"]: item["label"] for item in CARD_LEVEL_OPTIONS}
CARD_TYPE_LABELS = {item["code"]: item["label"] for item in CARD_TYPE_OPTIONS}
LOCKED_DETAIL_LABEL = "登录后查看"

def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


@dataclass(slots=True)
class Activity:
    id: int
    title: str
    summary: str | None
    content: str | None
    source_url: str | None
    source_type: str | None
    source_note: str | None
    deep_link: str | None
    landing_page_url: str | None
    image_url: str | None
    image_asset_id: int | None
    activity_type: str
    event_type_code: str
    issuer_bank_code: str
    issuer_bank_name: str | None
    card_network_code: str
    card_network_name: str | None
    card_product_code: str | None
    card_product_name: str | None
    card_level_requirement: str | None
    card_type_restriction: str | None
    country_code: str | None
    region_code: str | None
    reward_detail: str | None
    estimated_value_amount: float | None
    claim_reminder_enabled: int
    claim_delay_days: int | None
    claim_release_time: str | None
    claim_notify_at: str | None
    claim_starts_at: str | None
    claim_note: str | None
    participation_condition: str | None
    participation_steps: str | None
    risk_tip: str | None
    value_score: int | None
    urgency_level_code: str
    tags: str | None
    raw_data: str | None
    issuer_entity: str | None
    issuer_group: str | None
    card_network: str | None
    card_product: str | None
    card_type_constraint: str | None
    card_level_min: str | None
    normalization_status: str | None
    normalization_confidence: float | None
    normalization_version: str | None
    normalized_at: str | None
    start_at: str
    end_at: str
    lifecycle_status: int
    verification_status: int
    review_note: str | None
    created_by: str
    reviewed_by: str | None
    published_at: str | None
    offline_at: str | None
    deleted_at: str | None
    created_at: str
    updated_at: str

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["lifecycle_status_label"] = LIFECYCLE_STATUS_LABELS[LifecycleStatus(self.lifecycle_status)]
        payload["verification_status_label"] = VERIFICATION_STATUS_LABELS[
            VerificationStatus(self.verification_status)
        ]
        payload["activity_type_label"] = ACTIVITY_TYPE_LABELS.get(self.activity_type, self.activity_type)
        payload["event_type_label"] = EVENT_TYPE_LABELS.get(self.event_type_code, self.event_type_code)
        payload["urgency_level_label"] = URGENCY_LEVEL_LABELS.get(self.urgency_level_code, self.urgency_level_code)
        payload["card_level_requirement_label"] = (
            CARD_LEVEL_LABELS.get(self.card_level_requirement, self.card_level_requirement)
            if self.card_level_requirement
            else "不限卡等级"
        )
        payload["card_type_restriction_label"] = (
            CARD_TYPE_LABELS.get(self.card_type_restriction, self.card_type_restriction)
            if self.card_type_restriction
            else "不限卡种"
        )
        return payload

    def to_public_dict(self) -> dict[str, Any]:
        payload = self.to_dict()
        for field_name in (
            "content",
            "source_url",
            "source_type",
            "source_note",
            "deep_link",
            "landing_page_url",
            "reward_detail",
            "participation_condition",
            "participation_steps",
            "risk_tip",
            "card_level_requirement",
            "card_type_restriction",
            "card_product_code",
            "card_product_name",
            "review_note",
            "reviewed_by",
            "published_at",
            "offline_at",
            "deleted_at",
        ):
            payload[field_name] = None
        payload["card_level_requirement_label"] = LOCKED_DETAIL_LABEL
        payload["card_type_restriction_label"] = LOCKED_DETAIL_LABEL
        payload["has_full_access"] = False
        return payload

    def to_member_dict(self) -> dict[str, Any]:
        payload = self.to_dict()
        payload["has_full_access"] = True
        return payload


@dataclass(slots=True)
class CreateActivityCommand:
    title: str
    summary: str | None
    content: str | None
    source_url: str | None
    source_type: str | None
    source_note: str | None
    deep_link: str | None
    landing_page_url: str | None
    image_url: str | None
    image_asset_id: int | None
    activity_type: str
    event_type_code: str
    issuer_bank_code: str
    issuer_bank_name: str | None
    card_network_code: str
    card_network_name: str | None
    card_product_code: str | None
    card_product_name: str | None
    card_level_requirement: str | None
    card_type_restriction: str | None
    country_code: str | None
    region_code: str | None
    reward_detail: str | None
    estimated_value_amount: float | None
    claim_reminder_enabled: int
    claim_delay_days: int | None
    claim_release_time: str | None
    claim_notify_at: str | None
    claim_starts_at: str | None
    claim_note: str | None
    participation_condition: str | None
    participation_steps: str | None
    risk_tip: str | None
    value_score: int | None
    urgency_level_code: str
    tags: str | None
    raw_data: str | None
    issuer_entity: str | None
    issuer_group: str | None
    card_network: str | None
    card_product: str | None
    card_type_constraint: str | None
    card_level_min: str | None
    normalization_status: str | None
    normalization_confidence: float | None
    normalization_version: str | None
    normalized_at: str | None
    start_at: str
    end_at: str
    created_by: str


@dataclass(slots=True)
class UpdateActivityCommand:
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
    claim_reminder_enabled: int | None = None
    claim_delay_days: int | None = None
    claim_release_time: str | None = None
    claim_notify_at: str | None = None
    claim_starts_at: str | None = None
    claim_note: str | None = None
    participation_condition: str | None = None
    participation_steps: str | None = None
    risk_tip: str | None = None
    value_score: int | None = None
    urgency_level_code: str | None = None
    tags: str | None = None
    raw_data: str | None = None
    issuer_entity: str | None = None
    issuer_group: str | None = None
    card_network: str | None = None
    card_product: str | None = None
    card_type_constraint: str | None = None
    card_level_min: str | None = None
    normalization_status: str | None = None
    normalization_confidence: float | None = None
    normalization_version: str | None = None
    normalized_at: str | None = None
    start_at: str | None = None
    end_at: str | None = None


@dataclass(slots=True)
class ReviewActivityCommand:
    reviewed_by: str
    review_note: str | None
    is_valid: bool


@dataclass(slots=True)
class ActivityListQuery:
    keyword: str | None = None
    activity_type: str | None = None
    issuer_bank_code: str | None = None
    card_network_code: str | None = None
    event_type_code: str | None = None
    lifecycle_status: int | None = None
    verification_status: int | None = None
    created_by: str | None = None
    page: int = 1
    page_size: int = 20


@dataclass(slots=True)
class ActivityListResult:
    items: list[Activity]
    total: int
    page: int
    page_size: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "items": [item.to_dict() for item in self.items],
            "total": self.total,
            "page": self.page,
            "page_size": self.page_size,
        }


@dataclass(slots=True)
class FileAsset:
    id: int
    storage_backend: str
    bucket_name: str | None
    object_key: str
    file_category: str
    original_filename: str
    content_type: str
    size_bytes: int
    md5_hex: str
    created_by: str | None
    created_at: str
    updated_at: str


def activity_metadata() -> dict[str, Any]:
    return {
        "activity_types": ACTIVITY_TYPE_OPTIONS,
        "event_types": EVENT_TYPE_OPTIONS,
        "urgency_levels": URGENCY_LEVEL_OPTIONS,
        "card_levels": CARD_LEVEL_OPTIONS,
        "card_types": CARD_TYPE_OPTIONS,
    }


@dataclass(slots=True)
class UserCard:
    id: int
    user_id: str
    activity_type: str
    raw_data: str | None
    card_code: str
    issuer_bank_code: str
    country_code: str | None
    region_code: str | None
    card_network_code: str | None
    card_product_code: str | None
    card_level_code: str | None
    card_type_code: str | None
    issuer_entity: str | None
    issuer_group: str | None
    card_network: str | None
    card_product: str | None
    card_type: str | None
    card_level: str | None
    normalization_status: str | None
    normalization_confidence: float | None
    normalization_version: str | None
    normalized_at: str | None
    alias: str | None
    is_deleted: int
    created_at: str
    updated_at: str
    deleted_at: str | None

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["issuer_bank_label"] = get_user_card_bank_label(self.issuer_bank_code)
        payload["card_network_label"] = get_user_card_network_label(self.card_network_code)
        payload["card_product_label"] = get_user_card_product_label(self.card_code) or get_user_card_product_label(self.card_product_code)
        payload["card_type_label"] = get_user_card_type_label(self.card_type_code)
        payload["card_level_label"] = get_user_card_level_label(self.card_network_code, self.card_level_code)
        return payload


@dataclass(slots=True)
class CreateUserCardCommand:
    user_id: str
    activity_type: str
    raw_data: str | None
    card_code: str
    normalization_status: str | None
    normalization_confidence: float | None
    normalization_version: str | None
    normalized_at: str | None
    alias: str | None


@dataclass(slots=True)
class UpdateUserCardCommand:
    activity_type: str | None = None
    raw_data: str | None = None
    card_code: str | None = None
    normalization_status: str | None = None
    normalization_confidence: float | None = None
    normalization_version: str | None = None
    normalized_at: str | None = None
    alias: str | None = None


@dataclass(slots=True)
class UserCardListQuery:
    user_id: str
    issuer_bank_code: str | None = None
    country_code: str | None = None
    region_code: str | None = None
    card_type_code: str | None = None
    page: int = 1
    page_size: int = 20


@dataclass(slots=True)
class UserCardListResult:
    items: list[UserCard]
    total: int
    page: int
    page_size: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "items": [item.to_dict() for item in self.items],
            "total": self.total,
            "page": self.page,
            "page_size": self.page_size,
        }


@dataclass(slots=True)
class ActivityMatch:
    activity: Activity
    matched_cards: list[UserCard]
    match_reasons: list[str]
    match_score: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "activity": self.activity.to_member_dict(),
            "matched_cards": [card.to_dict() for card in self.matched_cards],
            "match_reasons": self.match_reasons,
            "match_score": self.match_score,
        }


@dataclass(slots=True)
class ActivityMatchListResult:
    items: list[ActivityMatch]
    total: int
    user_card_total: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "items": [item.to_dict() for item in self.items],
            "total": self.total,
            "user_card_total": self.user_card_total,
        }


@dataclass(slots=True)
class ActivityNotificationResult:
    ok: bool
    message: str
    sent: bool
    matched_total: int
    recipient_email: str | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class PushDispatchResult:
    dispatched: int
    skipped: int
    failed: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class AuthChallenge:
    id: int
    email: str
    user_uid: str | None
    intent: str
    token_hash: str
    redirect_to: str | None
    email_send_log_id: int | None
    expires_at: str
    consumed_at: str | None
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class CreateAuthChallengeCommand:
    email: str
    user_uid: str | None
    intent: str
    token_hash: str
    redirect_to: str | None
    email_send_log_id: int | None
    expires_at: str


@dataclass(slots=True)
class AuthSession:
    id: int
    session_token_hash: str
    user_uid: str
    session_type: str
    status: str
    created_at: str
    expires_at: str
    revoked_at: str | None
    last_seen_at: str | None
    ip_address: str | None
    user_agent: str | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class CreateAuthSessionCommand:
    session_token_hash: str
    user_uid: str
    session_type: str
    status: str
    expires_at: str
    ip_address: str | None
    user_agent: str | None


@dataclass(slots=True)
class AdminUser:
    id: int
    email: str
    password_hash: str
    status: str
    role: str
    last_login_at: str | None
    created_at: str
    updated_at: str

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload.pop("password_hash", None)
        return payload


@dataclass(slots=True)
class CreateAdminUserCommand:
    email: str
    password_hash: str
    status: str
    role: str


@dataclass(slots=True)
class Account:
    id: int
    user_uid: str
    email: str
    email_verified: int
    status: int
    push_email_enabled: int
    push_min_value_amount: float | None
    activity_submission_permission: str
    pending_email: str | None
    pending_email_verified: int
    closed_at: str | None
    deleted_at: str | None
    created_at: str
    updated_at: str

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["status_label"] = ACCOUNT_STATUS_LABELS[AccountStatus(self.status)]
        return payload


@dataclass(slots=True)
class CreateAccountCommand:
    user_uid: str
    email: str
    email_verified: int
    status: int
    push_email_enabled: int
    push_min_value_amount: float | None
    pending_email: str | None
    pending_email_verified: int
    activity_submission_permission: str = "submit_only"


@dataclass(slots=True)
class UpdateAccountCommand:
    email: str | None = None
    email_verified: int | None = None
    status: int | None = None
    push_email_enabled: int | None = None
    push_min_value_amount: float | None = None
    activity_submission_permission: str | None = None
    pending_email: str | None = None
    pending_email_verified: int | None = None
    closed_at: str | None = None
    deleted_at: str | None = None
    clear_pending_email: bool = False
    clear_closed_at: bool = False


@dataclass(slots=True)
class AccountStatusLog:
    id: int
    user_id: int
    from_status: int | None
    to_status: int
    reason_code: str
    operator_user_id: str | None
    created_at: str


@dataclass(slots=True)
class EmailSendLog:
    id: int
    provider: str
    scene: str
    recipient_email: str
    recipient_email_masked: str
    subject: str | None
    status: str
    resend_email_id: str | None
    error_code: str | None
    error_message: str | None
    last_webhook_event: str | None
    created_at: str
    updated_at: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
