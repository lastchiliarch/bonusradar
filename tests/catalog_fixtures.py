from __future__ import annotations

from typing import Any


NETWORKS = [
    ("unionpay", "银联"),
    ("visa", "Visa"),
    ("mastercard", "Mastercard"),
    ("amex", "American Express"),
]

BANKS = [
    ("cmb_cn", "招商银行", ["招行", "招商", "CMB"]),
    ("citic_cn", "中信银行", ["中信", "CITIC"]),
    ("boc_cn", "中国银行", ["中行", "BOC"]),
    ("bea_hk", "香港东亚银行", ["东亚", "东亚银行", "BEA", "Bank of East Asia", "BEA HK"]),
    ("hsbc_cn", "汇丰中国", ["中国汇丰", "HSBC CN", "HSBC China"]),
    ("hsbc_hk", "香港汇丰", ["汇丰香港", "HSBC HK", "HSBC Hong Kong"]),
    ("marriott", "Marriott", []),
]

PRODUCTS = [
    ("cmb_classic", "cmb_cn", "招行经典白金信用卡", "visa", "CN", "SH", "platinum", "credit", ["招商经典白", "招行经典白"]),
    ("citic_debit", "citic_cn", "中信借记卡", "unionpay", "CN", "BJ", None, "debit", ["中信储蓄卡"]),
    ("boc_air", "boc_cn", "中银航空联名卡", "mastercard", "CN", "SH", None, "credit", ["中国银行航空卡"]),
    ("hsbc_premier", "hsbc_cn", "汇丰卓越理财信用卡", "mastercard", "CN", None, None, "credit", ["汇丰卓越", "HSBC Premier"]),
    ("hsbc_travel", "hsbc_cn", "汇丰旅行信用卡", "visa", "CN", None, None, "credit", ["汇丰旅行卡", "HSBC Travel"]),
    ("hsbc_travel_cn", "hsbc_cn", "汇丰中国旅行信用卡", "visa", "CN", None, None, "credit", ["汇丰中国旅行卡"]),
    ("hsbc_travel_signature", "hsbc_cn", "汇丰 Travel Signature 信用卡", "visa", "CN", "SH", "signature", "credit", ["汇丰 Travel Signature", "汇丰旅行 Signature", "HSBC Travel Signature"]),
    ("hsbc_pulse_hk", "hsbc_hk", "汇丰 Pulse 信用卡", "mastercard", "CN", "HK", "platinum", "credit", ["汇丰 Pulse", "汇丰Pulse", "Pulse 卡", "HSBC Pulse"]),
    ("other_user", "cmb_cn", "其他测试卡", "visa", "CN", None, None, "credit", []),
]


def seed_test_card_catalog(repository: Any) -> None:
    for code, label in NETWORKS:
        repository.upsert_card_network(code, label)
    for code, label, aliases in BANKS:
        repository.upsert_card_issuer(code, label)
        for alias in aliases:
            repository.create_card_alias("issuer", code, alias, created_by="test")
    for code, issuer, label, network, country, region, level, card_type, aliases in PRODUCTS:
        repository.upsert_card_product(
            code,
            issuer,
            label,
            network,
            country_code=country,
            region_code=region,
            card_level_code=level,
            card_type_code=card_type,
        )
        for alias in aliases:
            repository.create_card_alias("product", code, alias, created_by="test")
