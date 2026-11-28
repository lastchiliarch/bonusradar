"""旧表 ``wool_activities`` -> 新表 ``activity`` 的双写桥（迁移期）。

审核流程（用户投稿、人工核验、上下线）仍在旧表，但公共页与索引只认新表。
所以「上线」时把旧活动按契约映射一行写进新表，「下线/删除」时把新表行置为下架：

* **id 复用旧活动 id**：公共详情链接、索引 id 与旧链接保持一致；
* 新表行带 ``raw_json.bridge = "legacy_wool"`` 标记：只有桥接行允许被再次覆盖，
  避免发布旧活动时把运营导入的新表行（同 id）冲掉；
* 旧表没有的字段（地区、精确门槛）一律放宽（``["ALL"]`` / 0），宁可多匹配也不漏；
* 桥接失败只记日志，不能让审核/发布流程失败。

历史数据用 ``python -m app.main sync-legacy-activities`` 一次性回填。
"""

from __future__ import annotations

import json
from typing import Any, Mapping

from .activity_row import ALL
from .models import Activity

BRIDGE_MARKER = "legacy_wool"

#: 旧 event_type_code -> 新 scenario（1 个版本的过渡映射）
_SCENARIO_BY_EVENT = {
    "cashback": "shopping",
    "lottery": "other",
    "points": "miles_points",
    "welcome_bonus": "welcome",
    "spend_target": "shopping",
    "travel": "travel",
    "shopping": "shopping",
}

#: 旧 event_type_code -> 新 reward_form
_REWARD_BY_EVENT = {
    "cashback": "cashback",
    "lottery": "lottery",
    "points": "points",
    "welcome_bonus": "gift",
    "spend_target": "threshold_discount",
    "travel": "cashback",
    "shopping": "instant_discount",
}

#: 卡等级码 -> 匹配权重（与 activity_query.LEVEL_WEIGHTS 一致）
_LEVEL_WEIGHT = {
    "standard": 10,
    "classic": 10,
    "green": 10,
    "gold": 20,
    "platinum": 30,
    "diamond": 30,
    "world": 40,
    "signature": 40,
    "world_elite": 50,
    "infinite": 50,
    "centurion": 50,
}


def _bridge_raw_json(row: Mapping[str, Any]) -> dict[str, Any]:
    raw = row.get("raw_json")
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def is_bridge_row(row: Mapping[str, Any] | None) -> bool:
    if row is None:
        return False
    return _bridge_raw_json(row).get("bridge") == BRIDGE_MARKER


def _countries(activity: Activity, issuer_country: str | None) -> list[str]:
    code = (activity.country_code or issuer_country or "CN").strip().upper()
    if code in {"", ALL, "GLOBAL"}:
        return [ALL]
    return [code]


def legacy_activity_to_row(
    activity: Activity,
    *,
    issuer_country: str | None = None,
    status: int = 1,
) -> dict[str, Any]:
    """把旧 ``Activity`` 映射成新表契约行（未校验；调用方负责 upsert）。"""

    event_type = (activity.event_type_code or "").strip().lower()
    discount = float(activity.estimated_value_amount or 0)
    product_ids = [str(code).upper() for code in (activity.card_codes or [])] or [ALL]
    issuer = (activity.issuer_bank_code or "").strip().upper() or ALL
    network = (activity.card_network_code or "").strip().upper() or ALL
    card_type = (activity.card_type_restriction or "").strip().upper() or ALL
    level_weight = _LEVEL_WEIGHT.get((activity.card_level_requirement or "").strip().lower(), 0)

    raw_json: dict[str, Any] = {
        "bridge": BRIDGE_MARKER,
        "description": activity.content or activity.summary,
        "summary": activity.summary,
        "reward_detail": activity.reward_detail,
        "participation_condition": activity.participation_condition,
        "participation_steps": activity.participation_steps,
        "risk_tip": activity.risk_tip,
        "source_url": activity.source_url,
        "deep_link": activity.deep_link,
        "landing_page_url": activity.landing_page_url,
        "image_url": activity.image_url,
        "activity_type": activity.activity_type,
        "event_type_code": activity.event_type_code,
        "urgency_level_code": activity.urgency_level_code,
        "tags": activity.tags,
        "source_type": activity.source_type,
        "submission_source": activity.submission_source,
        "created_by": activity.created_by,
        "legacy_id": activity.id,
    }

    return {
        "id": activity.id,
        "group_id": str(activity.id),
        "title": activity.title,
        "status": int(status),
        # 旧表没有可信的地区码，一律放宽；精确地区活动应由新表导入
        "merchants": [ALL],
        "countries": _countries(activity, issuer_country),
        "regions": [ALL],
        "issue_regions": [ALL],
        "merchant_regions": [ALL],
        "banks": [issuer],
        "networks": [network],
        "card_types": [card_type],
        "product_ids": product_ids,
        "min_level_weight": level_weight,
        "threshold_amount": 0.0,
        "discount_amount": discount,
        "discount_max": discount,
        "monthly_value": discount,
        "reward_form": _REWARD_BY_EVENT.get(event_type, "instant_discount"),
        "frequency": "once",
        "max_times": 1,
        "audience": "all",
        "scenario": _SCENARIO_BY_EVENT.get(event_type, "other"),
        "stack_group": None,
        "risk_level": "low",
        "need_location_change": False,
        "quota_status": "unknown",
        "start_time": int(activity.start_at.timestamp()),
        "end_time": int(activity.end_at.timestamp()),
        "raw_json": raw_json,
    }
