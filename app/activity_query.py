"""把仓储层的用户持卡映射成匹配引擎的输入，并组织接口返回。

这一层只做「翻译」，不含业务判断：
* 卡目录 -> ``UserCard``（网络/等级/卡种/国家从 ``card_products`` + ``issuers`` join 出来）
* 引擎返回 -> HTTP payload

地区资料来自两处，都是用户选填：

* ``users.province_code`` / ``users.city_code`` -> ``UserCard.regions``（人所在省市）
* ``user_cards.issue_region`` -> ``UserCard.issue_region``（这张卡在哪发）

未填时**不加对应约束**（放行），结果由引擎标 ``degraded`` 并给出原因
（``region_missing`` / ``issue_region_missing``）。漏报比误报更难被发现，
所以这里永远不能因为资料缺失就把活动静默过滤掉。
"""

from __future__ import annotations

from typing import Any, Iterable, Sequence

from .activity_matcher import MatchContext, UserCard

#: 卡等级 -> 权重。跨卡组织不可比，这里只做「大致的门槛序」：
#: 普卡 10 < 金卡 20 < 白金 30 < World/Signature 40 < WorldElite/Infinite/黑金 50
LEVEL_WEIGHTS: dict[str, int] = {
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

DEFAULT_LEVEL_WEIGHT = 20
DEFAULT_COUNTRY = "CN"


def build_user_cards(
    catalog_repository: Any,
    user_cards: Iterable[Any],
    user_regions: Sequence[str] = (),
) -> list[UserCard]:
    """把 ``user_cards`` 行 + 卡目录 + 用户所在地区 join 成引擎输入。

    ``user_regions`` 是 ``regions.user_region_candidates()`` 的结果（省、市），
    空元组表示用户没填地区 —— 引擎会放行并标 degraded。

    目录里查不到的卡直接跳过：目录允许缺失（``card_requests`` 会补），
    一条缺卡不该让整个查询失败，也不该让用户看到一条匹配不上的活动。
    """
    issuer_country: dict[str, str] = {}
    result: list[UserCard] = []
    for card in user_cards:
        product = catalog_repository.get_card_product(card.product_code)
        if product is None:
            continue
        issuer_code = product.issuer_code or ""
        country = (product.country_code or "").strip().upper()
        if not country:
            if issuer_code not in issuer_country:
                issuer = catalog_repository.get_issuer(issuer_code)
                issuer_country[issuer_code] = (issuer.country_code if issuer else None) or DEFAULT_COUNTRY
            country = issuer_country[issuer_code]
        result.append(
            UserCard(
                card_id=str(getattr(card, "id", "")),
                card_name=product.alias or product.display_name or card.product_code,
                country=country,
                regions=tuple(user_regions),
                bank=issuer_code,
                network=(product.network_code or "unionpay").upper(),
                card_type=(product.type_code or "credit").upper(),
                level_weight=LEVEL_WEIGHTS.get((product.level_code or "").lower(), DEFAULT_LEVEL_WEIGHT),
                product_id=product.code.upper(),
                issue_region=getattr(card, "issue_region", None),
            )
        )
    return result


def serialize_match_item(item: dict[str, Any]) -> dict[str, Any]:
    """单条命中结果的对外形状（详情页用），与列表项保持同一套字段。"""
    return _serialize_item(item)


def serialize_match_page(page: dict[str, Any]) -> dict[str, Any]:
    """引擎输出就是给前端的形状，这里只补一层类型收敛，方便后续换字段不破坏契约。"""
    return {
        "items": [_serialize_item(item) for item in page.get("items", [])],
        "total": int(page.get("total", 0)),
        "next_cursor": page.get("next_cursor"),
        "index_built_at": page.get("index_built_at"),
        "index_rows": int(page.get("index_rows", 0)),
    }


def _serialize_item(item: dict[str, Any]) -> dict[str, Any]:
    monthly = float(item.get("monthly_value") or 0)
    return {
        "group_id": item["group_id"],
        "activity_id": item["activity_id"],
        "title": item["title"],
        "threshold_amount": float(item.get("threshold_amount") or 0),
        "discount_amount": float(item.get("discount_amount") or 0),
        "discount_max": float(item.get("discount_max") or 0),
        "monthly_value": round(monthly, 2),
        "annual_value": round(monthly * 12, 2),
        "value_score": item.get("value_score"),
        "reward_form": item.get("reward_form"),
        "frequency": item.get("frequency"),
        "max_times": int(item.get("max_times") or 1),
        "tier_count": int(item.get("tier_count") or 1),
        "tiers": [
            {
                "activity_id": tier["activity_id"],
                "threshold_amount": float(tier.get("threshold_amount") or 0),
                "discount_amount": float(tier.get("discount_amount") or 0),
                "monthly_value": round(float(tier.get("monthly_value") or 0), 2),
                "value_score": tier.get("value_score"),
                "frequency": tier.get("frequency"),
                "max_times": int(tier.get("max_times") or 1),
                "confidence": tier.get("confidence"),
                "confidence_reasons": tier.get("confidence_reasons", []),
            }
            for tier in item.get("tiers", [])
        ],
        "matched_cards": item.get("matched_cards", []),
        "confidence": item.get("confidence"),
        "confidence_reasons": item.get("confidence_reasons", []),
        "merchant_regions": item.get("merchant_regions", []),
        "warnings": item.get("warnings", []),
        "detail": item.get("detail", ""),
    }


def build_context(
    cards: Sequence[UserCard],
    *,
    keyword: str | None = None,
    merchant: str | None = None,
    pay_amount: float | None = None,
    audience_tags: frozenset[str] | None = None,
) -> MatchContext:
    return MatchContext(
        cards=list(cards),
        keyword=keyword,
        merchant=merchant,
        pay_amount=pay_amount,
        audience_tags=audience_tags or frozenset({"EXISTING"}),
    )
