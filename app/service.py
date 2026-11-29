from __future__ import annotations

from datetime import datetime, timezone, timedelta
import base64
import hashlib
import hmac
import json
import os
import re
from typing import Any
import uuid

from .account_support import (
    EmailSender,
    VerificationCodeRecord,
    VerificationCodeStore,
    future_utc_iso,
    generate_verification_code,
    hash_verification_code,
)
from .activity_bridge import is_bridge_row, legacy_activity_to_row
from .activity_import import ImportResult, import_activity_rows as _import_activity_rows
from .activity_public import to_public_activity
from .activity_row import ActivityRowError
from .email_validation import EmailValidationError, validate_email_address
from .logging_config import get_logger, mask_email
from .models import (
    ACCOUNT_STATUS_LABELS,
    ACTIVITY_TYPE_LABELS,
    CARD_LEVEL_OPTIONS_BY_NETWORK,
    CARD_LEVEL_LABELS,
    CARD_NETWORK_LABELS,
    CARD_REQUEST_STATUSES,
    CARD_TYPE_LABELS,
    EVENT_TYPE_LABELS,
    URGENCY_LEVEL_LABELS,
    Account,
    AccountStatus,
    Activity,
    ActivityListQuery,
    ActivityListResult,
    ActivityMatch,
    ActivityMatchListResult,
    ActivityNotificationResult,
    CardProduct,
    CardProductListQuery,
    CardRequest,
    CreateActivityCommand,
    CreateCardProductCommand,
    CreateCardRequestCommand,
    CreateIssuerCommand,
    CreateUserCardCommand,
    Issuer,
    LifecycleStatus,
    PushDispatchResult,
    ReviewActivityCommand,
    UpdateAccountCommand,
    UpdateActivityCommand,
    UpdateUserCardCommand,
    UserCard,
    UserCardListQuery,
    UserCardListResult,
    VerificationStatus,
    activity_metadata,
    parse_datetime,
    to_beijing_text,
    to_iso,
    utc_now,
)
from .repository import (
    AccountRepository,
    ActivityRepository,
    CatalogRepository,
    UserCardRepository,
)
from .regions import RegionCodeError, validate_issue_region, validate_user_region

ACTIVITY_SUBMISSION_PERMISSIONS = {"submit_only", "direct_publish"}


class ActivityNotFoundError(Exception):
    pass


# 对外展示类接口统一用它，不区分“不存在”与“不可见”
PUBLIC_ACTIVITY_NOT_FOUND_MESSAGE = "activity not found"


class InvalidStateTransitionError(Exception):
    pass


class ValidationError(Exception):
    pass


class UserCardNotFoundError(Exception):
    pass


class AccountNotFoundError(Exception):
    pass


class DuplicateAccountError(Exception):
    pass


class RateLimitError(Exception):
    pass


class VerificationCodeError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class WebhookVerificationError(Exception):
    pass


