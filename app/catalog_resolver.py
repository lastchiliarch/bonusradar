"""卡目录名称解析：把 LLM 抽出的银行/卡名对齐到已有目录，缺失的生成创建计划。

LLM 经常输出「建行」「龙卡白」这类简称，而不是 `ccb` / `ccb_platinum`。
这里做三件事：
1. 银行简称/全名 -> issuer code（先匹配已有，歧义时报错而不是猜）；
2. 卡名/简称 -> 已有卡产品（exact -> contains -> 相似度）；
3. 都没有 -> 生成新的 issuer/product 计划（code 带稳定哈希，alias 保留中文名）。
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any, Iterable

from .models import (
    CARD_LEVEL_OPTIONS_BY_NETWORK,
    CARD_NETWORK_LABELS,
    CARD_TYPE_LABELS,
    CardProduct,
    Issuer,
)

#: 常见简称 -> issuer code。只放无歧义的；汇丰/中银这类靠国家过滤。
BANK_ALIASES: dict[str, str] = {
    "工行": "icbc", "工商": "icbc", "工商银行": "icbc", "icbc": "icbc",
    "建行": "ccb", "建设": "ccb", "建设银行": "ccb", "ccb": "ccb",
    "农行": "abc", "农业": "abc", "农业银行": "abc", "abc": "abc",
    "中行": "boc", "中国银行": "boc", "boc": "boc",
    "交行": "bocom", "交通": "bocom", "交通银行": "bocom",
    "招行": "cmb", "招商": "cmb", "招商银行": "cmb",
    "中信": "citic", "中信银行": "citic",
    "浦发": "spdb", "浦发银行": "spdb",
    "民生": "cmbc", "民生银行": "cmbc",
    "光大": "ceb", "光大银行": "ceb",
    "兴业": "cib", "兴业银行": "cib",
    "平安": "pab", "平安银行": "pab",
    "邮储": "psbc", "邮储银行": "psbc", "邮政储蓄": "psbc",
    "广发": "cgb", "广发银行": "cgb",
    "华夏": "hxb", "华夏银行": "hxb",
    "上海银行": "bosc", "上行": "bosc",
    "宁波银行": "nbcb", "宁波": "nbcb",
    "江苏银行": "jsbank", "江苏": "jsbank",
    "长沙银行": "csbank", "长沙": "csbank",
    "武汉农商行": "whrcb", "武汉农商": "whrcb", "武汉农村商业银行": "whrcb",
    "汇丰中国": "hsbc", "汇丰银行（中国）": "hsbc",
    "汇丰香港": "hsbc", "香港汇丰": "hsbc", "香港汇丰银行": "hsbc",
    "渣打香港": "scb", "渣打": "scb",
    "中银香港": "boc",
    "东亚": "bea", "东亚银行": "bea",
    "花旗香港": "citi", "花旗": "citi",
    "运通香港": "amex", "美国运通香港": "amex",
    "汇立": "welab", "汇立银行": "welab", "welab": "welab", "welab bank": "welab",
    "浙商": "czb", "浙商银行": "czb",
    "北京银行": "bob", "京行": "bob",
}

#: 这些「卡名」不是具体卡：模型经常把「信用卡/借记卡」当卡产品输出，
#: 自动建目录会造出一张谁都匹配不上的幽灵卡（hash 都一样），一律退化成 ALL。
GENERIC_PRODUCT_TOKENS: frozenset[str] = frozenset(
    {
        "信用卡", "借记卡", "银行卡", "储蓄卡", "卡", "各类卡", "任意卡", "所有卡",
        "全部卡", "不限卡", "通用", "任意", "所有",
    }
)


#: 模型经常把「卡等级/卡组织名」当卡产品输出（Visa Infinite、万事达世界之极…）。
#: 这些不是卡产品，应该转成 networks + min_level_weight，作品卡产品用 ALL。
LEVEL_TOKENS: dict[str, tuple[str, str]] = {
    # token（归一化后）: (network, level_code)
    "visainfinite": ("visa", "infinite"),
    "无限卡": ("visa", "infinite"),
    "visasignature": ("visa", "signature"),
    "御尊卡": ("visa", "signature"),
    "visaplatinum": ("visa", "platinum"),
    "白金卡": ("visa", "platinum"),
    "worldelite": ("mastercard", "world_elite"),
    "世界之极": ("mastercard", "world_elite"),
    "万事达世界之极": ("mastercard", "world_elite"),
    "worldmastercard": ("mastercard", "world"),
    "万事达世界卡": ("mastercard", "world"),
    "mastercardworld": ("mastercard", "world"),
}

#: level_code → 权重（与 level_for_weight 的分档一致）
LEVEL_WEIGHTS: dict[str, int] = {
    "infinite": 50,
    "world_elite": 50,
    "centurion": 50,
    "signature": 40,
    "world": 40,
    "diamond": 40,
    "platinum": 30,
    "gold": 20,
    "classic": 0,
    "standard": 0,
    "green": 0,
}


def level_from_token(name: str) -> tuple[str, str] | None:
    """把「Visa Infinite / 万事达世界之极」这类 token 解析成 (network, level_code)。"""

    token = normalize_name(str(name or ""))
    if not token:
        return None
    if token in LEVEL_TOKENS:
        return LEVEL_TOKENS[token]
    compact = token.replace(" ", "")
    return LEVEL_TOKENS.get(compact)


def is_generic_product(name: str) -> bool:
    """「信用卡」「借记卡」这种不是卡产品，应该按 ALL 处理。"""

    token = str(name or "").strip()
    if not token:
        return True
    return normalize_name(token) in {normalize_name(item) for item in GENERIC_PRODUCT_TOKENS}

#: 中文简称 -> 英文银行 code（不带国家后缀）；新建发卡行时优先用它
ENGLISH_BANK_CODES: dict[str, str] = {
    "工行": "icbc", "工商": "icbc", "工商银行": "icbc", "中国工商银行": "icbc",
    "建行": "ccb", "建设": "ccb", "建设银行": "ccb", "中国建设银行": "ccb",
    "农行": "abc", "农业": "abc", "农业银行": "abc", "中国农业银行": "abc",
    "中行": "boc", "中国银行": "boc",
    "交行": "bocom", "交通": "bocom", "交通银行": "bocom",
    "招行": "cmb", "招商": "cmb", "招商银行": "cmb",
    "中信": "citic", "中信银行": "citic",
    "浦发": "spdb", "浦发银行": "spdb",
    "民生": "cmbc", "民生银行": "cmbc",
    "光大": "ceb", "光大银行": "ceb",
    "兴业": "cib", "兴业银行": "cib",
    "平安": "pab", "平安银行": "pab",
    "邮储": "psbc", "邮储银行": "psbc", "邮政储蓄": "psbc",
    "广发": "cgb", "广发银行": "cgb",
    "华夏": "hxb", "华夏银行": "hxb",
    "上海银行": "bosc", "上行": "bosc",
    "宁波银行": "nbcb", "宁波": "nbcb",
    "江苏银行": "jsbank", "江苏": "jsbank",
    "长沙银行": "csbank", "长沙": "csbank",
    "武汉农商行": "whrcb", "武汉农商": "whrcb", "武汉农村商业银行": "whrcb",
    "汇丰中国": "hsbc", "汇丰银行（中国）": "hsbc",
    "汇丰香港": "hsbc", "香港汇丰": "hsbc", "香港汇丰银行": "hsbc",
    "渣打香港": "scb", "渣打": "scb",
    "中银香港": "boc",
    "东亚": "bea", "东亚银行": "bea",
    "花旗香港": "citi", "花旗": "citi",
    "运通香港": "amex", "美国运通香港": "amex",
    "汇立": "welab", "汇立银行": "welab", "welab": "welab", "welab bank": "welab",
    "浙商": "czb", "浙商银行": "czb",
    "北京银行": "bob", "京行": "bob",
}

#: 这些「卡名」不是具体卡：模型经常把「信用卡/借记卡」当卡产品输出，
#: 自动建目录会造出一张谁都匹配不上的幽灵卡（hash 都一样），一律退化成 ALL。
GENERIC_PRODUCT_TOKENS: frozenset[str] = frozenset(
    {
        "信用卡", "借记卡", "银行卡", "储蓄卡", "卡", "各类卡", "任意卡", "所有卡",
        "全部卡", "不限卡", "通用", "任意", "所有",
    }
)


#: 模型经常把「卡等级/卡组织名」当卡产品输出（Visa Infinite、万事达世界之极…）。
#: 这些不是卡产品，应该转成 networks + min_level_weight，作品卡产品用 ALL。
LEVEL_TOKENS: dict[str, tuple[str, str]] = {
    # token（归一化后）: (network, level_code)
    "visainfinite": ("visa", "infinite"),
    "无限卡": ("visa", "infinite"),
    "visasignature": ("visa", "signature"),
    "御尊卡": ("visa", "signature"),
    "visaplatinum": ("visa", "platinum"),
    "白金卡": ("visa", "platinum"),
    "worldelite": ("mastercard", "world_elite"),
    "世界之极": ("mastercard", "world_elite"),
    "万事达世界之极": ("mastercard", "world_elite"),
    "worldmastercard": ("mastercard", "world"),
    "万事达世界卡": ("mastercard", "world"),
    "mastercardworld": ("mastercard", "world"),
}

#: level_code → 权重（与 level_for_weight 的分档一致）
LEVEL_WEIGHTS: dict[str, int] = {
    "infinite": 50,
    "world_elite": 50,
    "centurion": 50,
    "signature": 40,
    "world": 40,
    "diamond": 40,
    "platinum": 30,
    "gold": 20,
    "classic": 0,
    "standard": 0,
    "green": 0,
}


def level_from_token(name: str) -> tuple[str, str] | None:
    """把「Visa Infinite / 万事达世界之极」这类 token 解析成 (network, level_code)。"""

    token = normalize_name(str(name or ""))
    if not token:
        return None
    if token in LEVEL_TOKENS:
        return LEVEL_TOKENS[token]
    compact = token.replace(" ", "")
    return LEVEL_TOKENS.get(compact)


def is_generic_product(name: str) -> bool:
    """「信用卡」「借记卡」这种不是卡产品，应该按 ALL 处理。"""

    token = str(name or "").strip()
    if not token:
        return True
    return normalize_name(token) in {normalize_name(item) for item in GENERIC_PRODUCT_TOKENS}

#: 无歧义、可以作为「汇丰」这类词的候选
_AMBIGUOUS = {"汇丰", "hsbc", "中银"}

_NORMALIZE_RE = re.compile(r"[\s（）()、,，.。·\-—_]+")
_SUFFIXES = ("股份有限公司", "有限公司", "银行", "信用卡", "白金卡", "金卡")


def normalize_name(value: Any) -> str:
    text = _NORMALIZE_RE.sub("", str(value or "")).lower()
    for suffix in _SUFFIXES:
        if text.endswith(suffix) and len(text) > len(suffix):
            text = text[: -len(suffix)]
    return text


@dataclass(frozen=True)
class BankResolution:
    code: str | None
    candidates: tuple[str, ...] = ()


def _issuer_variants(issuer: Issuer) -> set[str]:
    clean = _NORMALIZE_RE.sub("", str(issuer.name or "")).lower()
    variants = {clean}
    if clean.endswith("银行"):
        variants.add(clean[: -len("银行")])
    if clean.startswith("中国"):
        variants.add(clean[len("中国"):])
    if clean.endswith("中国") and len(clean) > 2:
        variants.add(clean[: -len("中国")])
    for item in list(variants):
        if item.endswith("银行"):
            variants.add(item[: -len("银行")])
    return {
        item
        for item in variants
        if len(item) >= 2 and item not in {"中国", "银行", "中国银行", "信用卡"}
    }


def _country_match(issuer: Issuer, countries: set[str]) -> bool:
    if not countries or "ALL" in countries:
        return True
    if not issuer.country_code:
        return True  # 多国家银行（如汇丰），具体国家在 card_products.country_code
    return issuer.country_code.upper() in countries


def resolve_bank(
    token: str,
    issuers: Iterable[Issuer],
    *,
    countries: Iterable[str] = (),
) -> BankResolution:
    """银行简称/全名 -> issuer code；多个候选时返回 candidates 让调用方报错。"""

    raw = str(token or "").strip()
    if not raw:
        return BankResolution(None)
    upper = raw.upper()
    issuer_list = list(issuers)
    for issuer in issuer_list:
        if issuer.code.upper() == upper:
            return BankResolution(issuer.code)

    alias = BANK_ALIASES.get(raw) or BANK_ALIASES.get(normalize_name(raw))
    if alias:
        matched = [
            issuer
            for issuer in issuer_list
            if issuer.code.lower() == alias.lower()
            and _country_match(issuer, {str(item).upper() for item in countries if str(item).strip()})
        ]
        if matched:
            return BankResolution(matched[0].code)
        return BankResolution(alias)

    needle = normalize_name(raw)
    countries_set = {str(item).upper() for item in countries if str(item).strip()}
    matches = [
        issuer
        for issuer in issuer_list
        if _country_match(issuer, countries_set)
        and any(needle and (needle in variant or variant in needle) for variant in _issuer_variants(issuer))
    ]
    if not matches and raw in _AMBIGUOUS:
        matches = [issuer for issuer in issuer_list if _country_match(issuer, countries_set)]

    codes = tuple(sorted({issuer.code for issuer in matches}))
    if len(codes) == 1:
        return BankResolution(codes[0])
    return BankResolution(None, codes)


def match_product(
    name: str,
    products: Iterable[CardProduct],
    *,
    issuer_codes: Iterable[str] = (),
    threshold: float = 0.72,
) -> CardProduct | None:
    """卡名 -> 已有卡产品；先精确，再包含，再相似度。"""

    raw = str(name or "").strip()
    if not raw:
        return None
    upper = raw.upper()
    issuer_filter = {code.upper() for code in issuer_codes if code}
    candidates = [
        product
        for product in products
        if not issuer_filter or product.issuer_code.upper() in issuer_filter
    ]
    for product in candidates:
        if product.code.upper() == upper:
            return product
    needle = normalize_name(raw)
    for product in candidates:
        if needle and needle == normalize_name(product.alias or product.display_name):
            return product
    for product in candidates:
        variants = {normalize_name(product.alias or ""), normalize_name(product.display_name or "")}
        if any(needle and (needle in variant or variant in needle) for variant in variants):
            return product
    best: tuple[float, CardProduct] | None = None
    for product in candidates:
        for variant in {normalize_name(product.alias or ""), normalize_name(product.display_name or "")}:
            if not variant:
                continue
            score = SequenceMatcher(None, needle, variant).ratio()
            if score >= threshold and (best is None or score > best[0]):
                best = (score, product)
    return best[1] if best else None


def auto_issuer_code(name: str) -> str:
    """新发卡行的 code：优先英文缩写（ccb），未知银行才用 bank_<hash>。"""

    raw = str(name or "").strip()
    english = ENGLISH_BANK_CODES.get(raw) or ENGLISH_BANK_CODES.get(normalize_name(raw))
    if english:
        return english
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:8]
    return f"bank_{digest}"


def auto_product_code(issuer_code: str, name: str) -> str:
    digest = hashlib.sha1(str(name).encode("utf-8")).hexdigest()[:8]
    return f"{issuer_code.lower()}_auto_{digest}"


def level_for_weight(weight: int | None, network_code: str | None) -> str | None:
    if not network_code or network_code not in CARD_LEVEL_OPTIONS_BY_NETWORK:
        return None
    options = [item["code"] for item in CARD_LEVEL_OPTIONS_BY_NETWORK[network_code]]
    weight = int(weight or 0)
    bands = {
        "unionpay": [(40, "diamond"), (30, "platinum"), (20, "gold"), (0, "standard")],
        "visa": [(50, "infinite"), (40, "signature"), (30, "platinum"), (20, "gold"), (0, "classic")],
        "mastercard": [(50, "world_elite"), (40, "world"), (30, "platinum"), (20, "gold"), (0, "standard")],
        "amex": [(50, "centurion"), (40, "platinum"), (30, "platinum"), (20, "gold"), (0, "green")],
    }.get(network_code, [])
    for minimum, code in bands:
        if weight >= minimum and code in options:
            return code
    return None


def single_network(networks: Iterable[str]) -> str | None:
    values = {str(value).strip().lower() for value in networks if str(value).strip().upper() != "ALL"}
    return values.pop() if len(values) == 1 and values else None


def single_card_type(card_types: Iterable[str]) -> str | None:
    values = {str(value).strip().lower() for value in card_types if str(value).strip().upper() != "ALL"}
    return values.pop() if len(values) == 1 and values else None
