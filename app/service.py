from __future__ import annotations

from dataclasses import fields
from datetime import datetime, timedelta, timezone
import base64
import hashlib
import hmac
import json
import re
from collections import defaultdict
from typing import Any
import uuid

from .account_support import EmailSender, VerificationCodeRecord, VerificationCodeStore, future_utc_iso, generate_verification_code, hash_verification_code
from .email_validation import EmailValidationError, validate_email_address
from .logging_config import get_logger, mask_email
from .models import (
    ACCOUNT_STATUS_LABELS,
    ACTIVITY_TYPE_LABELS,
    EVENT_TYPE_LABELS,
    ActivityMatch,
    ActivityMatchListResult,
    ActivityNotificationResult,
    PushDispatchResult,
    Account,
    AccountStatus,
    CARD_LEVEL_LABELS,
    CARD_TYPE_LABELS,
    URGENCY_LEVEL_LABELS,
    Activity,
    ActivityListQuery,
    ActivityListResult,
    CreateAccountCommand,
    CreateActivityCommand,
    LifecycleStatus,
    ReviewActivityCommand,
    UpdateAccountCommand,
    UpdateActivityCommand,
    CreateUserCardCommand,
    UpdateUserCardCommand,
    UserCard,
    UserCardListQuery,
    UserCardListResult,
    VerificationStatus,
    activity_metadata,
    utc_now,
)

ACTIVITY_SUBMISSION_PERMISSIONS = {"submit_only", "direct_publish"}
from .repository import AccountRepository, ActivityRepository, UserCardRepository
from .user_card_catalog import (
    get_user_card_bank_label,
    get_user_card_level_label,
    get_user_card_network_label,
    get_user_card_product_label,
    is_supported_user_card_level_for_network,
    normalize_user_card_bank_code,
    normalize_user_card_network_code,
    normalize_user_card_product_code,
    user_card_metadata,
)


class ActivityNotFoundError(Exception):
    pass


class InvalidStateTransitionError(Exception):
    pass


class ValidationError(Exception):
    pass


class UserCardNotFoundError(Exception):
    pass