class ActivityService:
    def __init__(
        self,
        repository: ActivityRepository,
        catalog_repository: CatalogRepository | None = None,
    ) -> None:
        self.repository = repository
        self.catalog_repository = catalog_repository
        self.logger = get_logger("bonusraders.activity")

    # ------------------------------------------------------------------
    # commands
    # ------------------------------------------------------------------

    def create_activity(self, payload: dict) -> Activity:
        values = self._activity_values(payload, existing=None)
        command = CreateActivityCommand(**values)
        activity = self.repository.create_activity(command)
        self.repository.set_activity_cards(activity.id, command.card_codes)
        return self.get_activity(activity.id)

    def submit_user_activity(self, user_id: str, payload: dict, *, account_service: "AccountService") -> Activity:
        account_service.assert_card_accessible(user_id)
        submitted = {
            **payload,
            "created_by": user_id,
            "submission_source": "user",
        }
        activity = self.create_activity(submitted)
        account = account_service.get_profile(user_id)
        if account.activity_submission_permission == "direct_publish":
            self.review_activity(
                activity.id,
                {"reviewed_by": user_id, "review_note": "trusted user direct publish", "is_valid": True},
            )
            return self.publish_activity(activity.id, user_id)
        return activity

    def metadata(self) -> dict:
        return activity_metadata()

    def get_activity(self, activity_id: int) -> Activity:
        activity = self.repository.get_activity(activity_id)
        if activity is None:
            raise ActivityNotFoundError(f"activity {activity_id} not found")
        return activity

    def get_visible_activity(self, activity_id: int) -> Activity:
        """只返回对外可见（已上线）的活动，供公开展示类接口使用。

        不可见与不存在必须返回**完全相同**的错误，否则调用方可以靠响应差异
        探测某个 id 是否存在、处于什么状态（即按 id 遍历）。因此这里不拼 id。
        投稿人自己查看待审稿件请走 `/api/user/activities`（按会话过滤的列表接口）。
        """

        activity = self.repository.get_activity(activity_id)
        if activity is None or activity.lifecycle_status != int(LifecycleStatus.ONLINE):
            raise ActivityNotFoundError(PUBLIC_ACTIVITY_NOT_FOUND_MESSAGE)
        return activity

    def update_activity(self, activity_id: int, payload: dict) -> Activity:
        existing = self.get_activity(activity_id)
        values = self._activity_values(payload, existing=existing)
        command = UpdateActivityCommand(**{key: values[key] for key in UpdateActivityCommand.__dataclass_fields__})
        updated = self.repository.update_activity(activity_id, command)
        if "card_codes" in payload or "card_product_code" in payload:
            self.repository.set_activity_cards(activity_id, values["card_codes"])
        return updated

    def list_activities(self, payload: dict) -> ActivityListResult:
        query = ActivityListQuery(
            keyword=payload.get("keyword"),
            activity_type=payload.get("activity_type"),
            issuer_bank_code=payload.get("issuer_bank_code"),
            event_type_code=payload.get("event_type_code"),
            lifecycle_status=self._coerce_optional_int(payload.get("lifecycle_status"), "lifecycle_status"),
            verification_status=self._coerce_optional_int(payload.get("verification_status"), "verification_status"),
            created_by=payload.get("created_by"),
            card_code=payload.get("card_code"),
            card_network_code=payload.get("card_network_code"),
            ends_before=parse_datetime(payload.get("ends_before")) if payload.get("ends_before") else None,
            page=self._coerce_positive_int(payload.get("page"), "page", default=1),
            page_size=self._coerce_positive_int(payload.get("page_size"), "page_size", default=20, upper_bound=100),
        )
        return self.repository.list_activities(query)

    # ------------------------------------------------------------------
    # 新 activity 表：公共页数据源 + 导入
    # ------------------------------------------------------------------

    #: 公共页读哪张表：auto（默认）/ activity / legacy。
    #: 两套 id 空间不同，只能整表选源，不能按 id 逐条回退。
    PUBLIC_SOURCE_ENV = "ACTIVITY_PUBLIC_SOURCE"

    def public_activity_source(self) -> str:
        configured = (os.getenv(self.PUBLIC_SOURCE_ENV, "auto") or "auto").strip().lower()
        if configured in {"activity", "legacy"}:
            return configured
        return "activity" if self.repository.count_activity_rows() else "legacy"

    def _issuer_country(self, issuer_code: str | None) -> str | None:
        if self.catalog_repository is None or not issuer_code:
            return None
        issuer = self.catalog_repository.get_issuer(issuer_code)
        return issuer.country_code if issuer is not None else None

    def _bridge_legacy_activity(self, activity: Activity, *, status: int) -> bool:
        """旧表上线/下架同步到新表。失败只记日志——审核流程不能被桥接拖垮。"""

        existing = self.repository.get_activity_row(activity.id, only_online=False)
        if existing is not None and not is_bridge_row(existing):
            self.logger.warning(
                "legacy activity bridge skipped: id already used by imported row",
                extra={
                    "event": "activity.bridge.conflict",
                    "activity_id": activity.id,
                    "status": status,
                },
            )
            return False
        row = legacy_activity_to_row(
            activity,
            issuer_country=self._issuer_country(activity.issuer_bank_code),
            status=status,
        )
        try:
            self.repository.upsert_activity_row(row)
        except Exception:  # noqa: BLE001 - 桥接是尽力而为，不能影响审核主流程
            self.logger.exception(
                "legacy activity bridge failed",
                extra={
                    "event": "activity.bridge.failed",
                    "activity_id": activity.id,
                    "status": status,
                },
            )
            return False
        self.logger.info(
            "legacy activity bridged",
            extra={
                "event": "activity.bridge.synced",
                "activity_id": activity.id,
                "status": status,
            },
        )
        return True

    def backfill_legacy_activity_rows(self, *, dry_run: bool = False) -> dict[str, int | bool]:
        """把旧表里已上线的活动一次性补进新表（切换数据源前必须跑）。"""

        activities = self.repository.list_online_activities()
        result: dict[str, int | bool] = {
            "total": len(activities),
            "synced": 0,
            "skipped": 0,
            "dry_run": dry_run,
        }
        for activity in activities:
            existing = self.repository.get_activity_row(activity.id, only_online=False)
            if existing is not None and not is_bridge_row(existing):
                result["skipped"] = int(result["skipped"]) + 1
                self.logger.warning(
                    "legacy backfill skipped: id already used by imported row",
                    extra={"event": "activity.bridge.conflict", "activity_id": activity.id},
                )
                continue
            if dry_run:
                result["synced"] = int(result["synced"]) + 1
                continue
            if self._bridge_legacy_activity(activity, status=1):
                result["synced"] = int(result["synced"]) + 1
            else:
                result["skipped"] = int(result["skipped"]) + 1
        self.logger.info("legacy activities backfilled", extra={"event": "activity.bridge.backfill", **result})
        return result

    def import_activity_rows(self, rows, *, dry_run: bool = False) -> ImportResult:
        """把线报行写进新 activity 表；不合格行落 activity_rejected（见 activity_import）。"""

        result = _import_activity_rows(self.repository, rows, dry_run=dry_run)
        self.logger.info(
            "activity rows imported",
            extra={
                "event": "activity.import.completed",
                "imported": result.imported,
                "rejected": len(result.rejected),
                "dry_run": result.dry_run,
            },
        )
        return result

    def find_public_activity_row(self, activity_id: int) -> dict | None:
        return self.repository.get_activity_row(activity_id)

    def serialize_activity_row(self, row: dict, *, audience: str) -> dict:
        try:
            return to_public_activity(row, audience=audience, issuer_names=self._issuer_names([row]))
        except ActivityRowError as exc:
            # 库里被手工改坏的行不能把详情页打成 500：与「不存在」返回同样的 404
            self.logger.warning(
                "activity row is malformed",
                extra={"event": "activity.row.malformed", "activity_id": row.get("id"), "error": str(exc)},
            )
            raise ActivityNotFoundError(PUBLIC_ACTIVITY_NOT_FOUND_MESSAGE) from exc

    def list_public_activity_rows(self, payload: dict) -> dict:
        page = self._coerce_positive_int(payload.get("page"), "page", default=1)
        page_size = self._coerce_positive_int(
            payload.get("page_size"), "page_size", default=20, upper_bound=100
        )
        rows, total = self.repository.list_activity_rows(
            keyword=payload.get("keyword"),
            bank=payload.get("issuer_bank_code"),
            network=payload.get("card_network_code"),
            limit=page_size,
            offset=(page - 1) * page_size,
        )
        names = self._issuer_names(rows)
        items = []
        for row in rows:
            try:
                items.append(to_public_activity(row, audience="public", issuer_names=names))
            except ActivityRowError as exc:
                # 坏行跳过而不是整页 500；详情页按同样的规则回 404
                self.logger.warning(
                    "activity row is malformed",
                    extra={
                        "event": "activity.row.malformed",
                        "activity_id": row.get("id"),
                        "error": str(exc),
                    },
                )
        return {"items": items, "total": total, "page": page, "page_size": page_size}

    def _issuer_names(self, rows) -> dict[str, str]:
        if self.catalog_repository is None:
            return {}
        codes = {
            str(bank).lower()
            for row in rows
            for bank in (row.get("banks") or [])
            if bank and str(bank).upper() != "ALL"
        }
        names: dict[str, str] = {}
        for code in codes:
            issuer = self.catalog_repository.get_issuer(code)
            if issuer is not None:
                names[code] = issuer.name
        return names

    def review_activity(self, activity_id: int, payload: dict) -> Activity:
        activity = self.get_activity(activity_id)
        reviewed_by = payload.get("reviewed_by") or "admin"
        review_note = payload.get("review_note")
        is_valid = bool(payload.get("is_valid"))
        now = utc_now()
        if is_valid:
            to_status = LifecycleStatus.READY
            verification = VerificationStatus.VALID
            reason_code = "review_valid"
        else:
            to_status = LifecycleStatus.INVALID
            verification = VerificationStatus.INVALID
            reason_code = "review_invalid"
        updated = self.repository.update_status(
            activity_id=activity_id,
            lifecycle_status=int(to_status),
            verification_status=int(verification),
            review_note=review_note,
            reviewed_by=reviewed_by,
            published_at=None,
            offline_at=None,
            deleted_at=None,
            updated_at=now,
        )
        self.repository.log_status_transition(
            activity_id,
            activity.lifecycle_status,
            updated.lifecycle_status,
            reason_code,
            review_note,
            reviewed_by,
            now,
        )
        return updated

    def is_user_submission(self, activity: Activity) -> bool:
        return activity.submission_source == "user"

    def publish_activity(self, activity_id: int, operator_user_id: str) -> Activity:
        activity = self.get_activity(activity_id)
        if activity.verification_status != int(VerificationStatus.VALID):
            raise InvalidStateTransitionError("activity must be verified as valid before publishing")
        if activity.lifecycle_status == int(LifecycleStatus.DELETED):
            raise InvalidStateTransitionError("deleted activity cannot be published")
        now = utc_now()
        updated = self.repository.update_status(
            activity_id=activity_id,
            lifecycle_status=int(LifecycleStatus.ONLINE),
            verification_status=None,
            review_note=activity.review_note,
            reviewed_by=activity.reviewed_by,
            published_at=now,
            offline_at=None,
            deleted_at=None,
            updated_at=now,
        )
        self.repository.log_status_transition(
            activity_id, activity.lifecycle_status, updated.lifecycle_status, "publish", None, operator_user_id, now
        )
        self._bridge_legacy_activity(updated, status=1)
        return updated

    def offline_activity(self, activity_id: int, operator_user_id: str, reason: str | None) -> Activity:
        activity = self.get_activity(activity_id)
        if activity.lifecycle_status != int(LifecycleStatus.ONLINE):
            raise InvalidStateTransitionError("only online activity can be taken offline")
        now = utc_now()
        updated = self.repository.update_status(
            activity_id=activity_id,
            lifecycle_status=int(LifecycleStatus.OFFLINE),
            verification_status=None,
            review_note=activity.review_note,
            reviewed_by=activity.reviewed_by,
            published_at=None,
            offline_at=now,
            deleted_at=None,
            updated_at=now,
        )
        self.repository.log_status_transition(
            activity_id, activity.lifecycle_status, updated.lifecycle_status, "offline", reason, operator_user_id, now
        )
        self._bridge_legacy_activity(updated, status=0)
        return updated

    def delete_activity(self, activity_id: int, operator_user_id: str, reason: str | None) -> Activity:
        activity = self.get_activity(activity_id)
        if activity.lifecycle_status == int(LifecycleStatus.DELETED):
            return activity
        now = utc_now()
        updated = self.repository.update_status(
            activity_id=activity_id,
            lifecycle_status=int(LifecycleStatus.DELETED),
            verification_status=None,
            review_note=activity.review_note,
            reviewed_by=activity.reviewed_by,
            published_at=None,
            offline_at=None,
            deleted_at=now,
            updated_at=now,
        )
        self.repository.log_status_transition(
            activity_id, activity.lifecycle_status, updated.lifecycle_status, "delete", reason, operator_user_id, now
        )
        self._bridge_legacy_activity(updated, status=0)
        return updated

    # ------------------------------------------------------------------
    # validation
    # ------------------------------------------------------------------

    def _activity_values(self, payload: dict, *, existing: Activity | None) -> dict[str, Any]:
        def pick(name: str, default: Any = None) -> Any:
            value = payload.get(name)
            if value is not None and value != "":
                return value
            if existing is not None:
                return getattr(existing, name)
            return default

        title = str(pick("title") or "").strip()
        if not title:
            raise ValidationError("title is required")

        activity_type = str(pick("activity_type") or "bank")
        if activity_type not in ACTIVITY_TYPE_LABELS:
            raise ValidationError("activity_type is not supported")
        event_type_code = pick("event_type_code")
        if not event_type_code or event_type_code not in EVENT_TYPE_LABELS:
            raise ValidationError("event_type_code is not supported")
        urgency_level_code = str(pick("urgency_level_code") or "normal")
        if urgency_level_code not in URGENCY_LEVEL_LABELS:
            raise ValidationError("urgency_level_code is not supported")

        issuer_bank_code = pick("issuer_bank_code")
        if not issuer_bank_code:
            raise ValidationError("issuer_bank_code is required")
        issuer_bank_name = pick("issuer_bank_name")
        if issuer_bank_name is None and self.catalog_repository is not None:
            issuer = self.catalog_repository.get_issuer(str(issuer_bank_code))
            issuer_bank_name = issuer.name if issuer is not None else None

        start_at = parse_datetime(pick("start_at"))
        end_at = parse_datetime(pick("end_at"))
        if start_at is None or end_at is None:
            raise ValidationError("start_at and end_at are required")
        if start_at >= end_at:
            raise ValidationError("start_at must be earlier than end_at")

        value_score = pick("value_score")
        if value_score is not None:
            value_score = self._coerce_optional_int(value_score, "value_score")
            if value_score is not None and not 1 <= value_score <= 5:
                raise ValidationError("value_score must be between 1 and 5")

        estimated_value_amount = self._coerce_optional_amount(pick("estimated_value_amount"), "estimated_value_amount")

        # 卡组织 / 卡种 / 等级限制和 card_products 用同一套 code 词表；只做展示与预筛，
        # 命中判定始终只看 card_codes 与用户持卡的交集。
        card_network_code = self._optional_code(pick("card_network_code"), "card_network_code", CARD_NETWORK_LABELS)
        card_type_restriction = self._optional_code(
            pick("card_type_restriction"), "card_type_restriction", CARD_TYPE_LABELS
        )
        card_level_requirement = self._optional_code(
            pick("card_level_requirement"), "card_level_requirement", CARD_LEVEL_LABELS
        )
        source_type = pick("source_type")
        if source_type is not None:
            source_type = str(source_type).strip() or None

        # `card_product_code` 是投稿表单的历史字段（单个 code，允许逗号分隔），
        # 和 `card_codes` 等价；两者都给时以 `card_codes` 为准。
        card_codes = payload.get("card_codes")
        if card_codes is None:
            card_codes = payload.get("card_product_code")
        if card_codes is None and existing is not None:
            card_codes = existing.card_codes
        card_codes = self._validate_card_codes(card_codes)

        claim_fields = self._build_claim_reminder_fields(payload, existing, start_at)

        return {
            "title": title,
            "summary": pick("summary"),
            "content": pick("content"),
            "source_url": pick("source_url"),
            "deep_link": pick("deep_link"),
            "landing_page_url": pick("landing_page_url"),
            "image_url": pick("image_url"),
            "image_asset_id": self._coerce_optional_int(pick("image_asset_id"), "image_asset_id"),
            "activity_type": activity_type,
            "event_type_code": str(event_type_code),
            "issuer_bank_code": str(issuer_bank_code),
            "issuer_bank_name": issuer_bank_name,
            "country_code": pick("country_code"),
            "region_code": pick("region_code"),
            "card_network_code": card_network_code,
            "card_type_restriction": card_type_restriction,
            "card_level_requirement": card_level_requirement,
            "source_type": source_type,
            "reward_detail": pick("reward_detail"),
            "estimated_value_amount": estimated_value_amount,
            "claim_reminder_enabled": claim_fields["claim_reminder_enabled"],
            "claim_delay_days": claim_fields["claim_delay_days"],
            "claim_release_time": claim_fields["claim_release_time"],
            "claim_notify_at": claim_fields["claim_notify_at"],
            "claim_starts_at": claim_fields["claim_starts_at"],
            "claim_note": claim_fields["claim_note"],
            "participation_condition": pick("participation_condition"),
            "participation_steps": pick("participation_steps"),
            "risk_tip": pick("risk_tip"),
            "value_score": value_score,
            "urgency_level_code": urgency_level_code,
            "tags": pick("tags"),
            "card_codes": card_codes,
            "submission_source": str(pick("submission_source") or "admin"),
            "start_at": start_at,
            "end_at": end_at,
            "created_by": str(pick("created_by") or "unknown"),
        }

    def _validate_card_codes(self, raw_values: Any) -> list[str]:
        if raw_values is None:
            raise ValidationError("card_codes is required")
        if isinstance(raw_values, str):
            raw_values = [item for item in re.split(r"[,\s]+", raw_values) if item]
        if not isinstance(raw_values, (list, tuple, set)):
            raise ValidationError("card_codes must be a list of card product codes")
        codes: list[str] = []
        for value in raw_values:
            code = str(value).strip()
            if not code:
                continue
            if code in codes:
                continue
            codes.append(code)
        if not codes:
            raise ValidationError("card_codes must contain at least one card product code")
        if self.catalog_repository is None:
            return codes
        known = {product.code for product in self.catalog_repository.list_card_products_by_codes(codes)}
        unknown = [code for code in codes if code not in known]
        if unknown:
            raise ValidationError(f"unknown card product codes: {', '.join(unknown)}")
        return codes

    def _build_claim_reminder_fields(
        self, payload: dict, existing: Activity | None, start_at: datetime | None
    ) -> dict[str, Any]:
        enabled = payload.get("claim_reminder_enabled", existing.claim_reminder_enabled if existing else 0)
        enabled_flag = self._coerce_bool_flag(enabled)
        if not enabled_flag:
            return {
                "claim_reminder_enabled": 0,
                "claim_delay_days": None,
                "claim_release_time": None,
                "claim_notify_at": None,
                "claim_starts_at": None,
                "claim_note": None,
            }
        delay_days = payload.get("claim_delay_days", existing.claim_delay_days if existing else None)
        if delay_days is None:
            raise ValidationError("claim_delay_days is required when claim_reminder_enabled is set")
        delay_days = self._coerce_positive_int(delay_days, "claim_delay_days", default=1, upper_bound=365)
        release_time = payload.get("claim_release_time", existing.claim_release_time if existing else None)
        if release_time is None:
            raise ValidationError("claim_release_time is required when claim_reminder_enabled is set")
        release_time = self._validate_claim_release_time(str(release_time))
        if start_at is None:
            raise ValidationError("start_at is required when claim_reminder_enabled is set")
        hour, minute = [int(part) for part in release_time.split(":", 1)]
        claim_starts_at = (start_at + timedelta(days=delay_days)).replace(
            hour=hour, minute=minute, second=0, microsecond=0
        )
        claim_notify_at = claim_starts_at - timedelta(minutes=5)
        claim_note = payload.get("claim_note", existing.claim_note if existing else None)
        return {
            "claim_reminder_enabled": 1,
            "claim_delay_days": delay_days,
            "claim_release_time": release_time,
            "claim_notify_at": claim_notify_at,
            "claim_starts_at": claim_starts_at,
            "claim_note": claim_note.strip() if isinstance(claim_note, str) and claim_note.strip() else None,
        }

    @staticmethod
    def _validate_claim_release_time(value: str) -> str:
        normalized = value.strip()
        if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", normalized):
            raise ValidationError("claim_release_time format is invalid")
        return normalized

    @staticmethod
    def _coerce_bool_flag(value: Any) -> bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, int):
            return value == 1
        if isinstance(value, str):
            return value.strip().lower() in {"1", "true", "yes", "on"}
        return False

    @staticmethod
    def _coerce_positive_int(raw_value: Any, field_name: str, *, default: int, upper_bound: int | None = None) -> int:
        if raw_value is None:
            value = default
        else:
            try:
                value = int(raw_value)
            except (TypeError, ValueError) as error:
                raise ValidationError(f"{field_name} must be an integer") from error
        if value <= 0:
            raise ValidationError(f"{field_name} must be positive")
        if upper_bound is not None and value > upper_bound:
            raise ValidationError(f"{field_name} must be less than or equal to {upper_bound}")
        return value

    @staticmethod
    def _coerce_optional_int(raw_value: Any, field_name: str) -> int | None:
        if raw_value is None or raw_value == "":
            return None
        try:
            return int(raw_value)
        except (TypeError, ValueError) as error:
            raise ValidationError(f"{field_name} must be an integer") from error

    @staticmethod
    def _coerce_optional_amount(raw_value: Any, field_name: str) -> float | None:
        if raw_value is None or raw_value == "":
            return None
        try:
            value = round(float(raw_value), 2)
        except (TypeError, ValueError) as error:
            raise ValidationError(f"{field_name} must be a number") from error
        if value < 0:
            raise ValidationError(f"{field_name} must be greater than or equal to 0")
        return value

    @staticmethod
    def _optional_code(raw_value: Any, field_name: str, vocabulary: dict[str, str]) -> str | None:
        """校验一个可选 code 必须在给定词表里（和 card_products 共用 code）。"""

        if raw_value is None:
            return None
        code = str(raw_value).strip()
        if not code:
            return None
        if code not in vocabulary:
            raise ValidationError(f"{field_name} is not supported")
        return code


