"""activity 行的写入契约。

这里是「线报 → 结构化行」的**唯一入口**。填充逻辑（人工后台、LLM 抽取、
群消息解析）只需要产出本文件定义的 dict，不必关心索引如何构建。

约定：
* 所有 ``*_regions`` / ``banks`` / ``product_ids`` 等集合字段都是 **list[str]**，
  通配用 ``["ALL"]``，**不允许空数组**（空数组在 tantivy 里不产生 term，
  查询会静默 0 命中）。
* 地区的三个字段对应三个约束主体，不可互换：
  ``issue_regions`` = 卡在哪发，``regions`` = 人在哪，``merchant_regions`` = 店在哪。
* 时间一律 unix 秒。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from .models import RISK_LEVEL_OPTIONS, SCENARIO_OPTIONS
from .regions import is_region_code

ALL = "ALL"

#: 集合字段 -> 默认值（缺省即通配）
LIST_FIELDS: dict[str, str] = {
    "merchants": ALL,
    "countries": "CN",
    "regions": ALL,
    "issue_regions": ALL,
    "merchant_regions": ALL,
    "banks": ALL,
    "networks": ALL,
    "card_types": ALL,
    "product_ids": ALL,
}

REQUIRED_FIELDS = ("id", "title", "start_time", "end_time")

AUDIENCE_OPTIONS = ("ALL", "NEW", "EXISTING", "INVITE_ONLY")
SCENARIO_CODES = tuple(item["code"].upper() for item in SCENARIO_OPTIONS)
RISK_LEVEL_CODES = tuple(item["code"].upper() for item in RISK_LEVEL_OPTIONS)
QUOTA_STATUS_OPTIONS = ("UNKNOWN", "FRESH", "TIGHT", "GONE")
FREQUENCY_OPTIONS = ("DAILY", "WEEKLY", "MONTHLY", "CAMPAIGN", "ONCE")
REWARD_FORM_OPTIONS = (
    "DISCOUNT",
    "CASHBACK",
    "INSTANT_DISCOUNT",
    "THRESHOLD_DISCOUNT",
    "POINTS",
    "MILES",
    "COUPON",
    "LOTTERY",
    "GIFT",
)

#: 做地区码校验的字段（``countries`` 是国家码，单独按长度校验）
REGION_FIELDS = ("regions", "issue_regions", "merchant_regions")
COUNTRY_FIELD = "countries"

#: 地区 token：``ALL`` 或 GB/T 2260 的省级(2 位)/市级(4 位)码，白名单见 ``app/regions``
MIN_REGION_TOKEN_LEN = 2
MAX_REGION_TOKEN_LEN = 12


class ActivityRowError(ValueError):
    """行数据不满足契约。"""


@dataclass(frozen=True)
class RejectedRow:
    """一条没通过校验的行，带上全部错误原因。

    填充流程应当把它写进 ``activity_rejected`` 表，而不是丢掉——静默丢弃会让
    「活动明明填了却没上线」变成一个无法排查的故障。
    """

    payload: Mapping[str, Any]
    errors: tuple[str, ...]


def _as_list(value: Any, default: str) -> list[str]:
    """把 JSON 列（可能是 str）、list、None 统一成大写去空的 list[str]。"""
    if value is None or value == "":
        return [default]
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return [default]
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            return [text.upper()]
        value = parsed
    if isinstance(value, (list, tuple, set)):
        items = [str(v).strip().upper() for v in value if str(v).strip()]
        return items or [default]
    return [str(value).strip().upper()]


def _as_dict(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return {}
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            return {"description": value}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _scalar(value: Any) -> Any:
    """枚举列在契约里是单值，但 ``coerce_activity_row`` 会把 audience/quota_status
    包成 list；从库里读回来再校验时要能接受这两种形状。"""

    if isinstance(value, (list, tuple)):
        return value[0] if value else None
    return value


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value or "").strip().lower() in {"1", "true", "yes", "y", "是"}


def _as_enum(value: Any, options: tuple[str, ...], default: str) -> str:
    token = str(_scalar(value) or default).strip().upper()
    if token not in options:
        return default
    return token


def validate_activity_row(row: Mapping[str, Any], *, require_id: bool = True) -> list[str]:
    """返回错误列表，空列表表示通过。供填充流程在入库前调用。"""
    errors: list[str] = []
    for name in REQUIRED_FIELDS:
        if name == "id" and not require_id:
            continue
        if row.get(name) in (None, ""):
            errors.append(f"{name}: 必填")

    if require_id:
        try:
            int(row["id"])
        except (KeyError, TypeError, ValueError):
            errors.append("id: 必须是整数")

    for name in ("start_time", "end_time"):
        try:
            int(row[name])
        except (KeyError, TypeError, ValueError):
            errors.append(f"{name}: 必须是 unix 秒整数")
    else:
        try:
            if int(row["start_time"]) >= int(row["end_time"]):
                errors.append("end_time: 必须晚于 start_time")
        except (KeyError, TypeError, ValueError):
            pass

    for name, default in LIST_FIELDS.items():
        raw = row.get(name)
        if isinstance(raw, (list, tuple)) and not raw:
            errors.append(f"{name}: 不允许空数组，请用 ['{default}']")
            continue
        if name in REGION_FIELDS:
            for token in _as_list(raw, default):
                if ALL == token:
                    continue
                if not is_region_code(token):
                    errors.append(
                        f"{name}: 非法地区码 {token!r}（需要 GB/T 2260 省 2 位 / 市 4 位）"
                    )
        elif name == COUNTRY_FIELD:
            for token in _as_list(raw, default):
                if ALL == token:
                    continue
                if not (MIN_REGION_TOKEN_LEN <= len(token) <= MAX_REGION_TOKEN_LEN):
                    errors.append(f"{name}: 非法国家码 {token!r}")

    for name, options in (
        ("audience", AUDIENCE_OPTIONS),
        ("quota_status", QUOTA_STATUS_OPTIONS),
        ("frequency", FREQUENCY_OPTIONS),
        ("reward_form", REWARD_FORM_OPTIONS),
        ("scenario", SCENARIO_CODES),
        ("risk_level", RISK_LEVEL_CODES),
    ):
        token = str(_scalar(row.get(name)) or "").strip().upper()
        if token and token not in options:
            errors.append(f"{name}: 必须是 {options} 之一，收到 {token!r}")

    for name in ("threshold_amount", "discount_amount", "discount_max", "monthly_value"):
        raw = row.get(name)
        if raw is None:
            continue
        try:
            if float(raw) < 0:
                errors.append(f"{name}: 不能为负")
        except (TypeError, ValueError):
            errors.append(f"{name}: 必须是数字")

    stack_group = row.get("stack_group")
    if stack_group not in (None, "") and len(str(stack_group).strip()) > 64:
        errors.append("stack_group: 最长 64 个字符")

    level = row.get("min_level_weight")
    if level is not None:
        try:
            if not 0 <= int(level) <= 100:
                errors.append("min_level_weight: 应在 0~100")
        except (TypeError, ValueError):
            errors.append("min_level_weight: 必须是整数")

    return errors


def coerce_activity_row(row: Mapping[str, Any], now: int | None = None) -> dict[str, Any]:
    """把任意来源的一行数据规范成引擎可消费的结构。缺必填字段抛 ActivityRowError。"""
    errors = validate_activity_row(row)
    if errors:
        raise ActivityRowError("; ".join(errors))

    doc_id = int(row["id"])
    threshold = round(float(row.get("threshold_amount") or 0), 2)
    reward = round(float(row.get("discount_amount") or 0), 2)

    monthly = row.get("monthly_value")
    if monthly is None:
        times = max(int(row.get("max_times") or 1), 1)
        factor = {"DAILY": 30, "WEEKLY": 4}.get(
            _as_enum(row.get("frequency"), FREQUENCY_OPTIONS, "ONCE"), 1
        )
        monthly = reward * times * factor
    monthly = round(float(monthly), 2)

    return {
        "id": doc_id,
        "group_id": str(row.get("group_id") or doc_id),
        "title": str(row["title"]).strip(),
        "status": int(row.get("status", 1) or 0),
        # 三个地区约束，语义不同不可互换
        "issue_regions": _as_list(row.get("issue_regions"), ALL),
        "regions": _as_list(row.get("regions"), ALL),
        "merchant_regions": _as_list(row.get("merchant_regions"), ALL),
        "merchants": _as_list(row.get("merchants"), ALL),
        "countries": _as_list(row.get("countries"), "CN"),
        "banks": _as_list(row.get("banks"), ALL),
        "networks": _as_list(row.get("networks"), ALL),
        "card_types": _as_list(row.get("card_types"), ALL),
        "product_ids": _as_list(row.get("product_ids"), ALL),
        # 索引用的是多值字段，单值也要包成 list，否则遍历字符串会被按字符拆开
        "audience": [_as_enum(row.get("audience"), AUDIENCE_OPTIONS, "ALL")],
        "quota_status": [_as_enum(row.get("quota_status"), QUOTA_STATUS_OPTIONS, "UNKNOWN")],
        # P2：场景 / 叠加组 / 风险 / 可改定位。枚举拼错会报错，不静默降级。
        "scenario": _as_enum(row.get("scenario"), SCENARIO_CODES, "OTHER"),
        "stack_group": str(row.get("stack_group") or "").strip()[:64] or None,
        "risk_level": _as_enum(row.get("risk_level"), RISK_LEVEL_CODES, "LOW"),
        "need_location_change": _as_bool(row.get("need_location_change")),
        "min_level_weight": int(row.get("min_level_weight") or 0),
        "threshold_amount": threshold,
        "discount_amount": reward,
        "discount_max": round(float(row.get("discount_max") or reward), 2),
        "monthly_value": monthly,
        "reward_form": _as_enum(row.get("reward_form"), REWARD_FORM_OPTIONS, "DISCOUNT").lower(),
        "frequency": _as_enum(row.get("frequency"), FREQUENCY_OPTIONS, "ONCE").lower(),
        "max_times": max(int(row.get("max_times") or 1), 1),
        "start_time": int(row["start_time"]),
        "end_time": int(row["end_time"]),
        "raw_json": _as_dict(row.get("raw_json")),
    }


def split_valid_rows(
    rows: Iterable[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], list[RejectedRow]]:
    """一次分出「可入库」和「被拒」两类，被拒的带全部错误原因。"""
    valid: list[dict[str, Any]] = []
    rejected: list[RejectedRow] = []
    for row in rows:
        errors = validate_activity_row(row)
        if errors:
            rejected.append(RejectedRow(payload=dict(row), errors=tuple(errors)))
            continue
        valid.append(coerce_activity_row(row))
    return valid, rejected