class DuplicateUserCardError(Exception):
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
    def __init__(self, repository: ActivityRepository) -> None:
        self.repository = repository

    def create_activity(self, payload: dict) -> Activity:
        required_fields = {
            "title",
            "event_type_code",
            "issuer_bank_code",
            "card_network_code",
            "start_at",
            "end_at",
            "created_by",
        }
        missing = sorted(field_name for field_name in required_fields if not payload.get(field_name))
        if missing:
            raise ValidationError(f"missing required fields: {', '.join(missing)}")
        normalized_payload = {
            "activity_type": "bank",
            "urgency_level_code": "normal",
            "card_level_requirement": None,
            "card_type_restriction": None,
            **payload,
        }
        normalized_payload = self._normalize_card_dimension_inputs(normalized_payload)
        normalized_payload.update(self._build_activity_canonical_fields(normalized_payload))
        self._validate_activity_payload(normalized_payload)
        command = CreateActivityCommand(**self._pick_fields(CreateActivityCommand, normalized_payload))
        activity = self.repository.create_activity(command)
        if hasattr(self.repository, "rebuild_activity_recall_keys"):
            self.repository.rebuild_activity_recall_keys(activity.id)
        self.repository.log_status_transition(
            activity.id,
            None,
            activity.lifecycle_status,
            "create",
            "activity created and pending review",
            activity.created_by,
            activity.created_at,
        )
        return activity

    def submit_user_activity(self, user_id: str, payload: dict, *, account_service: AccountService) -> Activity:
        account_service.assert_card_accessible(user_id)
        submitted_payload = {
            **payload,
            "created_by": user_id,
            "submission_source": "user",
        }
        activity = self.create_activity(submitted_payload)
        account = account_service.get_profile(user_id)
        if account.activity_submission_permission == "direct_publish":
            self.review_activity(
                activity.id,
                {
                    "reviewed_by": user_id,
                    "review_note": "trusted user direct publish",
                    "is_valid": True,
                },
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

    def update_activity(self, activity_id: int, payload: dict) -> Activity:
        existing = self.get_activity(activity_id)
        normalized_payload = self._normalize_card_dimension_inputs(payload, existing)
        normalized_payload = {**normalized_payload, **self._build_activity_canonical_fields(normalized_payload, existing)}
        self._validate_activity_payload(normalized_payload, existing)
        command = UpdateActivityCommand(**self._pick_fields(UpdateActivityCommand, normalized_payload))
        updated = self.repository.update_activity(activity_id, command)
        if hasattr(self.repository, "rebuild_activity_recall_keys"):
            self.repository.rebuild_activity_recall_keys(updated.id)
        return updated

    def list_activities(self, payload: dict) -> ActivityListResult:
        query = ActivityListQuery(
            keyword=payload.get("keyword"),
            activity_type=payload.get("activity_type"),
            issuer_bank_code=payload.get("issuer_bank_code"),
            card_network_code=payload.get("card_network_code"),
            event_type_code=payload.get("event_type_code"),
            lifecycle_status=self._coerce_optional_int(payload.get("lifecycle_status"), "lifecycle_status"),
            verification_status=self._coerce_optional_int(payload.get("verification_status"), "verification_status"),
            created_by=payload.get("created_by"),
            page=self._coerce_positive_int(payload.get("page"), "page", default=1),
            page_size=self._coerce_positive_int(payload.get("page_size"), "page_size", default=20, upper_bound=100),
        )
        return self.repository.list_activities(query)

    def review_activity(self, activity_id: int, payload: dict) -> Activity:
        activity = self.get_activity(activity_id)
        command = ReviewActivityCommand(**self._pick_fields(ReviewActivityCommand, payload))
        now = utc_now()
        if command.is_valid:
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
            review_note=command.review_note,
            reviewed_by=command.reviewed_by,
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
            command.review_note,
            command.reviewed_by,
            now,
        )
        return updated

    def is_user_submission(self, activity: Activity) -> bool:
        if not activity.raw_data:
            return False
        try:
            payload = json.loads(activity.raw_data)
        except json.JSONDecodeError:
            return False
        return payload.get("submission_source") == "user"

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
            activity_id,
            activity.lifecycle_status,
            updated.lifecycle_status,
            "publish",
            "activity is online",
            operator_user_id,
            now,
        )
        return updated

    def offline_activity(self, activity_id: int, operator_user_id: str, reason: str | None) -> Activity:
        activity = self.get_activity(activity_id)
        if activity.lifecycle_status == int(LifecycleStatus.DELETED):
            raise InvalidStateTransitionError("deleted activity cannot be offlined")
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
            activity_id,
            activity.lifecycle_status,
            updated.lifecycle_status,
            "offline",
            reason,
            operator_user_id,
            now,
        )
        return updated

    def delete_activity(self, activity_id: int, operator_user_id: str, reason: str | None) -> Activity:
        activity = self.get_activity(activity_id)
        now = utc_now()
        updated = self.repository.update_status(
            activity_id=activity_id,
            lifecycle_status=int(LifecycleStatus.DELETED),
            verification_status=None,
            review_note=activity.review_note,
            reviewed_by=activity.reviewed_by,
            published_at=None,
            offline_at=activity.offline_at,
            deleted_at=now,
            updated_at=now,
        )
        self.repository.log_status_transition(
            activity_id,
            activity.lifecycle_status,
            updated.lifecycle_status,
            "delete",
            reason,
            operator_user_id,
            now,
        )
        return updated

    @staticmethod
    def _pick_fields(model_type, payload: dict) -> dict:
        allowed_fields = {field.name for field in fields(model_type)}
        return {name: payload.get(name) for name in allowed_fields}

    def _build_activity_canonical_fields(self, payload: dict, existing: Activity | None = None) -> dict:
        issuer_entity = payload.get("issuer_bank_code", existing.issuer_bank_code if existing else None)
        card_network = payload.get("card_network_code", existing.card_network_code if existing else None)
        card_product = payload.get("card_product_code", existing.card_product_code if existing else None)
        card_type_constraint = self._normalize_activity_optional_code(
            payload.get("card_type_restriction", existing.card_type_restriction if existing else None)
        )
        card_level_min = self._normalize_activity_optional_code(
            payload.get("card_level_requirement", existing.card_level_requirement if existing else None)
        )
        raw_data_payload = {
            **(json.loads(existing.raw_data) if existing and existing.raw_data else {}),
            **payload,
        }
        issuer_bank_name = payload.get("issuer_bank_name") or self._catalog_label("issuer", issuer_entity, get_user_card_bank_label)
        card_network_name = payload.get("card_network_name") or self._catalog_label("network", card_network, get_user_card_network_label)
        card_product_name = payload.get("card_product_name") or self._catalog_label("product", card_product, get_user_card_product_label)
        card_level_requirement = card_level_min
        claim_fields = self._build_claim_reminder_fields(payload, existing)
        return {
            "issuer_bank_name": issuer_bank_name,
            "card_network_name": card_network_name,
            "card_product_name": card_product_name,
            "card_level_requirement_label": get_user_card_level_label(card_network, card_level_requirement),
            "raw_data": json.dumps(raw_data_payload, ensure_ascii=False, sort_keys=True),
            "issuer_entity": issuer_entity,
            "issuer_group": self._derive_issuer_group(issuer_entity),
            "card_network": card_network,
            "card_product": card_product,
            "card_type_constraint": card_type_constraint,
            "card_level_min": card_level_min,
            "normalization_status": "normalized",
            "normalization_confidence": 1.0,
            "normalization_version": "v1",
            "normalized_at": utc_now(),
            **claim_fields,
        }

    def _normalize_card_dimension_inputs(self, payload: dict, existing: Activity | None = None) -> dict:
        normalized = dict(payload)
        if "issuer_bank_code" in normalized or existing is None:
            normalized["issuer_bank_code"] = self._normalize_catalog_value(
                "issuer",
                normalized.get("issuer_bank_code", existing.issuer_bank_code if existing else None),
                normalize_user_card_bank_code,
            )
        if "card_network_code" in normalized or existing is None:
            normalized["card_network_code"] = self._normalize_catalog_value(
                "network",
                normalized.get("card_network_code", existing.card_network_code if existing else None),
                normalize_user_card_network_code,
            )
        if "card_product_code" in normalized or existing is None:
            normalized["card_product_code"] = self._normalize_catalog_value(
                "product",
                normalized.get("card_product_code", existing.card_product_code if existing else None),
                normalize_user_card_product_code,
            )
        return normalized

    def _normalize_catalog_value(self, target_type: str, value: str | None, fallback) -> str | None:
        if hasattr(self.repository, "normalize_card_catalog_value"):
            normalized = self.repository.normalize_card_catalog_value(target_type, value)
        else:
            normalized = value.strip() if isinstance(value, str) else value
        self._record_catalog_candidate_if_unknown(target_type, value, normalized, source="activity")
        return normalized

    def _record_catalog_candidate_if_unknown(
        self,
        target_type: str,
        original_value: str | None,
        normalized_value: str | None,
        *,
        source: str,
    ) -> None:
        if not original_value or not original_value.strip() or not normalized_value:
            return
        if not hasattr(self.repository, "is_card_catalog_value_known") or not hasattr(self.repository, "record_card_catalog_candidate"):
            return
        if self.repository.is_card_catalog_value_known(target_type, normalized_value):
            return
        self.repository.record_card_catalog_candidate(target_type, original_value, source=source)

    def _catalog_label(self, target_type: str, code: str | None, fallback) -> str | None:
        if code is None:
            return None
        if hasattr(self.repository, "list_card_catalog_metadata"):
            metadata = self.repository.list_card_catalog_metadata()
            collection_name = {"issuer": "banks", "network": "networks", "product": "products"}[target_type]
            for item in metadata.get(collection_name, []):
                if item.get("code") == code:
                    return item.get("label")
        return code

    @staticmethod
    def _derive_issuer_group(issuer_entity: str | None) -> str | None:
        if not issuer_entity:
            return None
        return issuer_entity.split("_", 1)[0].lower()

    def _validate_activity_payload(self, payload: dict, existing: Activity | None = None) -> None:
        start_at = payload.get("start_at", existing.start_at if existing else None)
        end_at = payload.get("end_at", existing.end_at if existing else None)
        if start_at and end_at and start_at >= end_at:
            raise ValidationError("start_at must be earlier than end_at")
        activity_type = payload.get("activity_type", existing.activity_type if existing else "bank")
        if activity_type and activity_type not in ACTIVITY_TYPE_LABELS:
            raise ValidationError("activity_type is not supported")
        event_type_code = payload.get("event_type_code", existing.event_type_code if existing else None)
        if event_type_code and event_type_code not in EVENT_TYPE_LABELS:
            raise ValidationError("event_type_code is not supported")
        urgency_level_code = payload.get("urgency_level_code", existing.urgency_level_code if existing else None)
        if urgency_level_code and urgency_level_code not in URGENCY_LEVEL_LABELS:
            raise ValidationError("urgency_level_code is not supported")
        card_level_requirement = self._normalize_activity_optional_code(
            payload.get("card_level_requirement", existing.card_level_requirement if existing else None)
        )
        if card_level_requirement and card_level_requirement not in CARD_LEVEL_LABELS:
            raise ValidationError("card_level_requirement is not supported")
        card_type_restriction = self._normalize_activity_optional_code(
            payload.get("card_type_restriction", existing.card_type_restriction if existing else None)
        )
        if card_type_restriction and card_type_restriction not in CARD_TYPE_LABELS:
            raise ValidationError("card_type_restriction is not supported")
        estimated_value_amount = payload.get(
            "estimated_value_amount",
            existing.estimated_value_amount if existing else None,
        )
        self._coerce_optional_amount(estimated_value_amount, "estimated_value_amount")
        for field_name in ("value_score",):
            raw_value = payload.get(field_name)
            if raw_value is None:
                continue
            try:
                value = int(raw_value)
            except (TypeError, ValueError) as error:
                raise ValidationError(f"{field_name} must be an integer") from error
            if not 1 <= value <= 5:
                raise ValidationError(f"{field_name} must be between 1 and 5")
        self._validate_claim_reminder_payload(payload, existing)

    def _build_claim_reminder_fields(self, payload: dict, existing: Activity | None = None) -> dict:
        enabled = payload.get(
            "claim_reminder_enabled",
            existing.claim_reminder_enabled if existing else 0,
        )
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
        start_at = payload.get("start_at", existing.start_at if existing else None)
        delay_days = self._coerce_positive_int(
            payload.get("claim_delay_days", existing.claim_delay_days if existing else None),
            "claim_delay_days",
            default=None,
            upper_bound=365,
        )
        release_time = payload.get("claim_release_time", existing.claim_release_time if existing else None)
        if release_time is None:
            raise ValidationError("claim_release_time is required when claim_reminder_enabled is set")
        release_time = self._validate_claim_release_time(str(release_time))
        claim_starts_at = self._compute_claim_starts_at(start_at, delay_days, release_time)
        claim_notify_at = (datetime.fromisoformat(claim_starts_at) - timedelta(minutes=5)).isoformat(timespec="minutes")
        claim_note = payload.get("claim_note", existing.claim_note if existing else None)
        return {
            "claim_reminder_enabled": 1,
            "claim_delay_days": delay_days,
            "claim_release_time": release_time,
            "claim_notify_at": claim_notify_at,
            "claim_starts_at": claim_starts_at,
            "claim_note": claim_note.strip() if isinstance(claim_note, str) and claim_note.strip() else None,
        }

    def _validate_claim_reminder_payload(self, payload: dict, existing: Activity | None = None) -> None:
        enabled = payload.get("claim_reminder_enabled", existing.claim_reminder_enabled if existing else 0)
        if not self._coerce_bool_flag(enabled):
            return
        delay_days = payload.get("claim_delay_days", existing.claim_delay_days if existing else None)
        if delay_days is None:
            raise ValidationError("claim_delay_days is required when claim_reminder_enabled is set")
        self._coerce_positive_int(delay_days, "claim_delay_days", default=None, upper_bound=365)
        release_time = payload.get("claim_release_time", existing.claim_release_time if existing else None)
        if release_time is None:
            raise ValidationError("claim_release_time is required when claim_reminder_enabled is set")
        self._validate_claim_release_time(str(release_time))

    @staticmethod
    def _validate_claim_release_time(value: str) -> str:
        normalized = value.strip()
        if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", normalized):
            raise ValidationError("claim_release_time format is invalid")
        return normalized

    @staticmethod
    def _compute_claim_starts_at(start_at: str | None, delay_days: int | None, release_time: str) -> str:
        if start_at is None:
            raise ValidationError("start_at is required when claim_reminder_enabled is set")
        if delay_days is None:
            raise ValidationError("claim_delay_days is required when claim_reminder_enabled is set")
        base = datetime.fromisoformat(start_at)
        hour, minute = [int(part) for part in release_time.split(":", 1)]
        claim_dt = (base + timedelta(days=delay_days)).replace(hour=hour, minute=minute, second=0, microsecond=0)
        return claim_dt.isoformat(timespec="minutes")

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
    def _normalize_activity_optional_code(value: Any) -> str | None:
        if value is None:
            return None
        if isinstance(value, str):
            value = value.strip()
            return value or None
        return str(value)

    @staticmethod
    def _coerce_positive_int(raw_value, field_name: str, default: int, upper_bound: int | None = None) -> int:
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
    def _coerce_optional_int(raw_value, field_name: str) -> int | None:
        if raw_value is None or raw_value == "":
            return None
        try:
            return int(raw_value)
        except (TypeError, ValueError) as error:
            raise ValidationError(f"{field_name} must be an integer") from error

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


