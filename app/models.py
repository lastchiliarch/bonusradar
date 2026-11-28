from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from enum import IntEnum
from typing import Any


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

SCENARIO_OPTIONS = [
    {"code": "repayment", "label": "还款/转账"},
    {"code": "fuel", "label": "加油/充电/缴费"},
    {"code": "grocery", "label": "商超/礼品卡"},
    {"code": "dining", "label": "餐饮/外卖"},
    {"code": "travel", "label": "出行/门票/酒店"},
    {"code": "cross_border", "label": "境外/跨境"},
    {"code": "miles_points", "label": "积分/里程"},
    {"code": "welcome", "label": "开卡/新户"},
    {"code": "shopping", "label": "电商购物"},
    {"code": "other", "label": "其他"},
]

RISK_LEVEL_OPTIONS = [
    {"code": "low", "label": "低风险"},
    {"code": "medium", "label": "中风险"},
    {"code": "high", "label": "高风险"},
]

URGENCY_LEVEL_OPTIONS = [
    {"code": "normal", "label": "常规关注"},
    {"code": "soon", "label": "近期结束"},
    {"code": "urgent", "label": "紧急提醒"},
    {"code": "flash", "label": "限时秒杀"},
]

CARD_NETWORK_OPTIONS = [
    {"code": "unionpay", "label": "银联"},
    {"code": "visa", "label": "Visa"},
    {"code": "mastercard", "label": "Mastercard"},
    {"code": "amex", "label": "American Express"},
]

CARD_TYPE_OPTIONS = [
    {"code": "credit", "label": "信用卡"},
    {"code": "debit", "label": "借记卡"},
]

CARD_LEVEL_OPTIONS_BY_NETWORK = {
    "unionpay": [
        {"code": "standard", "label": "普卡"},
        {"code": "gold", "label": "金卡"},
        {"code": "platinum", "label": "白金卡"},
        {"code": "diamond", "label": "钻石卡"},
    ],
    "visa": [
        {"code": "classic", "label": "Classic"},
        {"code": "gold", "label": "Gold"},
        {"code": "platinum", "label": "Platinum"},
        {"code": "signature", "label": "Signature"},
        {"code": "infinite", "label": "Infinite"},
    ],
    "mastercard": [
        {"code": "standard", "label": "Standard"},
        {"code": "gold", "label": "Gold"},
        {"code": "platinum", "label": "Platinum"},
        {"code": "world", "label": "World"},
        {"code": "world_elite", "label": "World Elite"},
    ],
    "amex": [
        {"code": "green", "label": "Green"},
        {"code": "gold", "label": "Gold"},
        {"code": "platinum", "label": "Platinum"},
        {"code": "centurion", "label": "Centurion"},
    ],
}

ACTIVITY_TYPE_LABELS = {item["code"]: item["label"] for item in ACTIVITY_TYPE_OPTIONS}
EVENT_TYPE_LABELS = {item["code"]: item["label"] for item in EVENT_TYPE_OPTIONS}
URGENCY_LEVEL_LABELS = {item["code"]: item["label"] for item in URGENCY_LEVEL_OPTIONS}
SCENARIO_LABELS = {item["code"]: item["label"] for item in SCENARIO_OPTIONS}
RISK_LEVEL_LABELS = {item["code"]: item["label"] for item in RISK_LEVEL_OPTIONS}
CARD_NETWORK_LABELS = {item["code"]: item["label"] for item in CARD_NETWORK_OPTIONS}
CARD_TYPE_LABELS = {item["code"]: item["label"] for item in CARD_TYPE_OPTIONS}
CARD_LEVEL_LABELS = {
    item["code"]: item["label"] for items in CARD_LEVEL_OPTIONS_BY_NETWORK.values() for item in items
}
LOCKED_DETAIL_LABEL = "登录后查看"
CARD_REQUEST_STATUSES = ("pending", "accepted", "rejected")


# ---------------------------------------------------------------------------
# Time helpers — every timestamp in this project is an aware UTC datetime.
# ---------------------------------------------------------------------------


def utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def parse_datetime(value: str | datetime | None) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return ensure_utc(value)
    text = str(value).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return ensure_utc(datetime.fromisoformat(text))
    except ValueError as error:
        raise ValueError(f"invalid datetime value: {value!r}") from error


def to_iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return ensure_utc(value).isoformat(timespec="milliseconds").replace("+00:00", "Z")

BEIJING_UTC_OFFSET_HOURS = 8