class CardCatalogService:
    def __init__(self, repository: CatalogRepository) -> None:
        self.repository = repository
        self.logger = get_logger("bonusraders.catalog")

    def metadata(self) -> dict[str, Any]:
        return {
            "issuers": [issuer.to_dict() for issuer in self.repository.list_issuers()],
            "card_products": self.repository.list_card_products(
                CardProductListQuery(page=1, page_size=500)
            ).to_dict(),
            "networks": [{"code": code, "label": label} for code, label in CARD_NETWORK_LABELS.items()],
            "types": [{"code": code, "label": label} for code, label in CARD_TYPE_LABELS.items()],
            "levels_by_network": CARD_LEVEL_OPTIONS_BY_NETWORK,
        }

    def upsert_issuer(self, payload: dict) -> Issuer:
        code = self._required_text(payload.get("code"), "code")
        name = self._required_text(payload.get("name"), "name")
        return self.repository.upsert_issuer(
            CreateIssuerCommand(code=code, name=name, country_code=payload.get("country_code"))
        )

    def upsert_card_product(self, payload: dict) -> CardProduct:
        code = self._required_text(payload.get("code"), "code")
        display_name = self._required_text(payload.get("display_name"), "display_name")
        issuer_code = self._required_text(payload.get("issuer_code"), "issuer_code")
        if self.repository.get_issuer(issuer_code) is None:
            raise ValidationError(f"issuer {issuer_code} does not exist")
        network_code = payload.get("network_code")
        if network_code is not None:
            network_code = self._required_text(network_code, "network_code")
            if network_code not in CARD_NETWORK_LABELS:
                raise ValidationError("network_code is not supported")
        type_code = payload.get("type_code")
        if type_code is not None:
            type_code = self._required_text(type_code, "type_code")
            if type_code not in CARD_TYPE_LABELS:
                raise ValidationError("type_code is not supported")
        level_code = payload.get("level_code")
        if level_code is not None:
            level_code = self._required_text(level_code, "level_code")
            allowed = {item["code"] for item in CARD_LEVEL_OPTIONS_BY_NETWORK.get(network_code or "", [])}
            if level_code not in allowed:
                raise ValidationError(f"level_code {level_code} is not supported for network {network_code}")
        return self.repository.upsert_card_product(
            CreateCardProductCommand(
                code=code,
                display_name=display_name,
                issuer_code=issuer_code,
                network_code=network_code,
                level_code=level_code,
                type_code=type_code,
            )
        )

    def list_card_products(self, payload: dict) -> dict[str, Any]:
        query = CardProductListQuery(
            keyword=payload.get("keyword"),
            issuer_code=payload.get("issuer_code"),
            network_code=payload.get("network_code"),
            include_inactive=str(payload.get("include_inactive", "")).lower() in {"1", "true", "yes"},
            page=ActivityService._coerce_positive_int(payload.get("page"), "page", default=1),
            page_size=ActivityService._coerce_positive_int(payload.get("page_size"), "page_size", default=50, upper_bound=500),
        )
        return self.repository.list_card_products(query).to_dict()

    def create_card_request(self, user_id: str, payload: dict) -> CardRequest:
        if not user_id:
            raise ValidationError("user_id is required")
        input_text = self._required_text(payload.get("input_text"), "input_text")
        nickname = payload.get("nickname")
        nickname_text = str(nickname).strip() if nickname else None
        if nickname_text and len(nickname_text) > 64:
            raise ValidationError("nickname must be at most 64 characters")
        note = payload.get("note")
        return self.repository.create_card_request(
            CreateCardRequestCommand(
                user_id=user_id,
                input_text=input_text,
                nickname=nickname_text or None,
                note=str(note).strip() if note else None,
            )
        )

    def list_card_requests(self, payload: dict) -> dict[str, Any]:
        """待办队列：同产品 ≥3 人请求自动置顶（需求热度优先于提交时间）。"""

        status = payload.get("status") or "pending"
        if status not in CARD_REQUEST_STATUSES + ("all",):
            raise ValidationError("status is invalid")
        limit = ActivityService._coerce_positive_int(payload.get("limit"), "limit", default=50, upper_bound=200)
        # 多取一些再做热度统计，避免 limit 截断把第 3 条同类请求截掉
        items = self.repository.list_card_requests(
            status=None if status == "all" else status, limit=min(limit * 4, 200)
        )

        def group_key(item: CardRequest) -> str:
            return " ".join(item.input_text.strip().lower().split())

        # 按「不同用户」计数：同一个人重复提交不算需求热度
        requesters: dict[str, set[str]] = {}
        for item in items:
            if item.status == "pending":
                requesters.setdefault(group_key(item), set()).add(item.user_id)

        def request_count(item: CardRequest) -> int:
            return len(requesters.get(group_key(item), set()))

        def sort_key(item: CardRequest) -> tuple[int, int, int]:
            count = request_count(item)
            return (1 if count >= 3 else 0, count, item.id)

        items = sorted(items, key=sort_key, reverse=True)[:limit]
        return {
            "items": [
                {**item.to_dict(), "request_count": request_count(item), "pinned": request_count(item) >= 3}
                for item in items
            ],
            "total": len(items),
        }

    def review_card_request(self, request_id: int, payload: dict, reviewed_by: str | None) -> CardRequest:
        status = payload.get("status")
        if status not in ("accepted", "rejected"):
            raise ValidationError("status must be accepted or rejected")
        return self.repository.review_card_request(request_id, status, reviewed_by, utc_now())

    @staticmethod
    def _required_text(value: Any, field_name: str) -> str:
        text = str(value).strip() if value is not None else ""
        if not text:
            raise ValidationError(f"{field_name} is required")
        if len(text) > 128:
            raise ValidationError(f"{field_name} must be at most 128 characters")
        return text