class AccountService:
    register_scene = "register"
    change_email_scene = "change_email"
    reactivate_scene = "reactivate"
    delete_account_scene = "delete_account"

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

    def request_register_code(self, raw_email: str) -> Account:
        validated = validate_email_address(raw_email)
        email = validated.normalized_email
        existing = self.repository.get_account_by_email(email)
        if existing is not None and existing.status == int(AccountStatus.ACTIVE):
            raise DuplicateAccountError("该邮箱已被注册")
        now = utc_now()
        if existing is None:
            account = self.repository.create_account(
                CreateAccountCommand(
                    user_uid=self._generate_user_uid(),
                    email=email,
                    email_verified=0,
                    status=int(AccountStatus.PENDING_VERIFICATION),
                    push_email_enabled=0,
                    push_min_value_amount=None,
                    activity_submission_permission="submit_only",
                    pending_email=None,
                    pending_email_verified=0,
                )
            )
            self.repository.log_account_status_transition(
                account.user_uid,
                None,
                account.status,
                "register_requested",
                account.user_uid,
                now,
            )
        else:
            account = existing
        self._send_code(email, self.register_scene)
        self.logger.info(
            "register verification code requested",
            extra={
                "event": "account.register.requested",
                "user_id": account.user_uid,
                "email_masked": mask_email(email),
            },
        )
        return account

    def verify_register_code(self, raw_email: str, code: str) -> Account:
        validated = validate_email_address(raw_email)
        account = self._must_get_by_email(validated.normalized_email)
        if account.status == int(AccountStatus.ACTIVE):
            return account
        self._verify_code(validated.normalized_email, self.register_scene, code)
        updated = self.repository.update_account(
            account.user_uid,
            UpdateAccountCommand(
                email_verified=1,
                status=int(AccountStatus.ACTIVE),
                push_email_enabled=1,
                pending_email_verified=0,
                clear_pending_email=True,
                clear_closed_at=True,
            ),
        )
        self.repository.log_account_status_transition(
            account.user_uid,
            account.status,
            updated.status,
            "register_verified",
            account.user_uid,
            utc_now(),
        )
        self.logger.info(
            "account registered and activated",
            extra={
                "event": "account.register.verified",
                "user_id": updated.user_uid,
                "email_masked": mask_email(updated.email),
            },
        )
        return updated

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

    def request_email_change(self, user_uid: str, raw_new_email: str) -> Account:
        account = self._must_get_by_uid(user_uid)
        if account.status != int(AccountStatus.ACTIVE):
            raise InvalidStateTransitionError("only active account can change email")
        validated = validate_email_address(raw_new_email)
        if validated.normalized_email == account.email:
            raise ValidationError("new_email must be different from current email")
        duplicated = self.repository.get_account_by_email(validated.normalized_email)
        if duplicated is not None and duplicated.user_uid != user_uid and duplicated.status != int(AccountStatus.DELETED):
            raise DuplicateAccountError("该邮箱已被注册")
        updated = self.repository.update_account(
            user_uid,
            UpdateAccountCommand(
                pending_email=validated.normalized_email,
                pending_email_verified=0,
            ),
        )
        self._send_code(validated.normalized_email, self.change_email_scene)
        self.logger.info(
            "email change requested",
            extra={
                "event": "account.email.change_requested",
                "user_id": user_uid,
                "email_masked": mask_email(validated.normalized_email),
            },
        )
        return updated

    def confirm_email_change(self, user_uid: str, raw_new_email: str, code: str) -> Account:
        account = self._must_get_by_uid(user_uid)
        validated = validate_email_address(raw_new_email)
        if account.pending_email != validated.normalized_email:
            raise ValidationError("pending_email does not match")
        self._verify_code(validated.normalized_email, self.change_email_scene, code)
        updated = self.repository.update_account(
            user_uid,
            UpdateAccountCommand(
                email=validated.normalized_email,
                email_verified=1,
                pending_email_verified=0,
                push_email_enabled=1 if account.push_email_enabled else 0,
                clear_pending_email=True,
            ),
        )
        self.logger.info(
            "email change confirmed",
            extra={
                "event": "account.email.change_confirmed",
                "user_id": user_uid,
                "email_masked": mask_email(updated.email),
            },
        )
        return updated

    def update_push_preferences(
        self,
        user_uid: str,
        push_email_enabled: bool,
        push_min_value_amount: float | None = None,
    ) -> Account:
        account = self._must_get_by_uid(user_uid)
        if push_email_enabled and account.status != int(AccountStatus.ACTIVE):
            raise InvalidStateTransitionError("only active account can enable push")
        if push_email_enabled and not account.email_verified:
            raise InvalidStateTransitionError("email must be verified before enabling push")
        normalized_min_value = self._coerce_optional_amount(push_min_value_amount, "push_min_value_amount")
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

    def close_account(self, user_uid: str) -> Account:
        account = self._must_get_by_uid(user_uid)
        if account.status == int(AccountStatus.CLOSED):
            return account
        if account.status != int(AccountStatus.ACTIVE):
            raise InvalidStateTransitionError("only active account can be closed")
        now = utc_now()
        updated = self.repository.update_account(
            user_uid,
            UpdateAccountCommand(
                status=int(AccountStatus.CLOSED),
                push_email_enabled=0,
                closed_at=now,
            ),
        )
        self.repository.log_account_status_transition(
            user_uid,
            account.status,
            updated.status,
            "user_closed",
            user_uid,
            now,
        )
        self.logger.info(
            "account closed",
            extra={
                "event": "account.closed",
                "user_id": user_uid,
                "email_masked": mask_email(account.email),
            },
        )
        return updated

    def request_reactivate_code(self, user_uid: str) -> Account:
        account = self._must_get_by_uid(user_uid)
        if account.status != int(AccountStatus.CLOSED):
            raise InvalidStateTransitionError("only closed account can be reactivated")
        self._send_code(account.email, self.reactivate_scene)
        return account

    def verify_reactivate_code(self, user_uid: str, code: str) -> Account:
        account = self._must_get_by_uid(user_uid)
        if account.status != int(AccountStatus.CLOSED):
            raise InvalidStateTransitionError("only closed account can be reactivated")
        self._verify_code(account.email, self.reactivate_scene, code)
        updated = self.repository.update_account(
            user_uid,
            UpdateAccountCommand(
                status=int(AccountStatus.ACTIVE),
                email_verified=1,
                push_email_enabled=1,
                clear_closed_at=True,
            ),
        )
        self.repository.log_account_status_transition(
            user_uid,
            account.status,
            updated.status,
            "reactivated",
            user_uid,
            utc_now(),
        )
        self.logger.info(
            "account reactivated",
            extra={
                "event": "account.reactivated",
                "user_id": user_uid,
                "email_masked": mask_email(account.email),
            },
        )
        return updated

    def request_delete_code(self, user_uid: str) -> Account:
        account = self._must_get_by_uid(user_uid)
        if account.status not in (int(AccountStatus.ACTIVE), int(AccountStatus.CLOSED)):
            raise InvalidStateTransitionError("account cannot be deleted in current status")
        self._send_code(account.email, self.delete_account_scene)
        return account

    def delete_account(self, user_uid: str, code: str) -> Account:
        account = self._must_get_by_uid(user_uid)
        if account.status not in (int(AccountStatus.ACTIVE), int(AccountStatus.CLOSED)):
            raise InvalidStateTransitionError("account cannot be deleted in current status")
        self._verify_code(account.email, self.delete_account_scene, code)
        deleted_at = utc_now()
        anonymized_email = f"deleted+{account.user_uid}@deleted.local"
        updated = self.repository.delete_account(user_uid, deleted_at, anonymized_email)
        self.code_store.delete_codes(account.email)
        if account.pending_email:
            self.code_store.delete_codes(account.pending_email)
        self.repository.log_account_status_transition(
            user_uid,
            account.status,
            updated.status,
            "user_deleted",
            user_uid,
            deleted_at,
        )
        self.logger.info(
            "account deleted",
            extra={
                "event": "account.deleted",
                "user_id": user_uid,
                "email_masked": mask_email(account.email),
            },
        )
        return updated

    def assert_card_accessible(self, user_uid: str) -> None:
        account = self._must_get_by_uid(user_uid)
        if account.status != int(AccountStatus.ACTIVE):
            raise InvalidStateTransitionError(
                f"account is not active: {ACCOUNT_STATUS_LABELS[AccountStatus(account.status)]}"
            )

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
                locked_at=utc_now() if record.attempt_count + 1 >= 5 else None,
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
        self.code_store.mark_consumed(email, scene, utc_now())
        self.logger.info(
            "verification code consumed",
            extra={
                "event": "verification.code.consumed",
                "email_masked": mask_email(email),
                "scene": scene,
            },
        )

    def _must_get_by_email(self, email: str) -> Account:
        account = self.repository.get_account_by_email(email)
        if account is None:
            raise AccountNotFoundError("account not found")
        return account

    def _must_get_by_uid(self, user_uid: str) -> Account:
        account = self.repository.get_account_by_user_uid(user_uid)
        if account is None or account.status == int(AccountStatus.DELETED):
            raise AccountNotFoundError("account not found")
        return account

    @staticmethod
    def _generate_user_uid() -> str:
        return f"user_{uuid.uuid4().hex[:12]}"

    def _email_provider_name(self) -> str:
        provider = self.email_sender.__class__.__name__.lower()
        if "resend" in provider:
            return "resend"
        if "fake" in provider:
            return "fake"
        return provider

    @staticmethod
    def _subject_for_scene(scene: str) -> str:
        if scene == "change_email":
            return "Bonusraders 邮箱变更验证码"
        if scene == "reactivate":
            return "Bonusraders 账户恢复验证码"
        if scene == "delete_account":
            return "Bonusraders 账户注销验证码"
        return "Bonusraders 注册验证码"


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