def to_beijing_text(value: datetime | None) -> str:
    """北京时间的人类可读写法，用于邮件等面向用户的文本。"""

    if value is None:
        return "-"
    offset = timezone(timedelta(hours=BEIJING_UTC_OFFSET_HOURS))
    return ensure_utc(value).astimezone(offset).strftime("%Y-%m-%d %H:%M（北京时间）")


def serialize_value(value: Any) -> Any:
    if isinstance(value, datetime):
        return to_iso(value)
    if isinstance(value, list):
        return [serialize_value(item) for item in value]
    return value


def serialize_dataclass(instance: Any) -> dict[str, Any]:
    return {key: serialize_value(value) for key, value in asdict(instance).items()}


# ---------------------------------------------------------------------------
# Activity
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class Activity:
    id: int
    title: str
    summary: str | None
    content: str | None
    source_url: str | None
    deep_link: str | None
    landing_page_url: str | None
    image_url: str | None
    image_asset_id: int | None
    activity_type: str
    event_type_code: str
    issuer_bank_code: str
    issuer_bank_name: str | None
    country_code: str | None
    region_code: str | None
    card_network_code: str | None
    card_type_restriction: str | None
    card_level_requirement: str | None
    source_type: str | None
    reward_detail: str | None
    estimated_value_amount: float | None
    claim_reminder_enabled: int
    claim_delay_days: int | None
    claim_release_time: str | None
    claim_notify_at: datetime | None
    claim_starts_at: datetime | None
    claim_note: str | None
    participation_condition: str | None
    participation_steps: str | None
    risk_tip: str | None
    value_score: int | None
    urgency_level_code: str
    tags: str | None
    card_codes: list[str]
    submission_source: str
    start_at: datetime
    end_at: datetime
    lifecycle_status: int
    verification_status: int
    review_note: str | None
    created_by: str
    reviewed_by: str | None
    published_at: datetime | None
    offline_at: datetime | None
    deleted_at: datetime | None
    created_at: datetime
    updated_at: datetime

    def to_dict(self) -> dict[str, Any]:
        payload = serialize_dataclass(self)
        payload["lifecycle_status_label"] = LIFECYCLE_STATUS_LABELS[LifecycleStatus(self.lifecycle_status)]
        payload["verification_status_label"] = VERIFICATION_STATUS_LABELS[
            VerificationStatus(self.verification_status)
        ]
        payload["activity_type_label"] = ACTIVITY_TYPE_LABELS.get(self.activity_type, self.activity_type)
        payload["event_type_label"] = EVENT_TYPE_LABELS.get(self.event_type_code, self.event_type_code)
        payload["urgency_level_label"] = URGENCY_LEVEL_LABELS.get(
            self.urgency_level_code, self.urgency_level_code
        )
        # 卡组织 / 卡种 / 等级限制复用 card_products 的 code 词表，标签从同一张表派生。
        payload["card_network_label"] = (
            CARD_NETWORK_LABELS.get(self.card_network_code) if self.card_network_code else None
        )
        payload["card_type_restriction_label"] = (
            CARD_TYPE_LABELS.get(self.card_type_restriction) if self.card_type_restriction else None
        )
        payload["card_level_requirement_label"] = (
            CARD_LEVEL_LABELS.get(self.card_level_requirement) if self.card_level_requirement else None
        )
        return payload

    def to_public_dict(self) -> dict[str, Any]:
        payload = self.to_dict()
        for field_name in (
            "content",
            "source_url",
            "deep_link",
            "landing_page_url",
            "reward_detail",
            "participation_condition",
            "participation_steps",
            "risk_tip",
            "review_note",
            "reviewed_by",
            "published_at",
            "offline_at",
            "deleted_at",
        ):
            payload[field_name] = None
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
    deep_link: str | None
    landing_page_url: str | None
    image_url: str | None
    image_asset_id: int | None
    activity_type: str
    event_type_code: str
    issuer_bank_code: str
    issuer_bank_name: str | None
    country_code: str | None
    region_code: str | None
    card_network_code: str | None
    card_type_restriction: str | None
    card_level_requirement: str | None
    source_type: str | None
    reward_detail: str | None
    estimated_value_amount: float | None
    claim_reminder_enabled: int
    claim_delay_days: int | None
    claim_release_time: str | None
    claim_notify_at: datetime | None
    claim_starts_at: datetime | None
    claim_note: str | None
    participation_condition: str | None
    participation_steps: str | None
    risk_tip: str | None
    value_score: int | None
    urgency_level_code: str
    tags: str | None
    card_codes: list[str]
    submission_source: str
    start_at: datetime
    end_at: datetime
    created_by: str