class UserCardService:
    def __init__(
        self,
        repository: UserCardRepository,
        catalog_repository: CatalogRepository | None = None,
        activity_repository: ActivityRepository | None = None,
        account_service: "AccountService | None" = None,
    ) -> None:
        self.repository = repository
        self.catalog_repository = catalog_repository
        self.activity_repository = activity_repository
        self.account_service = account_service
        self.logger = get_logger("bonusraders.user_card")

    # ------------------------------------------------------------------
    # holdings
    # ------------------------------------------------------------------

    def create_user_card(self, payload: dict) -> UserCard:
        user_id = payload.get("user_id")
        if not user_id:
            raise ValidationError("user_id is required")
        self._assert_account_accessible(user_id)
        product_code = self._require_product_code(payload.get("product_code"), "product_code")
        existing = self.repository.get_user_card_by_product(user_id, product_code)
        if existing is not None:
            return existing
        card = self.repository.create_user_card(
            CreateUserCardCommand(
                user_id=user_id,
                product_code=product_code,
                nickname=self._nickname_text(payload.get("nickname")),
                issue_region=self._issue_region(payload.get("issue_region")),
            )
        )
        return card

    def get_user_card(self, card_id: int, user_id: str) -> UserCard:
        card = self.repository.get_user_card(card_id, user_id)
        if card is None:
            raise UserCardNotFoundError(f"user card {card_id} not found")
        return card

    def update_user_card(self, card_id: int, payload: dict) -> UserCard:
        """只允许改昵称与发卡地：卡模板、卡组织、等级一律来自目录，用户无权修改。"""

        user_id = payload.get("user_id")
        if not user_id:
            raise ValidationError("user_id is required")
        self.get_user_card(card_id, user_id)
        updated = self.repository.update_user_card(
            card_id,
            user_id,
            UpdateUserCardCommand(
                nickname=self._nickname_text(payload.get("nickname")) if "nickname" in payload else None,
                clear_nickname="nickname" in payload and not str(payload.get("nickname") or "").strip(),
                issue_region=(
                    self._issue_region(payload.get("issue_region")) if "issue_region" in payload else None
                ),
                clear_issue_region=(
                    "issue_region" in payload and not str(payload.get("issue_region") or "").strip()
                ),
            ),
        )
        if updated is None:
            raise UserCardNotFoundError(f"user card {card_id} not found")
        return updated

    def delete_user_card(self, card_id: int, user_id: str) -> UserCard:
        deleted = self.repository.delete_user_card(card_id, user_id, utc_now())
        if deleted is None:
            raise UserCardNotFoundError(f"user card {card_id} not found")
        return deleted

    def list_user_cards(self, payload: dict) -> UserCardListResult:
        user_id = payload.get("user_id")
        if not user_id:
            raise ValidationError("user_id is required")
        query = UserCardListQuery(
            user_id=user_id,
            issuer_code=payload.get("issuer_code"),
            network_code=payload.get("network_code"),
            type_code=payload.get("type_code"),
            page=ActivityService._coerce_positive_int(payload.get("page"), "page", default=1),
            page_size=ActivityService._coerce_positive_int(payload.get("page_size"), "page_size", default=20, upper_bound=100),
        )
        return self.repository.list_user_cards(query)

    def list_catalog(self, payload: dict) -> CardProductListResult:
        return UserCardService._catalog(self.catalog_repository).list_card_products(
            CardProductListQuery(
                keyword=payload.get("keyword"),
                issuer_code=payload.get("issuer_code"),
                network_code=payload.get("network_code"),
                page=ActivityService._coerce_positive_int(payload.get("page"), "page", default=1),
                page_size=ActivityService._coerce_positive_int(payload.get("page_size"), "page_size", default=50, upper_bound=500),
            )
        )

    # ------------------------------------------------------------------
    # matching
    # ------------------------------------------------------------------

    def list_matching_activities(self, payload: dict) -> ActivityMatchListResult:
        user_id = payload.get("user_id")
        if not user_id:
            raise ValidationError("user_id is required")
        self._assert_account_accessible(user_id)
        if self.activity_repository is None:
            raise ValidationError("activity repository is not configured")
        cards = self.repository.list_all_user_cards(user_id)
        if not cards:
            return ActivityMatchListResult(items=[], total=0, user_card_total=0)
        cards_by_code = {card.product_code: card for card in cards}
        activities = self.activity_repository.list_activities_for_card_codes(list(cards_by_code))
        items = [
            ActivityMatch(
                activity=activity,
                matched_cards=[cards_by_code[code] for code in activity.card_codes if code in cards_by_code],
            )
            for activity in activities
        ]
        return ActivityMatchListResult(items=items, total=len(items), user_card_total=len(cards))

    def send_activity_match_notification(self, payload: dict) -> ActivityNotificationResult:
        user_id = payload.get("user_id")
        if not user_id:
            raise ValidationError("user_id is required")
        if self.account_service is None:
            raise ValidationError("account service is not configured")
        account = self.account_service.get_profile(user_id)
        if account.push_email_enabled != 1:
            raise InvalidStateTransitionError("push email is disabled")
        matches = self.list_matching_activities({"user_id": user_id})
        if not matches.items:
            return ActivityNotificationResult(
                ok=True,
                message="no eligible activities to notify",
                sent=False,
                matched_total=0,
                recipient_email=account.email,
            )
        subject = f"Bonusraders 命中 {matches.total} 个可参与活动"
        text = self._build_activity_match_email_text(account.email, matches)
        self._send_email(account.email, "activity_match", subject, text)
        return ActivityNotificationResult(
            ok=True,
            message="activity match notification sent",
            sent=True,
            matched_total=matches.total,
            recipient_email=account.email,
        )

    def dispatch_push_notifications(
        self, activity_id: int | None = None, user_id: str | None = None
    ) -> PushDispatchResult:
        if self.account_service is None:
            raise ValidationError("account service is not configured")
        if self.activity_repository is None:
            raise ValidationError("activity repository is not configured")
        targets = self.activity_repository.list_push_targets(activity_id, user_id)
        dispatched = 0
        skipped = 0
        failed = 0
        for target in targets:
            target_user_id = target["user_id"]
            target_activity_id = target["activity_id"]
            try:
                account = self.account_service.get_profile(target_user_id)
                if account.push_email_enabled != 1:
                    skipped += 1
                    continue
                activity = self.activity_repository.get_activity(target_activity_id)
                if activity is None:
                    skipped += 1
                    continue
                cards = self.repository.list_all_user_cards(target_user_id)
                matched = [card for card in cards if card.product_code in activity.card_codes]
                if not matched:
                    skipped += 1
                    continue
                card_names = "、".join(card.alias or card.product_name or card.product_code for card in matched)
                reward = activity.reward_detail or activity.summary or "请进入活动页查看详情"
                subject = f"Bonusraders 新活动：{activity.title}"
                text = f"{account.email}，你持有的 {card_names} 命中了新活动：\n\n{activity.title}\n{reward}"
                email_log_id = self._send_email(account.email, "activity_push", subject, text)
                self.activity_repository.record_push_dispatch(
                    target_activity_id, target_user_id, email_log_id, utc_now()
                )
                dispatched += 1
            except Exception:
                failed += 1
        return PushDispatchResult(dispatched=dispatched, skipped=skipped, failed=failed)

    def dispatch_index_push_notifications(
        self, activity_id: int | None = None, user_id: str | None = None
    ) -> PushDispatchResult:
        """新表推送：用索引匹配算目标（卡 ∩ 地区 ∩ 发卡地 ∩ 等级 ∩ 名额）。

        与旧 ``dispatch_push_notifications`` 并行，写独立的
        ``activity_index_push_dispatches``，避免两套 id 空间在同一个去重表里撞号。
        幂等：已推送过的 (activity, user) 不会重复发信。
        """

        from .activity_matcher import MatchContext, get_engine
        from .activity_query import build_user_cards
        from .regions import user_region_candidates

        if self.account_service is None:
            raise ValidationError("account service is not configured")
        if self.activity_repository is None:
            raise ValidationError("activity repository is not configured")
        if self.catalog_repository is None:
            raise ValidationError("catalog repository is not configured")

        engine = get_engine()
        engine.reload_from_db_rows(self.activity_repository.load_activity_rows())

        users = self.activity_repository.list_push_users()
        if user_id is not None:
            users = [row for row in users if row["user_uid"] == user_id]

        dispatched = skipped = failed = 0
        for user in users:
            uid = user["user_uid"]
            try:
                cards = build_user_cards(
                    self.catalog_repository,
                    self.repository.list_all_user_cards(uid),
                    user_region_candidates(user.get("province_code"), user.get("city_code")),
                )
                if not cards:
                    skipped += 1
                    continue
                context = MatchContext(cards=cards, audience_tags=frozenset({"EXISTING"}))
                items = engine.match(context)
            except Exception:
                self.logger.exception(
                    "index push matching failed", extra={"event": "push.index.failed", "user_id": uid}
                )
                failed += 1
                continue

            already = self.activity_repository.list_index_push_dispatches(uid)
            min_value = float(user.get("push_min_value_amount") or 0)
            for item in items:
                target_id = item["activity_id"]
                if activity_id is not None and target_id != activity_id:
                    continue
                if target_id in already or float(item.get("monthly_value") or 0) < min_value:
                    skipped += 1
                    continue
                try:
                    card_names = "、".join(
                        card.get("card_name") or card.get("card_id") or "已录入卡"
                        for card in item.get("matched_cards", [])
                    ) or "你的卡"
                    subject = f"Bonusraders 新活动：{item['title']}"
                    text = self._build_index_push_text(user.get("email") or "", item, card_names)
                    email_log_id = self._send_email(user["email"], "activity_push", subject, text)
                    self.activity_repository.record_index_push_dispatch(
                        target_id, uid, email_log_id, utc_now()
                    )
                    already.add(target_id)
                    dispatched += 1
                except Exception:
                    self.logger.exception(
                        "index push email failed",
                        extra={
                            "event": "push.index.failed",
                            "user_id": uid,
                            "activity_id": target_id,
                        },
                    )
                    failed += 1

        self.logger.info(
            "index push dispatched",
            extra={
                "event": "push.index.completed",
                "dispatched": dispatched,
                "skipped": skipped,
                "failed": failed,
                "activity_id": activity_id,
                "user_id": user_id,
            },
        )
        return PushDispatchResult(dispatched=dispatched, skipped=skipped, failed=failed)

    @staticmethod
    def _build_index_push_text(recipient_email: str, item: dict[str, Any], card_names: str) -> str:
        base_url = (os.getenv("APP_BASE_URL") or "").rstrip("/")
        lines = [
            f"{recipient_email}，你持有的 {card_names} 命中了新活动：",
            "",
            str(item.get("title") or "活动"),
        ]
        if item.get("monthly_value"):
            lines.append(f"月化价值约 {item['monthly_value']} 元")
        end_time = item.get("end_time")
        if end_time:
            lines.append(
                f"截止：{to_beijing_text(datetime.fromtimestamp(int(end_time), tz=timezone.utc))}"
            )
        detail = str(item.get("detail") or "").strip()
        if detail:
            lines.append(detail)
        lines.append(f"详情：{base_url}/activities/{item['activity_id']}" if base_url else f"详情：/activities/{item['activity_id']}")
        return "\n".join(lines).strip()

    def dispatch_claim_reminders(
        self,
        *,
        current_time: datetime | None = None,
        activity_id: int | None = None,
        user_id: str | None = None,
    ) -> PushDispatchResult:
        if self.account_service is None:
            raise ValidationError("account service is not configured")
        if self.activity_repository is None:
            raise ValidationError("activity repository is not configured")
        now = current_time or utc_now()
        targets = self.activity_repository.list_claim_targets(now, activity_id, user_id)
        dispatched = 0
        skipped = 0
        failed = 0
        for target in targets:
            target_user_id = target["user_id"]
            target_activity_id = target["activity_id"]
            try:
                account = self.account_service.get_profile(target_user_id)
                if account.push_email_enabled != 1:
                    skipped += 1
                    continue
                activity = self.activity_repository.get_activity(target_activity_id)
                if activity is None or activity.claim_reminder_enabled != 1 or activity.claim_starts_at is None:
                    skipped += 1
                    continue
                cards = self.repository.list_all_user_cards(target_user_id)
                matched = [card for card in cards if card.product_code in activity.card_codes]
                if not matched:
                    skipped += 1
                    continue
                card_names = "、".join(card.alias or card.product_name or card.product_code for card in matched)
                note = activity.claim_note or activity.reward_detail or "请按时进入活动页领奖"
                subject = f"Bonusraders 领奖提醒：{activity.title}"
                text = (
                    f"{account.email}，你持有的 {card_names} 命中的活动即将开放领奖：\n\n"
                    f"{activity.title}\n领奖开始：{to_beijing_text(activity.claim_starts_at)}\n{note}"
                )
                email_log_id = self._send_email(account.email, "activity_claim_reminder", subject, text)
                self.activity_repository.record_claim_dispatch(
                    target_activity_id, target_user_id, email_log_id, utc_now()
                )
                dispatched += 1
            except Exception:
                failed += 1
        return PushDispatchResult(dispatched=dispatched, skipped=skipped, failed=failed)

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------

    def _assert_account_accessible(self, user_id: str | None) -> None:
        if self.account_service is None or not user_id:
            return
        self.account_service.assert_card_accessible(user_id)

    def _require_product_code(self, value: Any, field_name: str) -> str:
        code = str(value).strip() if value is not None else ""
        if not code:
            raise ValidationError(f"{field_name} is required")
        if self.catalog_repository is None:
            return code
        product = self.catalog_repository.get_card_product(code)
        if product is None or product.is_active != 1:
            raise ValidationError(
                f"card product {code} is not supported, submit a card request so operations can add it"
            )
        return code

    def _send_email(self, email: str, scene: str, subject: str, text: str) -> int | None:
        repository = self.account_service.repository
        email_log = repository.create_email_send_log(
            provider=self.account_service._email_provider_name(),
            scene=scene,
            recipient_email=email,
            recipient_email_masked=mask_email(email) or email,
            subject=subject,
            status="sending",
            resend_email_id=None,
            error_code=None,
            error_message=None,
            last_webhook_event=None,
            created_at=utc_now(),
        )
        try:
            send_result = self.account_service.email_sender.send_activity_match_notification(email, subject, text)
        except Exception as error:
            repository.update_email_send_log(
                email_log.id,
                status="failed",
                error_code=error.__class__.__name__,
                error_message=str(error),
                updated_at=utc_now(),
            )
            raise
        repository.update_email_send_log(
            email_log.id,
            status="sent",
            resend_email_id=send_result.external_message_id,
            updated_at=utc_now(),
        )
        return email_log.id

    @staticmethod
    def _build_activity_match_email_text(recipient_email: str, matches: ActivityMatchListResult) -> str:
        lines = [f"{recipient_email}，你有 {matches.total} 个活动匹配成功：", ""]
        for index, item in enumerate(matches.items, start=1):
            card_names = "、".join(
                card.alias or card.product_name or card.product_code for card in item.matched_cards
            )
            reward = item.activity.reward_detail or item.activity.summary or "请进入活动页查看详情"
            lines.append(f"{index}. {item.activity.title}")
            lines.append(f"   命中卡片：{card_names}")
            lines.append(f"   奖励：{reward}")
            lines.append(f"   截止：{to_beijing_text(item.activity.end_at)}")
            lines.append("")
        return "\n".join(lines).strip()

    @staticmethod
    def _catalog(repository: CatalogRepository | None) -> CatalogRepository:
        if repository is None:
            raise ValidationError("catalog repository is not configured")
        return repository

    @staticmethod
    def _nickname_text(value: Any) -> str | None:
        text = str(value).strip() if value is not None else ""
        if len(text) > 64:
            raise ValidationError("nickname must be at most 64 characters")
        return text or None

    @staticmethod
    def _issue_region(value: Any) -> str | None:
        """发卡地用户选填：空 = 不限制，写错必须是 400，而不是静默丢弃。"""

        try:
            return validate_issue_region(value)
        except RegionCodeError as exc:
            raise ValidationError(f"issue_region: {exc}") from None