class UserCardService:
    REGION_TO_COUNTRY = {
        "HK": "CN",
        "MO": "CN",
        "TW": "CN",
    }

    CARD_LEVEL_PRIORITY = {
        "standard": 10,
        "classic": 10,
        "green": 10,
        "gold": 20,
        "platinum": 30,
        "signature": 40,
        "world": 40,
        "diamond": 40,
        "world_elite": 50,
        "infinite": 50,
        "centurion": 50,
    }

    ACTIVITY_LEVEL_PRIORITY = {
        **CARD_LEVEL_PRIORITY,
    }

    def __init__(
        self,
        repository: UserCardRepository,
        account_service: AccountService | None = None,
        activity_repository: ActivityRepository | None = None,
    ) -> None:
        self.repository = repository
        self.account_service = account_service
        self.activity_repository = activity_repository

    def metadata(self) -> dict:
        if hasattr(self.repository, "list_card_catalog_metadata"):
            metadata = self.repository.list_card_catalog_metadata()
            return {
                **metadata,
                "card_types": user_card_metadata()["card_types"],
                "levels_by_network": user_card_metadata()["levels_by_network"],
            }
        metadata = user_card_metadata()
        return {
            "banks": [],
            "networks": [],
            "products": [],
            "aliases": [],
            "card_types": metadata["card_types"],
            "levels_by_network": metadata["levels_by_network"],
        }

    def upsert_catalog_issuer(self, payload: dict) -> dict:
        self._require_catalog_repository("upsert_card_issuer")
        code = self._validate_catalog_code(payload.get("code"), "code")
        display_name = self._validate_catalog_text(payload.get("display_name"), "display_name")
        country_code = self._optional_upper_code(payload.get("country_code"), "country_code", max_length=2)
        region_code = self._optional_upper_code(payload.get("region_code"), "region_code", max_length=8)
        return self.repository.upsert_card_issuer(
            code,
            display_name,
            country_code=country_code,
            region_code=region_code,
        )

    def upsert_catalog_product(self, payload: dict) -> dict:
        self._require_catalog_repository("upsert_card_product")
        code = self._validate_catalog_code(payload.get("code"), "code")
        issuer_code = self._validate_catalog_code(payload.get("issuer_code"), "issuer_code")
        display_name = self._validate_catalog_text(payload.get("display_name"), "display_name")
        network_code = self._validate_optional_catalog_code(payload.get("network_code"), "network_code")
        country_code = self._optional_upper_code(payload.get("country_code"), "country_code", max_length=2)
        region_code = self._optional_upper_code(payload.get("region_code"), "region_code", max_length=8)
        card_level_code = self._validate_optional_catalog_code(payload.get("card_level_code"), "card_level_code")
        card_type_code = self._validate_optional_catalog_code(payload.get("card_type_code"), "card_type_code")
        self._assert_catalog_target_exists("issuer", issuer_code)
        if network_code:
            self._assert_catalog_target_exists("network", network_code)
        return self.repository.upsert_card_product(
            code,
            issuer_code,
            display_name,
            network_code,
            country_code=country_code,
            region_code=region_code,
            card_level_code=card_level_code,
            card_type_code=card_type_code,
        )

    def create_catalog_alias(self, payload: dict, created_by: str | None = None) -> dict:
        self._require_catalog_repository("create_card_alias")
        target_type = self._validate_catalog_target_type(payload.get("target_type"))
        target_code = self._validate_catalog_code(payload.get("target_code"), "target_code")
        alias_text = self._validate_catalog_text(payload.get("alias_text"), "alias_text")
        self._assert_catalog_target_exists(target_type, target_code)
        return self.repository.create_card_alias(target_type, target_code, alias_text, created_by=created_by)

    def list_catalog_candidates(self, status: str | None = "pending") -> dict:
        self._require_catalog_repository("list_card_catalog_candidates")
        normalized_status = self._validate_catalog_candidate_status(status)
        items = self.repository.list_card_catalog_candidates(normalized_status)
        return {"items": items, "total": len(items)}

    def resolve_catalog_candidate(self, candidate_id: int, payload: dict, reviewed_by: str | None = None) -> dict:
        self._require_catalog_repository("get_card_catalog_candidate")
        self._require_catalog_repository("resolve_card_catalog_candidate")
        candidate = self.repository.get_card_catalog_candidate(candidate_id)
        if not candidate:
            raise ValidationError("candidate not found")
        if candidate.get("status") != "pending":
            raise ValidationError("candidate is not pending")
        target_type = self._validate_catalog_target_type(candidate.get("target_type"))
        target_code = self._validate_catalog_code(payload.get("target_code"), "target_code")
        self._assert_catalog_target_exists(target_type, target_code)
        alias = self.repository.create_card_alias(
            target_type,
            target_code,
            candidate["input_text"],
            created_by=reviewed_by,
        )
        resolved = self.repository.resolve_card_catalog_candidate(
            candidate_id,
            target_code,
            alias.get("id"),
            reviewed_by=reviewed_by,
        )
        return {"candidate": resolved, "alias": alias}

    def ignore_catalog_candidate(self, candidate_id: int, payload: dict, reviewed_by: str | None = None) -> dict:
        self._require_catalog_repository("get_card_catalog_candidate")
        self._require_catalog_repository("ignore_card_catalog_candidate")
        candidate = self.repository.get_card_catalog_candidate(candidate_id)
        if not candidate:
            raise ValidationError("candidate not found")
        if candidate.get("status") != "pending":
            raise ValidationError("candidate is not pending")
        reason = payload.get("reason")
        if reason is not None:
            reason = self._validate_catalog_text(str(reason), "reason")
        return self.repository.ignore_card_catalog_candidate(
            candidate_id,
            reason=reason,
            reviewed_by=reviewed_by,
        )

    def create_user_card(self, payload: dict) -> UserCard:
        self._assert_account_accessible(payload["user_id"])
        normalized_payload = self._normalize_user_card_dimension_inputs({"activity_type": "bank", **payload})
        if not normalized_payload.get("card_product_code"):
            raise ValidationError("card_product_code is required")
        self._validate_user_card_business_rules(normalized_payload)
        normalized_payload["card_code"] = self._ensure_user_card_catalog_card(normalized_payload)
        duplicate = self.repository.find_duplicate_user_card(
            user_id=normalized_payload["user_id"],
            issuer_bank_code=normalized_payload["issuer_bank_code"],
            card_product_code=normalized_payload["card_code"],
        )
        if duplicate is not None:
            return duplicate
        normalized_payload.update(self._build_user_card_canonical_fields(normalized_payload))
        command = CreateUserCardCommand(**self._pick_fields(CreateUserCardCommand, normalized_payload))
        created = self.repository.create_user_card(command)
        if hasattr(self.repository, "rebuild_user_card_recall_keys"):
            self.repository.rebuild_user_card_recall_keys(created.id, created.user_id)
        self._materialize_matches_for_user_card(created)
        self._try_dispatch_push_for_user(created.user_id)
        return created

    def get_user_card(self, card_id: int, user_id: str) -> UserCard:
        card = self.repository.get_user_card(card_id, user_id)
        if card is None:
            raise UserCardNotFoundError(f"user card {card_id} not found")
        return card

    def update_user_card(self, card_id: int, payload: dict) -> UserCard:
        user_id = payload.get("user_id")
        self._assert_account_accessible(user_id)
        existing = self.get_user_card(card_id, user_id)
        if not payload.get("card_product_code", existing.card_product_code):
            raise ValidationError("card_product_code is required")
        normalized_payload = self._normalize_user_card_dimension_inputs(payload, existing)
        self._validate_user_card_business_rules(normalized_payload, existing)
        next_issuer_bank_code = normalized_payload.get("issuer_bank_code", existing.issuer_bank_code)
        normalized_payload["card_code"] = self._ensure_user_card_catalog_card(normalized_payload, existing)
        duplicate = self.repository.find_duplicate_user_card(
            user_id=user_id,
            issuer_bank_code=next_issuer_bank_code,
            card_product_code=normalized_payload["card_code"],
        )
        if duplicate is not None and duplicate.id != card_id:
            raise DuplicateUserCardError("duplicate user card")
        normalized_payload = {**normalized_payload, **self._build_user_card_canonical_fields(normalized_payload, existing)}
        command = UpdateUserCardCommand(**self._pick_fields(UpdateUserCardCommand, normalized_payload))
        updated = self.repository.update_user_card(card_id, user_id, command)
        if updated is None:
            raise UserCardNotFoundError(f"user card {card_id} not found")
        if hasattr(self.repository, "rebuild_user_card_recall_keys"):
            self.repository.rebuild_user_card_recall_keys(updated.id, updated.user_id)
        self._materialize_matches_for_user_card(updated)
        self._try_dispatch_push_for_user(updated.user_id)
        return updated

    def list_user_cards(self, payload: dict) -> UserCardListResult:
        query = UserCardListQuery(
            user_id=payload.get("user_id"),
            issuer_bank_code=payload.get("issuer_bank_code"),
            country_code=payload.get("country_code"),
            region_code=payload.get("region_code"),
            card_type_code=payload.get("card_type_code"),
            page=self._coerce_positive_int(payload.get("page"), "page", default=1),
            page_size=self._coerce_positive_int(payload.get("page_size"), "page_size", default=20, upper_bound=100),
        )
        return self.repository.list_user_cards(query)

    def delete_user_card(self, card_id: int, user_id: str) -> UserCard:
        self._assert_account_accessible(user_id)
        deleted = self.repository.delete_user_card(card_id, user_id, utc_now())
        if deleted is None:
            raise UserCardNotFoundError(f"user card {card_id} not found")
        if hasattr(self.repository, "rebuild_user_card_recall_keys"):
            self.repository.rebuild_user_card_recall_keys(card_id, user_id)
        if hasattr(self.repository, "replace_user_activity_matches"):
            self.repository.replace_user_activity_matches(user_id, card_id, deleted.activity_type, [])
        return deleted

    def list_matching_activities(self, payload: dict) -> ActivityMatchListResult:
        user_id = payload.get("user_id")
        self._assert_account_accessible(user_id)
        if not user_id:
            raise ValidationError("user_id is required")
        if self.activity_repository is None:
            raise ValidationError("activity repository is not configured")

        user_cards = self.repository.list_all_user_cards(user_id)
        if not user_cards:
            return ActivityMatchListResult(items=[], total=0, user_card_total=0)

        matched_cards_by_activity: dict[int, list[UserCard]] = defaultdict(list)
        reasons_by_activity: dict[int, set[str]] = defaultdict(set)
        scores_by_activity: dict[int, int] = {}
        activities_by_id = {}

        for card in user_cards:
            self._materialize_matches_for_user_card(card)

        match_rows = self.repository.list_active_user_activity_matches(user_id) if hasattr(self.repository, "list_active_user_activity_matches") else []
        online_activities = {activity.id: activity for activity in self.activity_repository.list_online_activities()}
        cards_by_id = {card.id: card for card in user_cards}
        for row in match_rows:
            if row["eligible"] != 1:
                continue
            activity = online_activities.get(row["activity_id"])
            card = cards_by_id.get(row["source_user_entity_id"])
            if activity is None or card is None:
                continue
            activities_by_id[activity.id] = activity
            matched_cards_by_activity[activity.id].append(card)
            reasons_by_activity[activity.id].update(self._match_reason_labels_from_json(row["explanation_codes_json"]))
            scores_by_activity[activity.id] = max(scores_by_activity.get(activity.id, 0), row["match_score"] or 0)

        items = [
            ActivityMatch(
                activity=activities_by_id[activity_id],
                matched_cards=matched_cards_by_activity[activity_id],
                match_reasons=sorted(reasons_by_activity[activity_id]),
                match_score=scores_by_activity[activity_id],
            )
            for activity_id in activities_by_id
        ]
        items.sort(
            key=lambda item: (
                -item.match_score,
                -(item.activity.value_score or 0),
                item.activity.end_at,
                -item.activity.id,
            )
        )
        return ActivityMatchListResult(items=items, total=len(items), user_card_total=len(user_cards))

    def send_activity_match_notification(self, payload: dict) -> ActivityNotificationResult:
        user_id = payload.get("user_id")
        self._assert_account_accessible(user_id)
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
        email_log = self.account_service.repository.create_email_send_log(
            provider=self.account_service._email_provider_name(),
            scene="activity_match",
            recipient_email=account.email,
            recipient_email_masked=mask_email(account.email) or account.email,
            subject=subject,
            status="sending",
            resend_email_id=None,
            error_code=None,
            error_message=None,
            last_webhook_event=None,
            created_at=utc_now(),
        )
        try:
            send_result = self.account_service.email_sender.send_activity_match_notification(account.email, subject, text)
        except Exception as error:
            self.account_service.repository.update_email_send_log(
                email_log.id,
                status="failed",
                error_code=error.__class__.__name__,
                error_message=str(error),
                updated_at=utc_now(),
            )
            raise
        self.account_service.repository.update_email_send_log(
            email_log.id,
            status="sent",
            resend_email_id=send_result.external_message_id,
            updated_at=utc_now(),
        )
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
        if not hasattr(self.repository, "list_pending_push_targets") or not hasattr(self.repository, "record_push_dispatch"):
            raise ValidationError("repository does not support push dispatch")
        # When targeting a specific activity (publish trigger): refresh matches for all
        # user cards whose recall keys overlap with this activity, so users who had their
        # cards before the activity went online are included.
        if activity_id is not None and hasattr(self.repository, "query_user_card_candidates_for_activity"):
            for candidate in self.repository.query_user_card_candidates_for_activity(activity_id):
                card = self.repository.get_user_card(candidate["user_entity_id"], candidate["user_id"])
                if card and not card.is_deleted:
                    self._materialize_matches_for_user_card(card)
        targets = self.repository.list_pending_push_targets(activity_id=activity_id, user_id=user_id)
        dispatched = 0
        skipped = 0
        failed = 0
        for target in targets:
            user_id = target["user_id"]
            act_id = target["activity_id"]
            try:
                account = self.account_service.get_profile(user_id)
                if account.push_email_enabled != 1:
                    skipped += 1
                    continue
                matches = self.list_matching_activities({"user_id": user_id})
                activity_matches = [m for m in matches.items if m.activity.id == act_id]
                if not activity_matches:
                    skipped += 1
                    continue
                activity = activity_matches[0].activity
                subject = f"Bonusraders 新活动：{activity.title}"
                card_names = "、".join(
                    c.alias or c.card_product_code or c.issuer_bank_code
                    for c in activity_matches[0].matched_cards
                )
                reward = activity.reward_detail or activity.summary or "请进入活动页查看详情"
                text = f"{account.email}，你持有的 {card_names} 命中了新活动：\n\n{activity.title}\n{reward}"
                email_log = self.account_service.repository.create_email_send_log(
                    provider=self.account_service._email_provider_name(),
                    scene="activity_push",
                    recipient_email=account.email,
                    recipient_email_masked=mask_email(account.email) or account.email,
                    subject=subject,
                    status="sending",
                    resend_email_id=None,
                    error_code=None,
                    error_message=None,
                    last_webhook_event=None,
                    created_at=utc_now(),
                )
                try:
                    send_result = self.account_service.email_sender.send_activity_match_notification(
                        account.email, subject, text
                    )
                except Exception as error:
                    self.account_service.repository.update_email_send_log(
                        email_log.id,
                        status="failed",
                        error_code=error.__class__.__name__,
                        error_message=str(error),
                        updated_at=utc_now(),
                    )
                    failed += 1
                    continue
                self.account_service.repository.update_email_send_log(
                    email_log.id,
                    status="sent",
                    resend_email_id=send_result.external_message_id,
                    updated_at=utc_now(),
                )
                self.repository.record_push_dispatch(act_id, user_id, email_log.id, utc_now())
                dispatched += 1
            except Exception:
                failed += 1
        return PushDispatchResult(dispatched=dispatched, skipped=skipped, failed=failed)

    def dispatch_claim_reminders(
        self,
        *,
        current_time: str | None = None,
        activity_id: int | None = None,
        user_id: str | None = None,
    ) -> PushDispatchResult:
        if self.account_service is None:
            raise ValidationError("account service is not configured")
        if not hasattr(self.repository, "list_pending_claim_targets") or not hasattr(self.repository, "record_claim_dispatch"):
            raise ValidationError("repository does not support claim dispatch")
        now = current_time or utc_now()
        targets = self.repository.list_pending_claim_targets(current_time=now, activity_id=activity_id, user_id=user_id)
        dispatched = 0
        skipped = 0
        failed = 0
        for target in targets:
            target_user_id = target["user_id"]
            act_id = target["activity_id"]
            try:
                account = self.account_service.get_profile(target_user_id)
                if account.push_email_enabled != 1:
                    skipped += 1
                    continue
                activity = self.activity_repository.get_activity(act_id) if self.activity_repository else None
                if activity is None or activity.claim_reminder_enabled != 1 or not activity.claim_starts_at:
                    skipped += 1
                    continue
                matches = self.list_matching_activities({"user_id": target_user_id})
                activity_matches = [m for m in matches.items if m.activity.id == act_id]
                if not activity_matches:
                    skipped += 1
                    continue
                card_names = "、".join(
                    c.alias or c.card_product_code or c.issuer_bank_code
                    for c in activity_matches[0].matched_cards
                )
                subject = f"Bonusraders 领奖提醒：{activity.title}"
                note = activity.claim_note or activity.reward_detail or "请按时进入活动页领奖"
                text = (
                    f"{account.email}，你持有的 {card_names} 命中的活动即将开放领奖：\n\n"
                    f"{activity.title}\n"
                    f"领奖开始：{activity.claim_starts_at}\n"
                    f"{note}"
                )
                email_log = self.account_service.repository.create_email_send_log(
                    provider=self.account_service._email_provider_name(),
                    scene="activity_claim_reminder",
                    recipient_email=account.email,
                    recipient_email_masked=mask_email(account.email) or account.email,
                    subject=subject,
                    status="sending",
                    resend_email_id=None,
                    error_code=None,
                    error_message=None,
                    last_webhook_event=None,
                    created_at=utc_now(),
                )
                try:
                    send_result = self.account_service.email_sender.send_activity_match_notification(
                        account.email, subject, text
                    )
                except Exception as error:
                    self.account_service.repository.update_email_send_log(
                        email_log.id,
                        status="failed",
                        error_code=error.__class__.__name__,
                        error_message=str(error),
                        updated_at=utc_now(),
                    )
                    failed += 1
                    continue
                self.account_service.repository.update_email_send_log(
                    email_log.id,
                    status="sent",
                    resend_email_id=send_result.external_message_id,
                    updated_at=utc_now(),
                )
                self.repository.record_claim_dispatch(act_id, target_user_id, email_log.id, utc_now())
                dispatched += 1
            except Exception:
                failed += 1
        return PushDispatchResult(dispatched=dispatched, skipped=skipped, failed=failed)

    def _try_dispatch_push_for_user(self, user_id: str) -> None:
        """Fire push for all eligible online activities for this user. Swallows errors."""
        if self.account_service is None:
            return
        if not hasattr(self.repository, "list_pending_push_targets") or not hasattr(self.repository, "record_push_dispatch"):
            return
        try:
            self.dispatch_push_notifications(user_id=user_id)
        except Exception:
            pass

    def _assert_account_accessible(self, user_id: str | None) -> None:
        if self.account_service is None or not user_id:
            return
        self.account_service.assert_card_accessible(user_id)

    @staticmethod
    def _pick_fields(model_type, payload: dict) -> dict:
        allowed_fields = {field.name for field in fields(model_type)}
        return {name: payload.get(name) for name in allowed_fields}

    def _validate_user_card_business_rules(self, payload: dict, existing: UserCard | None = None) -> None:
        card_network_code = payload.get("card_network_code", existing.card_network_code if existing else None)
        card_level_code = payload.get("card_level_code")
        if card_level_code:
            if not card_network_code:
                raise ValidationError("card_network_code is required when card_level_code is set")
            if not is_supported_user_card_level_for_network(card_network_code, card_level_code):
                raise ValidationError("card_level_code is not supported for this card_network_code")

    def _ensure_user_card_catalog_card(self, payload: dict, existing: UserCard | None = None) -> str:
        raw_product = payload.get("card_product_code", existing.card_product_code if existing else None)
        card_code = existing.card_code if existing and raw_product == existing.card_product_code else raw_product
        if hasattr(self.repository, "normalize_card_catalog_value"):
            normalized_code = self.repository.normalize_card_catalog_value("product", raw_product)
            if normalized_code and hasattr(self.repository, "is_card_catalog_value_known"):
                if self.repository.is_card_catalog_value_known("product", normalized_code):
                    card_code = normalized_code
            elif normalized_code:
                card_code = normalized_code
        elif raw_product:
            card_code = normalize_user_card_product_code(raw_product)
        issuer_code = payload.get("issuer_bank_code", existing.issuer_bank_code if existing else None)
        if not card_code:
            raise ValidationError("card_product_code is required")
        if not issuer_code:
            raise ValidationError("issuer_bank_code is required")
        network_code = payload.get("card_network_code", existing.card_network_code if existing else None)
        country_code = payload.get("country_code", existing.country_code if existing else None)
        region_code = payload.get("region_code", existing.region_code if existing else None)
        if region_code and not country_code:
            country_code = self.REGION_TO_COUNTRY.get(region_code)
        return card_code

    def _catalog_label(self, target_type: str, code: str | None, fallback) -> str | None:
        if code is None:
            return None
        if hasattr(self.repository, "list_card_catalog_metadata"):
            metadata = self.repository.list_card_catalog_metadata()
            collection_name = {"issuer": "banks", "network": "networks", "product": "products"}[target_type]
            for item in metadata.get(collection_name, []):
                if item.get("code") == code:
                    return item.get("label")
        return code

    def _materialize_matches_for_user_card(self, card: UserCard) -> None:
        if self.activity_repository is None:
            return
        if not hasattr(self.repository, "query_activity_candidates") or not hasattr(self.repository, "replace_user_activity_matches"):
            return
        query_keys = self._build_user_card_recall_query_keys(card)
        candidate_rows = self.repository.query_activity_candidates(card.activity_type, query_keys)
        online_activities = {
            activity.id: activity
            for activity in self.activity_repository.list_online_activities()
            if activity.activity_type == card.activity_type
        }
        results: list[dict] = []
        for row in candidate_rows:
            activity = online_activities.get(row["activity_id"])
            if activity is None:
                continue
            eligible, passed_codes, failed_codes, score = self._match_activity_for_card(activity, card)
            results.append(
                {
                    "user_id": card.user_id,
                    "activity_type": card.activity_type,
                    "source_user_entity_id": card.id,
                    "activity_id": activity.id,
                    "eligible": eligible,
                    "match_score": score if eligible else None,
                    "confidence_score": 1.0,
                    "passed_constraint_codes_json": json.dumps(passed_codes, ensure_ascii=False),
                    "failed_constraint_codes_json": json.dumps(failed_codes, ensure_ascii=False),
                    "explanation_codes_json": json.dumps(passed_codes if eligible else failed_codes, ensure_ascii=False),
                    "rule_version": "v2",
                    "computed_at": utc_now(),
                }
            )
        self.repository.replace_user_activity_matches(card.user_id, card.id, card.activity_type, results)

    def _match_activity_for_card(self, activity: Activity, card: UserCard) -> tuple[bool, list[str], list[str], int]:
        if activity.activity_type != card.activity_type:
            return False, [], ["activity_type_required"], 0
        passed: list[str] = []
        failed: list[str] = []

        if activity.issuer_entity:
            if activity.issuer_entity != card.issuer_entity:
                failed.append("issuer_entity_required")
            else:
                passed.append("issuer_entity_exact")
        elif activity.issuer_group:
            if activity.issuer_group != card.issuer_group:
                failed.append("issuer_group_required")
            else:
                passed.append("issuer_group_exact")
        if activity.card_network:
            if activity.card_network != card.card_network:
                failed.append("card_network_required")
            else:
                passed.append("card_network_exact")
        if activity.card_product:
            if activity.card_product not in {card.card_code, card.card_product}:
                failed.append("card_product_required")
            else:
                passed.append("card_product_exact")
        if activity.country_code:
            if activity.country_code != (card.country_code or ""):
                failed.append("country_required")
            else:
                passed.append("country_exact")
        if activity.region_code:
            if activity.region_code != (card.region_code or ""):
                failed.append("region_required")
            else:
                passed.append("region_exact")
        if activity.card_type_constraint:
            if activity.card_type_constraint != card.card_type:
                failed.append("card_type_required")
            else:
                passed.append("card_type_exact")
        if activity.card_level_min:
            if not self._card_level_matches(activity.card_level_min, card.card_level):
                failed.append("card_level_min_required")
            else:
                passed.append("card_level_satisfied")

        eligible = not failed
        score = 0
        if eligible:
            score = self._score_match(passed)
        return eligible, passed, failed, score

    def _build_user_card_recall_query_keys(self, card: UserCard) -> list[tuple[str, str]]:
        keys: list[tuple[str, str]] = []
        if card.activity_type:
            keys.append(("activity_type", card.activity_type))
        if card.card_code:
            keys.append(("card_product", card.card_code))
        if card.card_product:
            keys.append(("card_product", card.card_product))
        if card.issuer_entity:
            keys.append(("issuer_entity", card.issuer_entity))
        if card.issuer_group:
            keys.append(("issuer_group", card.issuer_group))
        if card.card_network:
            keys.append(("card_network", card.card_network))
        if card.region_code:
            keys.append(("region", card.region_code))
        elif card.country_code:
            keys.append(("country", card.country_code))
        return keys

    def _build_user_card_canonical_fields(self, payload: dict, existing: UserCard | None = None) -> dict:
        raw_data_payload = {
            **(json.loads(existing.raw_data) if existing and existing.raw_data else {}),
            **payload,
        }
        return {
            "raw_data": json.dumps(raw_data_payload, ensure_ascii=False, sort_keys=True),
            "normalization_status": "normalized",
            "normalization_confidence": 1.0,
            "normalization_version": "v1",
            "normalized_at": utc_now(),
        }

    def _normalize_user_card_dimension_inputs(self, payload: dict, existing: UserCard | None = None) -> dict:
        normalized = dict(payload)
        if "issuer_bank_code" in normalized or existing is None:
            normalized["issuer_bank_code"] = self._normalize_catalog_value(
                "issuer",
                normalized.get("issuer_bank_code", existing.issuer_bank_code if existing else None),
                normalize_user_card_bank_code,
            )
        if "card_network_code" in normalized or existing is None:
            normalized["card_network_code"] = self._normalize_catalog_value(
                "network",
                normalized.get("card_network_code", existing.card_network_code if existing else None),
                normalize_user_card_network_code,
            )
        if "card_product_code" in normalized or existing is None:
            value = normalized.get("card_product_code", existing.card_product_code if existing else None)
            normalized["card_product_code"] = value.strip() if isinstance(value, str) else value
            normalized_value = (
                self.repository.normalize_card_catalog_value("product", value)
                if hasattr(self.repository, "normalize_card_catalog_value")
                else normalize_user_card_product_code(value)
            )
            self._record_catalog_candidate_if_unknown("product", value, normalized_value, source="user_card")
        return normalized

    def _normalize_catalog_value(self, target_type: str, value: str | None, fallback) -> str | None:
        if hasattr(self.repository, "normalize_card_catalog_value"):
            normalized = self.repository.normalize_card_catalog_value(target_type, value)
        else:
            normalized = value.strip() if isinstance(value, str) else value
        self._record_catalog_candidate_if_unknown(target_type, value, normalized, source="user_card")
        return normalized

    def _record_catalog_candidate_if_unknown(
        self,
        target_type: str,
        original_value: str | None,
        normalized_value: str | None,
        *,
        source: str,
    ) -> None:
        if not original_value or not original_value.strip() or not normalized_value:
            return
        if not hasattr(self.repository, "is_card_catalog_value_known") or not hasattr(self.repository, "record_card_catalog_candidate"):
            return
        if self.repository.is_card_catalog_value_known(target_type, normalized_value):
            return
        self.repository.record_card_catalog_candidate(target_type, original_value, source=source)

    def _require_catalog_repository(self, method_name: str) -> None:
        if not hasattr(self.repository, method_name):
            raise ValidationError("card catalog repository is not configured")

    def _assert_catalog_target_exists(self, target_type: str, target_code: str) -> None:
        method_name = {
            "issuer": "get_card_issuer",
            "network": "get_card_network",
            "product": "get_card_product",
        }[target_type]
        self._require_catalog_repository(method_name)
        if not getattr(self.repository, method_name)(target_code):
            raise ValidationError(f"{target_type} target_code does not exist")

    @staticmethod
    def _validate_catalog_code(value: str | None, field_name: str) -> str:
        if value is None or not value.strip():
            raise ValidationError(f"{field_name} is required")
        normalized = value.strip()
        if not re.fullmatch(r"[a-z0-9_]{2,64}", normalized):
            raise ValidationError(f"{field_name} format is invalid")
        return normalized

    @staticmethod
    def _validate_optional_catalog_code(value: str | None, field_name: str) -> str | None:
        if value is None or not value.strip():
            return None
        return UserCardService._validate_catalog_code(value, field_name)

    @staticmethod
    def _optional_upper_code(value: str | None, field_name: str, *, max_length: int) -> str | None:
        if value is None or not value.strip():
            return None
        normalized = value.strip().upper()
        if not re.fullmatch(r"[A-Z0-9_]+", normalized) or len(normalized) > max_length:
            raise ValidationError(f"{field_name} format is invalid")
        return normalized

    @staticmethod
    def _validate_catalog_text(value: str | None, field_name: str) -> str:
        if value is None or not value.strip():
            raise ValidationError(f"{field_name} is required")
        normalized = value.strip()
        if len(normalized) > 128:
            raise ValidationError(f"{field_name} must be at most 128 characters")
        return normalized

    @staticmethod
    def _validate_catalog_target_type(value: str | None) -> str:
        if value is None or not value.strip():
            raise ValidationError("target_type is required")
        normalized = value.strip()
        if normalized not in {"issuer", "network", "product"}:
            raise ValidationError("target_type is invalid")
        return normalized

    @staticmethod
    def _validate_catalog_candidate_status(value: str | None) -> str | None:
        if value is None or value == "":
            return None
        normalized = value.strip()
        if normalized not in {"pending", "resolved", "ignored"}:
            raise ValidationError("status is invalid")
        return normalized

    @staticmethod
    def _derive_issuer_group(issuer_entity: str | None) -> str | None:
        if not issuer_entity:
            return None
        return issuer_entity.split("_", 1)[0].lower()

    @classmethod
    def _derive_country_from_region(cls, region_code: str | None) -> str | None:
        if not region_code:
            return None
        return cls.REGION_TO_COUNTRY.get(region_code.upper())

    @staticmethod
    def _match_reason_labels_from_json(raw_json: str | None) -> list[str]:
        if not raw_json:
            return []
        try:
            codes = json.loads(raw_json)
        except json.JSONDecodeError:
            return []
        mapping = {
            "issuer_entity_exact": "发卡行命中",
            "issuer_group_exact": "发卡组命中",
            "card_network_exact": "卡组织命中",
            "card_product_exact": "具体卡产品命中",
            "country_exact": "国家命中",
            "region_exact": "地区命中",
            "card_type_exact": "卡种命中",
            "card_level_satisfied": "卡等级命中",
        }
        return [mapping.get(code, code) for code in codes]

    @staticmethod
    def _score_match(passed_codes: list[str]) -> int:
        weights = {
            "issuer_entity_exact": 2,
            "issuer_group_exact": 1,
            "card_network_exact": 1,
            "card_product_exact": 3,
            "country_exact": 1,
            "region_exact": 1,
            "card_type_exact": 1,
            "card_level_satisfied": 1,
        }
        return sum(weights.get(code, 0) for code in passed_codes)

    @staticmethod
    def _build_activity_match_email_text(recipient_email: str, matches: ActivityMatchListResult) -> str:
        lines = [
            f"{recipient_email}，你有 {matches.total} 个活动匹配成功：",
            "",
        ]
        for index, item in enumerate(matches.items, start=1):
            card_names = "、".join(card.alias or card.card_product_code or card.issuer_bank_code for card in item.matched_cards)
            reward = item.activity.reward_detail or item.activity.summary or "请进入活动页查看详情"
            reasons = "、".join(item.match_reasons) if item.match_reasons else "规则命中"
            lines.append(f"{index}. {item.activity.title}")
            lines.append(f"匹配卡片：{card_names}")
            lines.append(f"活动信息：{reward}")
            lines.append(f"命中原因：{reasons}")
            lines.append("")
        return "\n".join(lines).strip()

    def _card_type_matches(self, restriction: str | None, card_type_code: str | None) -> bool:
        if restriction in (None, ""):
            return True
        return restriction == card_type_code

    def _card_level_matches(self, requirement: str | None, card_level_code: str | None) -> bool:
        if requirement in (None, ""):
            return True
        if not card_level_code:
            return False
        return self.CARD_LEVEL_PRIORITY.get(card_level_code, 0) >= self.ACTIVITY_LEVEL_PRIORITY.get(requirement, 999)

    @staticmethod
    def _coerce_positive_int(raw_value, field_name: str, default: int, upper_bound: int | None = None) -> int:
        if raw_value is None:
            value = default
        else:
            try:
                value = int(raw_value)
            except (TypeError, ValueError) as error:
                raise ValidationError(f"{field_name} must be an integer") from error
        if value <= 0:
            raise ValidationError(f"{field_name} must be greater than 0")
        if upper_bound is not None and value > upper_bound:
            raise ValidationError(f"{field_name} must be less than or equal to {upper_bound}")
        return value