@dataclass(slots=True)
class UpdateActivityCommand:
    title: str | None = None
    summary: str | None = None
    content: str | None = None
    source_url: str | None = None
    deep_link: str | None = None
    landing_page_url: str | None = None
    image_url: str | None = None
    image_asset_id: int | None = None
    activity_type: str | None = None
    event_type_code: str | None = None
    issuer_bank_code: str | None = None
    issuer_bank_name: str | None = None
    country_code: str | None = None
    region_code: str | None = None
    card_network_code: str | None = None
    card_type_restriction: str | None = None
    card_level_requirement: str | None = None
    source_type: str | None = None
    reward_detail: str | None = None
    estimated_value_amount: float | None = None
    claim_reminder_enabled: int | None = None
    claim_delay_days: int | None = None
    claim_release_time: str | None = None
    claim_notify_at: datetime | None = None
    claim_starts_at: datetime | None = None
    claim_note: str | None = None
    participation_condition: str | None = None
    participation_steps: str | None = None
    risk_tip: str | None = None
    value_score: int | None = None
    urgency_level_code: str | None = None
    tags: str | None = None
    card_codes: list[str] | None = None
    start_at: datetime | None = None
    end_at: datetime | None = None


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
    event_type_code: str | None = None
    lifecycle_status: int | None = None
    verification_status: int | None = None
    created_by: str | None = None
    card_code: str | None = None
    card_network_code: str | None = None
    ends_before: datetime | None = None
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
    created_at: datetime
    updated_at: datetime

    def to_dict(self) -> dict[str, Any]:
        return serialize_dataclass(self)


def activity_metadata() -> dict[str, Any]:
    return {
        "activity_types": ACTIVITY_TYPE_OPTIONS,
        "event_types": EVENT_TYPE_OPTIONS,
        "urgency_levels": URGENCY_LEVEL_OPTIONS,
        "card_networks": CARD_NETWORK_OPTIONS,
        "card_types": CARD_TYPE_OPTIONS,
        "card_levels_by_network": CARD_LEVEL_OPTIONS_BY_NETWORK,
    }


# ---------------------------------------------------------------------------
# Card catalog (issuers / products / requests) and user holdings
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class Issuer:
    code: str
    name: str
    country_code: str | None
    is_active: int
    created_at: datetime
    updated_at: datetime

    def to_dict(self) -> dict[str, Any]:
        return serialize_dataclass(self)


@dataclass(slots=True)
class CreateIssuerCommand:
    code: str
    name: str
    country_code: str | None


@dataclass(slots=True)
class CardProduct:
    code: str
    display_name: str
    issuer_code: str
    network_code: str | None
    level_code: str | None
    type_code: str | None
    is_active: int
    created_at: datetime
    updated_at: datetime
    alias: str | None = None
    issuer_name: str | None = None

    def to_dict(self) -> dict[str, Any]:
        payload = serialize_dataclass(self)
        payload["network_label"] = CARD_NETWORK_LABELS.get(self.network_code or "", self.network_code)
        payload["level_label"] = CARD_LEVEL_LABELS.get(self.level_code or "", self.level_code)
        payload["type_label"] = CARD_TYPE_LABELS.get(self.type_code or "", self.type_code)
        return payload


@dataclass(slots=True)
class CreateCardProductCommand:
    code: str
    display_name: str
    issuer_code: str
    network_code: str | None
    level_code: str | None
    type_code: str | None
    alias: str | None = None


@dataclass(slots=True)
class CardProductListQuery:
    keyword: str | None = None
    issuer_code: str | None = None
    network_code: str | None = None
    include_inactive: bool = False
    page: int = 1
    page_size: int = 50


@dataclass(slots=True)
class CardProductListResult:
    items: list[CardProduct]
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
class CardRequest:
    id: int
    user_id: str
    input_text: str
    nickname: str | None
    note: str | None
    status: str
    reviewed_by: str | None
    reviewed_at: datetime | None
    created_at: datetime

    def to_dict(self) -> dict[str, Any]:
        return serialize_dataclass(self)


@dataclass(slots=True)
class CreateCardRequestCommand:
    user_id: str
    input_text: str
    nickname: str | None = None
    note: str | None = None