class AccountService:
    email_bind_scene = "bind_email"

    def __init__(
        self,
        repository: AccountRepository,
        code_store: VerificationCodeStore,
        email_sender: EmailSender,
        code_generator=generate_verification_code,
    ) -> None:
        self.repository = repository
        self.code_store = code_store
        self.email_sender = email_sender
        self.code_generator = code_generator
        self.logger = get_logger("bonusraders.account")

    # ------------------------------------------------------------------
    # profile
    # ------------------------------------------------------------------

    def get_profile(self, user_uid: str) -> Account:
        return self._must_get_by_uid(user_uid)

    def list_accounts(self, keyword: str, limit: int = 20) -> list[Account]:
        return self.repository.list_accounts(keyword, limit)

    def update_activity_submission_permission(self, user_uid: str, permission: str) -> Account:
        normalized = permission.strip()
        if normalized not in ACTIVITY_SUBMISSION_PERMISSIONS:
            raise ValidationError("activity_submission_permission is invalid")
        account = self._must_get_by_uid(user_uid)
        if account.status == int(AccountStatus.DELETED):
            raise InvalidStateTransitionError("deleted account cannot be updated")
        return self.repository.update_account(
            user_uid,
            UpdateAccountCommand(activity_submission_permission=normalized),
        )

    # ------------------------------------------------------------------
    # optional email binding (verified by code)
    # ------------------------------------------------------------------

    def request_email_bind(self, user_uid: str, raw_email: str) -> Account:
        account = self._must_get_by_uid(user_uid)
        if account.status != int(AccountStatus.ACTIVE):
            raise InvalidStateTransitionError("only active account can bind an email")
        validated = validate_email_address(raw_email)
        if account.email_verified and account.email == validated.normalized_email:
            raise ValidationError("email is already bound")
        duplicated = self.repository.get_account_by_email(validated.normalized_email)
        if duplicated is not None and duplicated.user_uid != user_uid:
            raise DuplicateAccountError("该邮箱已被其他账户绑定")
        updated = self.repository.update_account(
            user_uid,
            UpdateAccountCommand(pending_email=validated.normalized_email, pending_email_verified=0),
        )
        self._send_code(validated.normalized_email, self.email_bind_scene)
        self.logger.info(
            "email bind requested",
            extra={
                "event": "account.email.bind_requested",
                "user_id": user_uid,
                "email_masked": mask_email(validated.normalized_email),
            },
        )
        return updated

    def confirm_email_bind(self, user_uid: str, raw_email: str, code: str) -> Account:
        account = self._must_get_by_uid(user_uid)
        validated = validate_email_address(raw_email)
        if account.pending_email != validated.normalized_email:
            raise ValidationError("pending_email does not match")
        self._verify_code(validated.normalized_email, self.email_bind_scene, code)
        updated = self.repository.update_account(
            user_uid,
            UpdateAccountCommand(
                email=validated.normalized_email,
                email_verified=1,
                pending_email_verified=1,
                push_email_enabled=1,
                clear_pending_email=True,
            ),
        )
        self.logger.info(
            "email bound",
            extra={
                "event": "account.email.bound",
                "user_id": user_uid,
                "email_masked": mask_email(updated.email),
            },
        )
        return updated

    # ------------------------------------------------------------------
    # push preferences
    # ------------------------------------------------------------------

    def update_push_preferences(
        self,
        user_uid: str,
        push_email_enabled: bool,
        push_min_value_amount: float | None = None,
    ) -> Account:
        account = self._must_get_by_uid(user_uid)
        normalized_min_value = self._coerce_optional_amount(push_min_value_amount, "push_min_value_amount")
        if push_email_enabled:
            if account.status != int(AccountStatus.ACTIVE):
                raise InvalidStateTransitionError("only active account can enable push")
            if not account.email or not account.email_verified:
                raise InvalidStateTransitionError("bind and verify an email before enabling push")
        updated = self.repository.update_account(
            user_uid,
            UpdateAccountCommand(
                push_email_enabled=1 if push_email_enabled else 0,
                push_min_value_amount=normalized_min_value,
            ),
        )
        self.logger.info(
            "push preference updated",
            extra={
                "event": "account.push_preference.updated",
                "user_id": user_uid,
                "email_masked": mask_email(account.email),
            },
        )
        return updated

    def update_region(
        self,
        user_uid: str,
        province_code: str | None,
        city_code: str | None,
    ) -> Account:
        """维护用户所在省市（整体替换）。两项都不填 = 清空，回到「放宽地区 + degraded」。"""

        self._must_get_by_uid(user_uid)
        try:
            province, city = validate_user_region(province_code, city_code)
        except RegionCodeError as exc:
            raise ValidationError(f"region: {exc}") from None
        if province is None and city is None:
            return self.repository.update_account(user_uid, UpdateAccountCommand(clear_region=True))
        return self.repository.update_account(
            user_uid,
            UpdateAccountCommand(province_code=province, city_code=city, clear_city=city is None),
        )

    @staticmethod
    def _coerce_optional_amount(raw_value, field_name: str) -> float | None:
        if raw_value is None or raw_value == "":
            return None
        try:
            value = round(float(raw_value), 2)
        except (TypeError, ValueError) as error:
            raise ValidationError(f"{field_name} must be a number") from error
        if value < 0:
            raise ValidationError(f"{field_name} must be greater than or equal to 0")
        return value

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------

    def assert_card_accessible(self, user_uid: str) -> None:
        account = self._must_get_by_uid(user_uid)
        if account.status != int(AccountStatus.ACTIVE):
            raise InvalidStateTransitionError(
                f"account is not active: {ACCOUNT_STATUS_LABELS[AccountStatus(account.status)]}"
            )

    # ------------------------------------------------------------------
    # verification codes (only used for optional email binding)
    # ------------------------------------------------------------------

    def _send_code(self, email: str, scene: str) -> None:
        existing = self.code_store.get_active_code(email, scene)
        now_dt = datetime.now(timezone.utc)
        if existing is not None and existing.last_sent_at:
            sent_at = datetime.fromisoformat(existing.last_sent_at)
            if (now_dt - sent_at).total_seconds() < 60:
                self.logger.warning(
                    "verification code rate limited",
                    extra={
                        "event": "verification.code.rate_limited",
                        "email_masked": mask_email(email),
                        "scene": scene,
                        "error_code": "EMAIL_SEND_RATE_LIMITED",
                    },
                )
                raise RateLimitError("验证码发送过于频繁，请稍后再试")
        code = self.code_generator()
        now = now_dt.isoformat(timespec="milliseconds")
        self.code_store.save_code(
            VerificationCodeRecord(
                email=email,
                scene=scene,
                code_hash=hash_verification_code(email, scene, code),
                expires_at=future_utc_iso(10),
                attempt_count=0,
                consumed_at=None,
                last_sent_at=now,
                locked_at=None,
            )
        )
        self.logger.info(
            "verification code generated",
            extra={
                "event": "verification.code.generated",
                "email_masked": mask_email(email),
                "scene": scene,
            },
        )
        email_log = self.repository.create_email_send_log(
            provider=self._email_provider_name(),
            scene=scene,
            recipient_email=email,
            recipient_email_masked=mask_email(email) or email,
            subject=self._subject_for_scene(scene),
            status="sending",
            resend_email_id=None,
            error_code=None,
            error_message=None,
            last_webhook_event=None,
            created_at=utc_now(),
        )
        try:
            send_result = self.email_sender.send_verification_code(email, scene, code)
        except Exception as error:
            self.repository.update_email_send_log(
                email_log.id,
                status="failed",
                error_code=error.__class__.__name__,
                error_message=str(error),
                updated_at=utc_now(),
            )
            raise
        self.repository.update_email_send_log(
            email_log.id,
            status="sent",
            resend_email_id=send_result.external_message_id,
            updated_at=utc_now(),
        )

    def _verify_code(self, email: str, scene: str, code: str) -> None:
        record = self.code_store.get_active_code(email, scene)
        if record is None:
            self.logger.warning(
                "verification code expired",
                extra={
                    "event": "verification.code.expired",
                    "email_masked": mask_email(email),
                    "scene": scene,
                    "error_code": "EMAIL_CODE_EXPIRED",
                },
            )
            raise VerificationCodeError("EMAIL_CODE_EXPIRED", "验证码已过期，请重新获取")
        if record.consumed_at is not None:
            self.logger.warning(
                "verification code invalid",
                extra={
                    "event": "verification.code.invalid",
                    "email_masked": mask_email(email),
                    "scene": scene,
                    "error_code": "EMAIL_CODE_INVALID",
                },
            )
            raise VerificationCodeError("EMAIL_CODE_INVALID", "验证码不正确")
        if record.locked_at is not None:
            self.logger.warning(
                "verification code locked",
                extra={
                    "event": "verification.code.locked",
                    "email_masked": mask_email(email),
                    "scene": scene,
                    "error_code": "EMAIL_CODE_LOCKED",
                },
            )
            raise VerificationCodeError("EMAIL_CODE_LOCKED", "验证码已失效，请重新获取")
        if datetime.fromisoformat(record.expires_at) < datetime.now(timezone.utc):
            self.logger.warning(
                "verification code expired",
                extra={
                    "event": "verification.code.expired",
                    "email_masked": mask_email(email),
                    "scene": scene,
                    "error_code": "EMAIL_CODE_EXPIRED",
                },
            )
            raise VerificationCodeError("EMAIL_CODE_EXPIRED", "验证码已过期，请重新获取")
        expected_hash = hash_verification_code(email, scene, code)
        if expected_hash != record.code_hash:
            attempts = self.code_store.increment_attempts(
                email,
                scene,
                locked_at=to_iso(utc_now()) if record.attempt_count + 1 >= 5 else None,
            )
            if attempts >= 5:
                self.logger.warning(
                    "verification code locked",
                    extra={
                        "event": "verification.code.locked",
                        "email_masked": mask_email(email),
                        "scene": scene,
                        "error_code": "EMAIL_CODE_LOCKED",
                    },
                )
                raise VerificationCodeError("EMAIL_CODE_LOCKED", "验证码已失效，请重新获取")
            self.logger.warning(
                "verification code invalid",
                extra={
                    "event": "verification.code.invalid",
                    "email_masked": mask_email(email),
                    "scene": scene,
                    "error_code": "EMAIL_CODE_INVALID",
                },
            )
            raise VerificationCodeError("EMAIL_CODE_INVALID", "验证码不正确")
        self.code_store.mark_consumed(email, scene, to_iso(utc_now()))
        self.logger.info(
            "verification code consumed",
            extra={
                "event": "verification.code.consumed",
                "email_masked": mask_email(email),
                "scene": scene,
            },
        )

    def _must_get_by_uid(self, user_uid: str) -> Account:
        account = self.repository.get_account_by_user_uid(user_uid)
        if account is None or account.status == int(AccountStatus.DELETED):
            raise AccountNotFoundError("account not found")
        return account

    def _email_provider_name(self) -> str:
        provider = self.email_sender.__class__.__name__.lower()
        if "resend" in provider:
            return "resend"
        if "fake" in provider:
            return "fake"
        return provider

    @staticmethod
    def _subject_for_scene(scene: str) -> str:
        if scene == AccountService.email_bind_scene:
            return "Bonusraders 邮箱绑定验证码"
        return "Bonusraders 验证码"


