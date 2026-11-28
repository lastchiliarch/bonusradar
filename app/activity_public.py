"""把新 ``activity`` 表的行映射成公共活动 payload。

公共页（``/activities`` 与 ``/activities/{id}``）在前端只认一套 JSON 形状。
迁移期数据可能来自旧 ``wool_activities`` 或新 ``activity`` 表，这里负责把新表行
伪装成旧形状，前端不需要改任何字段名。

映射原则：
* 只做展示派生，不改匹配语义（匹配只看 ``app/activity_matcher.py``）；
* 公开（未登录）详情与旧 ``to_public_dict`` 一样清空规则/步骤/风险等字段；
* 新表没有的字段用 ``raw_json`` 兜底，长尾规则统一放那里（见 §5.4）。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Mapping

from .activity_row import ALL, coerce_activity_row
from .regions import region_label
from .models import (
    ACTIVITY_TYPE_LABELS,
    CARD_LEVEL_LABELS,
    CARD_NETWORK_LABELS,
    CARD_TYPE_LABELS,
    EVENT_TYPE_LABELS,
    LIFECYCLE_STATUS_LABELS,
    RISK_LEVEL_LABELS,
    SCENARIO_LABELS,
    URGENCY_LEVEL_LABELS,
    LifecycleStatus,
    VerificationStatus,
    parse_datetime,
    to_iso,
)

#: 未登录时清空的字段，与 ``Activity.to_public_dict`` 保持一致
LOCKED_FIELDS = (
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
)

#: 旧 event_type_code 的过渡映射：新表用 scenario 主键，旧页面/推送还认 event_type
LEGACY_EVENT_BY_SCENARIO = {
    "repayment": "spend_target",
    "fuel": "shopping",
    "grocery": "shopping",
    "dining": "shopping",
    "travel": "travel",
    "cross_border": "cashback",
    "miles_points": "points",
    "welcome": "welcome_bonus",
    "shopping": "shopping",
    "other": "shopping",
}

#: 等级权重 -> 旧活动层的等级码，只用于展示「白金及以上」这类文案
_LEVEL_BY_WEIGHT = (
    (50, "infinite"),
    (40, "world"),
    (30, "platinum"),
    (20, "gold"),
)


def _first_token(values: list[str]) -> str | None:
    for value in values:
        if value and value != ALL:
            return value
    return None


def _unix_to_iso(seconds: int | None) -> str | None:
    if seconds is None:
        return None
    return to_iso(datetime.fromtimestamp(int(seconds), tz=timezone.utc))


def _level_code(min_weight: int) -> str | None:
    for weight, code in _LEVEL_BY_WEIGHT:
        if int(min_weight or 0) >= weight:
            return code
    return None


def _summary_from(raw: Mapping[str, Any], title: str, discount: float, threshold: float) -> str:
    summary = str(raw.get("summary") or "").strip()
    if summary:
        return summary
    description = str(raw.get("description") or "").strip()
    if description:
        return description.splitlines()[0][:120]
    if threshold:
        return f"{title}：满 {threshold:g} 减 {discount:g}"
    return title


def to_public_activity(
    row: Mapping[str, Any],
    *,
    audience: str = "public",
    issuer_names: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """新表行 -> 公共活动 JSON（与旧 ``to_public_dict`` / ``to_member_dict`` 同形）。

    ``audience`` 为 ``member`` 时保留完整规则，``public`` 时按 ``LOCKED_FIELDS`` 清空。
    """

    normalized = coerce_activity_row(row)
    raw = normalized["raw_json"]
    issuer_names = issuer_names or {}

    # 契约里的枚举 token 统一大写，公共 payload 沿用旧数据的目录码（小写）
    bank_code = (_first_token(normalized["banks"]) or "").lower() or None
    network_code = (_first_token(normalized["networks"]) or "").lower() or None
    type_code = (_first_token(normalized["card_types"]) or "").lower() or None
    level_code = _level_code(normalized["min_level_weight"])
    card_codes = [token.lower() for token in normalized["product_ids"] if token and token != ALL]
    scenario = str(normalized.get("scenario") or raw.get("scenario") or "OTHER").lower()
    risk_level = str(normalized.get("risk_level") or raw.get("risk_level") or "LOW").lower()
    # 新表以 scenario 为准；旧 event_type_code 只在 raw_json 里做兼容兜底
    event_type_code = str(
        raw.get("event_type_code") or LEGACY_EVENT_BY_SCENARIO.get(scenario, "shopping")
    )
    activity_type = str(raw.get("activity_type") or "bank")
    urgency_code = str(raw.get("urgency_level_code") or "normal")
    created_at = parse_datetime(row.get("created_at")) or parse_datetime(
        _unix_to_iso(normalized["start_time"])
    )
    updated_at = parse_datetime(row.get("updated_at")) or created_at

    payload: dict[str, Any] = {
        "id": normalized["id"],
        "title": normalized["title"],
        "summary": _summary_from(raw, normalized["title"], normalized["discount_amount"], normalized["threshold_amount"]),
        "content": raw.get("content"),
        "source_url": raw.get("source_url"),
        "deep_link": raw.get("deep_link"),
        "landing_page_url": raw.get("landing_page_url"),
        "image_url": raw.get("image_url"),
        "image_asset_id": None,
        "activity_type": activity_type,
        "activity_type_label": ACTIVITY_TYPE_LABELS.get(activity_type, activity_type),
        "event_type_code": event_type_code,
        # 场景是新模型的主维度，详情页 kicker 优先显示它（更具体）
        "event_type_label": SCENARIO_LABELS.get(scenario) or EVENT_TYPE_LABELS.get(event_type_code, event_type_code),
        "scenario": scenario,
        "scenario_label": SCENARIO_LABELS.get(scenario),
        "stack_group": normalized.get("stack_group"),
        "risk_level": risk_level,
        "risk_level_label": RISK_LEVEL_LABELS.get(risk_level),
        "need_location_change": bool(normalized.get("need_location_change")),
        "issuer_bank_code": bank_code,
        "issuer_bank_name": issuer_names.get((bank_code or "").lower()),
        "country_code": _first_token(normalized["countries"]),
        # 旧字段展示的是地区码，这里给中文名，避免详情页出现「41」这种数字
        "region_code": _region_label(normalized["regions"]),
        "card_network_code": network_code,
        "card_network_label": CARD_NETWORK_LABELS.get(network_code) if network_code else None,
        "card_type_restriction": type_code,
        "card_type_restriction_label": CARD_TYPE_LABELS.get(type_code) if type_code else None,
        "card_level_requirement": level_code,
        "card_level_requirement_label": CARD_LEVEL_LABELS.get(level_code) if level_code else None,
        "source_type": raw.get("source_type"),
        "source_note": raw.get("source_note"),
        "reward_detail": raw.get("reward_detail") or (f"满 {normalized['threshold_amount']:g} 减 {normalized['discount_amount']:g}" if normalized["threshold_amount"] else f"约 {normalized['discount_amount']:g} 元"),
        "estimated_value_amount": normalized["discount_amount"],
        "claim_reminder_enabled": 0,
        "claim_delay_days": None,
        "claim_release_time": None,
        "claim_notify_at": None,
        "claim_starts_at": None,
        "claim_note": None,
        "participation_condition": raw.get("participation_condition"),
        "participation_steps": raw.get("participation_steps"),
        "risk_tip": raw.get("risk_tip"),
        "value_score": raw.get("value_score"),
        "urgency_level_code": urgency_code,
        "urgency_level_label": URGENCY_LEVEL_LABELS.get(urgency_code, urgency_code),
        "tags": raw.get("tags"),
        "card_codes": card_codes,
        "submission_source": str(raw.get("submission_source") or "activity_import"),
        "start_at": _unix_to_iso(normalized["start_time"]),
        "end_at": _unix_to_iso(normalized["end_time"]),
        "lifecycle_status": int(LifecycleStatus.ONLINE),
        "lifecycle_status_label": LIFECYCLE_STATUS_LABELS[LifecycleStatus.ONLINE],
        "verification_status": int(VerificationStatus.VALID),
        "verification_status_label": "valid",
        "review_note": None,
        "created_by": str(raw.get("created_by") or "import"),
        "reviewed_by": None,
        "published_at": None,
        "offline_at": None,
        "deleted_at": None,
        "created_at": to_iso(created_at),
        "updated_at": to_iso(updated_at),
        "has_full_access": audience == "member",
    }

    if audience != "member":
        for field_name in LOCKED_FIELDS:
            payload[field_name] = None
    return payload


def _region_label(regions: list[str]) -> str | None:
    token = _first_token(regions)
    if token is None:
        return None
    return region_label(token) or token
