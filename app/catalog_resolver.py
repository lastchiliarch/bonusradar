"""卡目录名称解析：把 LLM 抽出的银行/卡名对齐到已有目录，缺失的生成创建计划。

LLM 经常输出「建行」「龙卡白」这类简称，而不是 `ccb_cn` / `ccb_platinum`。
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
    "工行": "icbc_cn", "工商": "icbc_cn", "工商银行": "icbc_cn", "icbc": "icbc_cn",
    "建行": "ccb_cn", "建设": "ccb_cn", "建设银行": "ccb_cn", "ccb": "ccb_cn",
    "农行": "abc_cn", "农业": "abc_cn", "农业银行": "abc_cn", "abc": "abc_cn",
    "中行": "boc_cn", "中国银行": "boc_cn", "boc": "boc_cn",
    "交行": "bocom_cn", "交通": "bocom_cn", "交通银行": "bocom_cn",
    "招行": "cmb_cn", "招商": "cmb_cn", "招商银行": "cmb_cn",
    "中信": "citic_cn", "中信银行": "citic_cn",
    "浦发": "spdb_cn", "浦发银行": "spdb_cn",
    "民生": "cmbc_cn", "民生银行": "cmbc_cn",
    "光大": "ceb_cn", "光大银行": "ceb_cn",
    "兴业": "cib_cn", "兴业银行": "cib_cn",
    "平安": "pab_cn", "平安银行": "pab_cn",
    "邮储": "psbc_cn", "邮储银行": "psbc_cn", "邮政储蓄": "psbc_cn",
    "广发": "cgb_cn", "广发银行": "cgb_cn",
    "华夏": "hxb_cn", "华夏银行": "hxb_cn",
    "上海银行": "bosc_cn", "上行": "bosc_cn",
    "宁波银行": "nbcb_cn", "宁波": "nbcb_cn",
    "江苏银行": "jsbank_cn", "江苏": "jsbank_cn",
    "长沙银行": "csbank_cn", "长沙": "csbank_cn",
    "武汉农商行": "whrcb_cn", "武汉农商": "whrcb_cn", "武汉农村商业银行": "whrcb_cn",
    "汇丰中国": "hsbc_cn", "汇丰银行（中国）": "hsbc_cn",
    "汇丰香港": "hsbc_hk", "香港汇丰": "hsbc_hk", "香港汇丰银行": "hsbc_hk",
    "渣打香港": "scb_hk", "渣打": "scb_hk",
    "中银香港": "boc_hk",
    "东亚": "bea_hk", "东亚银行": "bea_hk",
    "花旗香港": "citi_hk", "花旗": "citi_hk",
    "运通香港": "amex_hk", "美国运通香港": "amex_hk",
}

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
    "汇丰香港": "hsbc_hk", "香港汇丰": "hsbc_hk", "香港汇丰银行": "hsbc_hk",
    "渣打香港": "scb_hk", "渣打": "scb_hk",
    "中银香港": "boc_hk",
    "东亚": "bea_hk", "东亚银行": "bea_hk",
    "花旗香港": "citi_hk", "花旗": "citi_hk",
    "运通香港": "amex_hk", "美国运通香港": "amex_hk",
}

#: 无歧义、可以作为「汇丰」这类词的候选
_AMBIGUOUS = {"汇丰", "hsbc", "中银"}

#: code 的等价形式：ccb / ccb_cn / ccb_hk 都视为同一家银行的不同地区实体
_CODE_REGIONS = ("_cn", "_hk", "_us")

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
    return (issuer.country_code or "CN").upper() in countries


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

    # 英文缩写：ccb -> ccb_cn / ccb_hk / ccb
    if re.fullmatch(r"[A-Za-z0-9_]+", raw):
        base = raw.lower()
        for suffix in _CODE_REGIONS:
            if base.endswith(suffix):
                base = base[: -len(suffix)]
                break
        countries_set = {str(item).upper() for item in countries if str(item).strip()}
        matched = [
            issuer
            for issuer in issuer_list
            if issuer.code.lower() in {base, base + "_cn", base + "_hk", base + "_us"}
            and _country_match(issuer, countries_set)
        ]
        if matched:
            codes = tuple(sorted({issuer.code for issuer in matched}))
            return BankResolution(codes[0]) if len(codes) == 1 else BankResolution(None, codes)

    alias = BANK_ALIASES.get(raw) or BANK_ALIASES.get(normalize_name(raw))
    if alias:
        base = alias.lower()
        for suffix in _CODE_REGIONS:
            if base.endswith(suffix):
                base = base[: -len(suffix)]
                break
        matched = [
            issuer
            for issuer in issuer_list
            if issuer.code.lower() in {base, base + "_cn", base + "_hk", base + "_us"}
            and _country_match(issuer, {str(item).upper() for item in countries if str(item).strip()})
        ]
        if matched:
            codes = tuple(sorted({issuer.code for issuer in matched}))
            return BankResolution(codes[0]) if len(codes) == 1 else BankResolution(None, codes)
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