class ResendWebhookService:
    def __init__(
        self,
        repository: AccountRepository,
        webhook_secret: str | None,
        tolerance_seconds: int = 300,
    ) -> None:
        self.repository = repository
        self.webhook_secret = webhook_secret
        self.tolerance_seconds = tolerance_seconds
        self.logger = get_logger("bonusraders.webhook")

    def process_event(self, raw_payload: str, headers: dict[str, str]) -> dict[str, bool]:
        if not self.webhook_secret:
            raise ValidationError("resend webhook secret is not configured")
        event = self._verify_webhook(raw_payload, headers)
        svix_id = headers.get("svix-id") or ""
        svix_timestamp = headers.get("svix-timestamp") or ""
        event_type = str(event.get("type") or "unknown")
        data = event.get("data") or {}
        resend_email_id = data.get("email_id") if isinstance(data, dict) else None
        inserted = self.repository.save_resend_webhook_event(
            svix_id=svix_id,
            svix_timestamp=svix_timestamp,
            event_type=event_type,
            resend_email_id=resend_email_id,
            payload=raw_payload,
            received_at=utc_now(),
        )
        if resend_email_id:
            email_log = self.repository.get_email_send_log_by_resend_email_id(resend_email_id)
            if email_log is not None:
                self.repository.update_email_send_log(
                    email_log.id,
                    status=self._status_for_event_type(event_type, email_log.status),
                    last_webhook_event=event_type,
                    updated_at=utc_now(),
                )
        self.logger.info(
            "resend webhook received",
            extra={
                "event": "email.webhook.received",
                "provider": "resend",
                "svix_id": svix_id,
                "webhook_type": event_type,
                "resend_email_id": resend_email_id,
            },
        )
        self.logger.info(
            "resend webhook processed",
            extra={
                "event": self._event_name_for_type(event_type),
                "provider": "resend",
                "svix_id": svix_id,
                "webhook_type": event_type,
                "resend_email_id": resend_email_id,
            },
        )
        return {"received": True, "duplicate": not inserted}

    def _verify_webhook(self, raw_payload: str, headers: dict[str, str]) -> dict:
        msg_id = headers.get("svix-id")
        timestamp = headers.get("svix-timestamp")
        signature_header = headers.get("svix-signature")
        if not msg_id or not timestamp or not signature_header:
            raise WebhookVerificationError("missing svix headers")
        try:
            timestamp_int = int(timestamp)
        except ValueError as error:
            raise WebhookVerificationError("invalid svix timestamp") from error
        now = int(datetime.now(timezone.utc).timestamp())
        if abs(now - timestamp_int) > self.tolerance_seconds:
            raise WebhookVerificationError("webhook timestamp is outside tolerance window")
        expected_signature = self._build_signature(msg_id, timestamp, raw_payload)
        candidates = []
        for fragment in signature_header.split(" "):
            if "," not in fragment:
                continue
            version, _, signature = fragment.partition(",")
            if version == "v1":
                candidates.append(signature)
        if not any(hmac.compare_digest(expected_signature, candidate) for candidate in candidates):
            raise WebhookVerificationError("invalid webhook signature")
        try:
            return json.loads(raw_payload)
        except json.JSONDecodeError as error:
            raise WebhookVerificationError("invalid webhook payload") from error

    def _build_signature(self, msg_id: str, timestamp: str, raw_payload: str) -> str:
        secret = self.webhook_secret.removeprefix("whsec_")
        secret_bytes = base64.b64decode(secret)
        signed_content = f"{msg_id}.{timestamp}.{raw_payload}".encode("utf-8")
        digest = hmac.new(secret_bytes, signed_content, hashlib.sha256).digest()
        return base64.b64encode(digest).decode("utf-8")

    @staticmethod
    def _event_name_for_type(event_type: str) -> str:
        event_map = {
            "email.delivered": "email.webhook.delivered",
            "email.bounced": "email.webhook.bounced",
            "email.failed": "email.webhook.failed",
            "email.complained": "email.webhook.complained",
            "email.sent": "email.webhook.sent",
            "email.delivery_delayed": "email.webhook.delivery_delayed",
        }
        return event_map.get(event_type, "email.webhook.received")

    @staticmethod
    def _status_for_event_type(event_type: str, current_status: str) -> str:
        if event_type == "email.sent":
            return "sent"
        if event_type == "email.delivered":
            return "delivered"
        if event_type == "email.delivery_delayed":
            return "delivery_delayed"
        if event_type == "email.bounced":
            return "bounced"
        if event_type == "email.failed":
            return "failed"
        if event_type == "email.complained":
            return "complained"
        if event_type == "email.suppressed":
            return "suppressed"
        return current_status