@dataclass(slots=True)
class UserCard:
    """用户持有的一张卡。

    只存“持有事实”：绑了哪个卡模板 + 用户自己的昵称。发卡行 / 卡组织 / 等级 /
    别名全部从 `card_products` join 出来，不在这里复制（见 docs/card-and-activity-model.md）。
    `nickname` 是用户私有叫法，只在“我的卡”场景展示；`alias` 是卡友通用简称，用于公开展示。
    """

    id: int
    user_id: str
    product_code: str
    nickname: str | None
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None
    alias: str | None = None
    product_name: str | None = None
    issuer_code: str | None = None
    issuer_name: str | None = None
    network_code: str | None = None
    level_code: str | None = None
    type_code: str | None = None
    #: 发卡地（GB/T 2260 省/市码），用户选填；None = 不限制发卡地，匹配结果标 degraded
    issue_region: str | None = None

    def to_dict(self) -> dict[str, Any]:
        payload = serialize_dataclass(self)
        payload["display_name"] = self.nickname or self.alias or self.product_name or self.product_code
        payload["network_label"] = CARD_NETWORK_LABELS.get(self.network_code or "", self.network_code)
        payload["level_label"] = CARD_LEVEL_LABELS.get(self.level_code or "", self.level_code)
        payload["type_label"] = CARD_TYPE_LABELS.get(self.type_code or "", self.type_code)
        return payload


@dataclass(slots=True)
class CreateUserCardCommand:
    user_id: str
    product_code: str
    nickname: str | None
    issue_region: str | None = None


@dataclass(slots=True)
class UpdateUserCardCommand:
    nickname: str | None = None
    clear_nickname: bool = False
    #: 发卡地；None = 本次不改，清空用 ``clear_issue_region``
    issue_region: str | None = None
    clear_issue_region: bool = False


@dataclass(slots=True)
class UserCardListQuery:
    user_id: str
    issuer_code: str | None = None
    network_code: str | None = None
    type_code: str | None = None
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

    def to_dict(self) -> dict[str, Any]:
        return {
            "activity": self.activity.to_member_dict(),
            "matched_cards": [card.to_dict() for card in self.matched_cards],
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


# ---------------------------------------------------------------------------
# Accounts / auth / admin / email
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class AuthSession:
    id: int
    session_token_hash: str
    user_uid: str
    session_type: str
    status: str
    created_at: datetime
    expires_at: datetime
    revoked_at: datetime | None
    last_seen_at: datetime | None
    ip_address: str | None
    user_agent: str | None

    def to_dict(self) -> dict[str, Any]:
        return serialize_dataclass(self)


@dataclass(slots=True)
class CreateAuthSessionCommand:
    session_token_hash: str
    user_uid: str
    session_type: str
    status: str
    expires_at: datetime
    ip_address: str | None
    user_agent: str | None


@dataclass(slots=True)
class Account:
    id: int
    user_uid: str
    username: str
    password_hash: str
    email: str | None
    email_verified: int
    status: int
    push_email_enabled: int
    push_min_value_amount: float | None
    activity_submission_permission: str
    pending_email: str | None
    pending_email_verified: int
    closed_at: datetime | None
    deleted_at: datetime | None
    created_at: datetime
    updated_at: datetime
    #: 用户所在省市（GB/T 2260 省 2 位 / 市 4 位）。未填为 None，匹配时放行并标 degraded
    province_code: str | None = None
    city_code: str | None = None

    def to_dict(self) -> dict[str, Any]:
        payload = serialize_dataclass(self)
        payload.pop("password_hash", None)
        payload["status_label"] = ACCOUNT_STATUS_LABELS[AccountStatus(self.status)]
        return payload


@dataclass(slots=True)
class CreateAccountCommand:
    user_uid: str
    username: str
    password_hash: str
    email: str | None
    email_verified: int
    status: int
    push_email_enabled: int
    push_min_value_amount: float | None
    pending_email: str | None
    pending_email_verified: int
    activity_submission_permission: str = "submit_only"


@dataclass(slots=True)
class UpdateAccountCommand:
    username: str | None = None
    password_hash: str | None = None
    email: str | None = None
    email_verified: int | None = None
    status: int | None = None
    push_email_enabled: int | None = None
    push_min_value_amount: float | None = None
    activity_submission_permission: str | None = None
    pending_email: str | None = None
    pending_email_verified: int | None = None
    closed_at: datetime | None = None
    deleted_at: datetime | None = None
    clear_pending_email: bool = False
    clear_closed_at: bool = False
    #: 所在省市；None = 本次不改，清空用 ``clear_region`` / ``clear_city``
    province_code: str | None = None
    city_code: str | None = None
    clear_region: bool = False
    clear_city: bool = False


@dataclass(slots=True)
class AccountStatusLog:
    id: int
    user_id: int
    from_status: int | None
    to_status: int
    reason_code: str
    operator_user_id: str | None
    created_at: datetime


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
    created_at: datetime
    updated_at: datetime

    def to_dict(self) -> dict[str, Any]:
        return serialize_dataclass(self)
