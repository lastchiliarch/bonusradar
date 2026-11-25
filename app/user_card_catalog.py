from __future__ import annotations

import re
from typing import Any


USER_CARD_TYPE_OPTIONS = [
    {"code": "credit", "label": "信用卡"},
    {"code": "debit", "label": "借记卡"},
]

USER_CARD_BANK_OPTIONS = [
    {"code": "cmb_cn", "label": "招商银行", "aliases": ["招行", "招商", "CMB"]},
    {"code": "citic_cn", "label": "中信银行", "aliases": ["中信", "CITIC"]},
    {"code": "boc_cn", "label": "中国银行", "aliases": ["中行", "BOC"]},
    {"code": "bea_hk", "label": "香港东亚银行", "aliases": ["东亚", "东亚银行", "BEA", "Bank of East Asia", "BEA HK"]},
    {"code": "hsbc_cn", "label": "汇丰中国", "aliases": ["中国汇丰", "HSBC CN", "HSBC China"]},
    {"code": "hsbc_hk", "label": "香港汇丰", "aliases": ["汇丰香港", "HSBC HK", "HSBC Hong Kong"]},
]

USER_CARD_NETWORK_OPTIONS = [
    {"code": "unionpay", "label": "银联"},
    {"code": "visa", "label": "Visa"},
    {"code": "mastercard", "label": "Mastercard"},
    {"code": "amex", "label": "American Express"},
]

USER_CARD_PRODUCT_OPTIONS = [
    {"code": "cmb_classic", "label": "招行经典白金信用卡", "issuer_bank_code": "cmb_cn", "card_network_code": "visa", "aliases": ["招商经典白", "招行经典白"]},
    {"code": "citic_debit", "label": "中信借记卡", "issuer_bank_code": "citic_cn", "card_network_code": "unionpay", "aliases": ["中信储蓄卡"]},
    {"code": "boc_air", "label": "中银航空联名卡", "issuer_bank_code": "boc_cn", "card_network_code": "mastercard", "aliases": ["中国银行航空卡"]},
    {"code": "hsbc_premier", "label": "汇丰卓越理财信用卡", "issuer_bank_code": "hsbc_cn", "card_network_code": "mastercard", "aliases": ["汇丰卓越", "HSBC Premier"]},
    {"code": "hsbc_travel", "label": "汇丰旅行信用卡", "issuer_bank_code": "hsbc_cn", "card_network_code": "visa", "aliases": ["汇丰旅行卡", "HSBC Travel"]},
    {"code": "hsbc_travel_signature", "label": "汇丰 Travel Signature 信用卡", "issuer_bank_code": "hsbc_cn", "card_network_code": "visa", "aliases": ["汇丰 Travel Signature", "汇丰旅行 Signature", "HSBC Travel Signature"]},
    {"code": "hsbc_pulse_hk", "label": "汇丰 Pulse 信用卡", "issuer_bank_code": "hsbc_hk", "card_network_code": "mastercard", "aliases": ["汇丰 Pulse", "汇丰Pulse", "Pulse 卡", "HSBC Pulse"]},
]

USER_CARD_LEVEL_OPTIONS_BY_NETWORK = {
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

USER_CARD_LEVEL_OPTIONS = [
    item
    for network_items in USER_CARD_LEVEL_OPTIONS_BY_NETWORK.values()
    for item in network_items
]

USER_CARD_TYPE_LABELS = {item["code"]: item["label"] for item in USER_CARD_TYPE_OPTIONS}
USER_CARD_LEVEL_LABELS = {item["code"]: item["label"] for item in USER_CARD_LEVEL_OPTIONS}
USER_CARD_BANK_LABELS = {item["code"]: item["label"] for item in USER_CARD_BANK_OPTIONS}
USER_CARD_NETWORK_LABELS = {item["code"]: item["label"] for item in USER_CARD_NETWORK_OPTIONS}
USER_CARD_PRODUCT_LABELS = {item["code"]: item["label"] for item in USER_CARD_PRODUCT_OPTIONS}
USER_CARD_LEVEL_LABELS_BY_NETWORK = {
    code: {item["code"]: item["label"] for item in items}
    for code, items in USER_CARD_LEVEL_OPTIONS_BY_NETWORK.items()
}


def _lookup_key(value: str | None) -> str:
    if value is None:
        return ""
    return re.sub(r"[\s_\-/（）()]+", "", value.strip().casefold())


def normalize_alias_text(value: str | None) -> str:
    return _lookup_key(value)


def _build_alias_index(options: list[dict[str, Any]]) -> dict[str, str]:
    index: dict[str, str] = {}
    for item in options:
        code = item["code"]
        for value in (code, item.get("label"), *(item.get("aliases") or [])):
            key = _lookup_key(value)
            if key:
                index[key] = code
    return index


USER_CARD_BANK_ALIAS_INDEX = _build_alias_index(USER_CARD_BANK_OPTIONS)
USER_CARD_NETWORK_ALIAS_INDEX = _build_alias_index(USER_CARD_NETWORK_OPTIONS)
USER_CARD_PRODUCT_ALIAS_INDEX = _build_alias_index(USER_CARD_PRODUCT_OPTIONS)


def normalize_user_card_bank_code(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return USER_CARD_BANK_ALIAS_INDEX.get(_lookup_key(stripped), stripped)


def normalize_user_card_network_code(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return USER_CARD_NETWORK_ALIAS_INDEX.get(_lookup_key(stripped), stripped)


def normalize_user_card_product_code(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return USER_CARD_PRODUCT_ALIAS_INDEX.get(_lookup_key(stripped), stripped)


def user_card_metadata() -> dict[str, Any]:
    return {
        "banks": USER_CARD_BANK_OPTIONS,
        "networks": USER_CARD_NETWORK_OPTIONS,
        "products": USER_CARD_PRODUCT_OPTIONS,
        "card_types": USER_CARD_TYPE_OPTIONS,
        "levels_by_network": USER_CARD_LEVEL_OPTIONS_BY_NETWORK,
    }


def is_supported_user_card_type(code: str | None) -> bool:
    return code in USER_CARD_TYPE_LABELS


def is_supported_user_card_network(code: str | None) -> bool:
    return code in USER_CARD_NETWORK_LABELS


def is_supported_user_card_level_for_network(network_code: str | None, level_code: str | None) -> bool:
    if not network_code or not level_code:
        return False
    return level_code in USER_CARD_LEVEL_LABELS_BY_NETWORK.get(network_code, {})


def get_user_card_bank_label(code: str | None) -> str | None:
    if code is None:
        return None
    return USER_CARD_BANK_LABELS.get(code, code)


def get_user_card_network_label(code: str | None) -> str | None:
    if code is None:
        return None
    return USER_CARD_NETWORK_LABELS.get(code, code)


def get_user_card_product_label(code: str | None) -> str | None:
    if code is None:
        return None
    return USER_CARD_PRODUCT_LABELS.get(code, code)


def get_user_card_type_label(code: str | None) -> str | None:
    if code is None:
        return None
    return USER_CARD_TYPE_LABELS.get(code, code)


def get_user_card_level_label(network_code: str | None, level_code: str | None) -> str | None:
    if level_code is None:
        return None
    return USER_CARD_LEVEL_LABELS_BY_NETWORK.get(network_code or "", {}).get(
        level_code,
        USER_CARD_LEVEL_LABELS.get(level_code, level_code),
    )
