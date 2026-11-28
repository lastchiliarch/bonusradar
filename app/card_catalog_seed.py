"""Seed data for the card catalog.

The catalog is the single source of truth for "which cards exist". Users can only
bind cards that are listed here; anything else goes to the card-request queue for
operations to review. Keep this list curated rather than clever.
"""

from __future__ import annotations

from typing import Any

from .models import CreateCardProductCommand, CreateIssuerCommand
from .repository import CatalogRepository

SEED_ISSUERS: list[dict[str, Any]] = [
    {"code": "cmb_cn", "name": "招商银行", "country_code": "CN"},
    {"code": "icbc_cn", "name": "工商银行", "country_code": "CN"},
    {"code": "ccb_cn", "name": "建设银行", "country_code": "CN"},
    {"code": "abc_cn", "name": "农业银行", "country_code": "CN"},
    {"code": "boc_cn", "name": "中国银行", "country_code": "CN"},
    {"code": "bocom_cn", "name": "交通银行", "country_code": "CN"},
    {"code": "citic_cn", "name": "中信银行", "country_code": "CN"},
    {"code": "spdb_cn", "name": "浦发银行", "country_code": "CN"},
    {"code": "cmbc_cn", "name": "民生银行", "country_code": "CN"},
    {"code": "ceb_cn", "name": "光大银行", "country_code": "CN"},
    {"code": "cib_cn", "name": "兴业银行", "country_code": "CN"},
    {"code": "pab_cn", "name": "平安银行", "country_code": "CN"},
    {"code": "hsbc_cn", "name": "汇丰银行（中国）", "country_code": "CN"},
    {"code": "hsbc_hk", "name": "香港汇丰银行", "country_code": "HK"},
    {"code": "scb_hk", "name": "渣打银行（香港）", "country_code": "HK"},
    {"code": "boc_hk", "name": "中银香港", "country_code": "HK"},
    {"code": "bea_hk", "name": "东亚银行", "country_code": "HK"},
    {"code": "citi_hk", "name": "花旗银行（香港）", "country_code": "HK"},
    {"code": "amex_hk", "name": "美国运通（香港）", "country_code": "HK"},
    {"code": "psbc_cn", "name": "中国邮政储蓄银行", "country_code": "CN"},
    {"code": "cgb_cn", "name": "广发银行", "country_code": "CN"},
    {"code": "hxb_cn", "name": "华夏银行", "country_code": "CN"},
    {"code": "bosc_cn", "name": "上海银行", "country_code": "CN"},
    {"code": "nbcb_cn", "name": "宁波银行", "country_code": "CN"},
    {"code": "jsbank_cn", "name": "江苏银行", "country_code": "CN"},
    {"code": "csbank_cn", "name": "长沙银行", "country_code": "CN"},
    {"code": "whrcb_cn", "name": "武汉农村商业银行", "country_code": "CN"},
]

SEED_CARD_PRODUCTS: list[dict[str, Any]] = [
    # 招商银行
    {"code": "cmb_classic_platinum", "display_name": "招商银行经典白金卡", "alias": "经典白", "issuer_code": "cmb_cn", "network_code": "visa", "level_code": "platinum", "type_code": "credit"},
    {"code": "cmb_young", "display_name": "招商银行 YOUNG 卡", "alias": "YOUNG卡", "issuer_code": "cmb_cn", "network_code": "unionpay", "level_code": "gold", "type_code": "credit"},
    {"code": "cmb_ae_platinum", "display_name": "招商银行美国运通白金卡", "alias": "招行AE白", "issuer_code": "cmb_cn", "network_code": "amex", "level_code": "platinum", "type_code": "credit"},
    # 工商银行
    {"code": "icbc_platinum", "display_name": "工银白金信用卡", "alias": "工银白", "issuer_code": "icbc_cn", "network_code": "unionpay", "level_code": "platinum", "type_code": "credit"},
    {"code": "icbc_universal", "display_name": "工银宇宙星座卡", "alias": "星座卡", "issuer_code": "icbc_cn", "network_code": "unionpay", "level_code": "gold", "type_code": "credit"},
    # 建设银行
    {"code": "ccb_platinum", "display_name": "龙卡白金信用卡", "alias": "龙卡白", "issuer_code": "ccb_cn", "network_code": "unionpay", "level_code": "platinum", "type_code": "credit"},
    # 农业银行
    {"code": "abc_platinum", "display_name": "金穗白金信用卡", "alias": "金穗白", "issuer_code": "abc_cn", "network_code": "unionpay", "level_code": "platinum", "type_code": "credit"},
    # 中国银行
    {"code": "boc_greatwall_platinum", "display_name": "中银长城白金卡", "alias": "长城白", "issuer_code": "boc_cn", "network_code": "unionpay", "level_code": "platinum", "type_code": "credit"},
    {"code": "boc_campus", "display_name": "中银校园卡", "alias": "校园卡", "issuer_code": "boc_cn", "network_code": "unionpay", "level_code": "standard", "type_code": "credit"},
    # 交通银行
    {"code": "bocom_platinum", "display_name": "交通银行白金信用卡", "alias": "交行白", "issuer_code": "bocom_cn", "network_code": "mastercard", "level_code": "platinum", "type_code": "credit"},
    # 中信
    {"code": "citic_debit", "display_name": "中信银行借记卡", "alias": "中信借记", "issuer_code": "citic_cn", "network_code": "unionpay", "level_code": "standard", "type_code": "debit"},
    {"code": "citic_platinum", "display_name": "中信白金信用卡", "alias": "中信白", "issuer_code": "citic_cn", "network_code": "visa", "level_code": "platinum", "type_code": "credit"},
    # 浦发
    {"code": "spdb_ae_platinum", "display_name": "浦发美国运通白金卡", "alias": "浦发AE白", "issuer_code": "spdb_cn", "network_code": "amex", "level_code": "platinum", "type_code": "credit"},
    # 农业银行（境外/运通/商务卡：附录 A 的高价值活动靠它们）
    {"code": "abc_visa_global", "display_name": "农业银行 Visa 全球支付卡", "alias": "农行Visa全球", "issuer_code": "abc_cn", "network_code": "visa", "level_code": "platinum", "type_code": "credit"},
    {"code": "abc_amex", "display_name": "农业银行美国运通白金卡", "alias": "农行运通白", "issuer_code": "abc_cn", "network_code": "amex", "level_code": "platinum", "type_code": "credit"},
    {"code": "abc_visa_business", "display_name": "农业银行 Visa 商务卡", "alias": "农行Visa商务", "issuer_code": "abc_cn", "network_code": "visa", "level_code": "platinum", "type_code": "credit"},
    # 浦发借记卡
    {"code": "spdb_debit", "display_name": "浦发银行借记卡", "alias": "浦发借记卡", "issuer_code": "spdb_cn", "network_code": "unionpay", "level_code": "standard", "type_code": "debit"},
    # 光大借记卡
    {"code": "ceb_debit", "display_name": "光大银行借记卡", "alias": "光大借记卡", "issuer_code": "ceb_cn", "network_code": "unionpay", "level_code": "standard", "type_code": "debit"},
    # 邮储
    {"code": "psbc_credit", "display_name": "邮储银行信用卡", "alias": "邮储信用卡", "issuer_code": "psbc_cn", "network_code": "unionpay", "level_code": "platinum", "type_code": "credit"},
    # 广发
    {"code": "cgb_platinum", "display_name": "广发银行白金信用卡", "alias": "广发白金", "issuer_code": "cgb_cn", "network_code": "unionpay", "level_code": "platinum", "type_code": "credit"},
    # 华夏
    {"code": "hxb_platinum", "display_name": "华夏银行白金信用卡", "alias": "华夏白金", "issuer_code": "hxb_cn", "network_code": "unionpay", "level_code": "platinum", "type_code": "credit"},
    # 上海银行
    {"code": "bosc_credit", "display_name": "上海银行银联白金信用卡", "alias": "上行银联白", "issuer_code": "bosc_cn", "network_code": "unionpay", "level_code": "platinum", "type_code": "credit"},
    # 城商行 / 农商行
    {"code": "nbcb_credit", "display_name": "宁波银行信用卡", "alias": "宁波银行", "issuer_code": "nbcb_cn", "network_code": "unionpay", "level_code": "platinum", "type_code": "credit"},
    {"code": "jsbank_credit", "display_name": "江苏银行信用卡", "alias": "江苏银行", "issuer_code": "jsbank_cn", "network_code": "unionpay", "level_code": "platinum", "type_code": "credit"},
    {"code": "csbank_credit", "display_name": "长沙银行信用卡", "alias": "长沙银行", "issuer_code": "csbank_cn", "network_code": "unionpay", "level_code": "platinum", "type_code": "credit"},
    {"code": "whrcb_credit", "display_name": "武汉农村商业银行信用卡", "alias": "武汉农商行", "issuer_code": "whrcb_cn", "network_code": "unionpay", "level_code": "platinum", "type_code": "credit"},
    # 民生
    {"code": "cmbc_platinum", "display_name": "民生白金信用卡", "alias": "民生白", "issuer_code": "cmbc_cn", "network_code": "unionpay", "level_code": "platinum", "type_code": "credit"},
    # 光大
    {"code": "ceb_platinum", "display_name": "光大白金信用卡", "alias": "光大白", "issuer_code": "ceb_cn", "network_code": "unionpay", "level_code": "platinum", "type_code": "credit"},
    # 兴业
    {"code": "cib_platinum", "display_name": "兴业白金信用卡", "alias": "兴业白", "issuer_code": "cib_cn", "network_code": "unionpay", "level_code": "platinum", "type_code": "credit"},
    # 平安
    {"code": "pab_platinum", "display_name": "平安白金信用卡", "alias": "平安白", "issuer_code": "pab_cn", "network_code": "unionpay", "level_code": "platinum", "type_code": "credit"},
    # 汇丰中国
    {"code": "hsbc_cn_premier", "display_name": "汇丰卓越理财信用卡", "alias": "汇丰卓越", "issuer_code": "hsbc_cn", "network_code": "mastercard", "level_code": "world", "type_code": "credit"},
    {"code": "hsbc_cn_travel", "display_name": "汇丰旅行信用卡", "alias": "汇丰旅行", "issuer_code": "hsbc_cn", "network_code": "visa", "level_code": "signature", "type_code": "credit"},
    # 汇丰香港
    {"code": "hsbc_hk_pulse", "display_name": "汇丰 Pulse 信用卡", "alias": "Pulse", "issuer_code": "hsbc_hk", "network_code": "unionpay", "level_code": "diamond", "type_code": "credit"},
    {"code": "hsbc_hk_visa_signature", "display_name": "汇丰 Visa Signature 卡", "alias": "VS", "issuer_code": "hsbc_hk", "network_code": "visa", "level_code": "signature", "type_code": "credit"},
    {"code": "hsbc_hk_red", "display_name": "汇丰 Red 信用卡", "alias": "Red", "issuer_code": "hsbc_hk", "network_code": "mastercard", "level_code": "platinum", "type_code": "credit"},
    # 渣打香港
    {"code": "scb_hk_simply_cash", "display_name": "渣打 Simply Cash 信用卡", "alias": "Simply Cash", "issuer_code": "scb_hk", "network_code": "visa", "level_code": "platinum", "type_code": "credit"},
    {"code": "scb_hk_smart", "display_name": "渣打 Smart 信用卡", "alias": "Smart", "issuer_code": "scb_hk", "network_code": "mastercard", "level_code": "world", "type_code": "credit"},
    # 中银香港
    {"code": "boc_hk_chill", "display_name": "中银 Chill 卡", "alias": "Chill", "issuer_code": "boc_hk", "network_code": "mastercard", "level_code": "world", "type_code": "credit"},
    {"code": "boc_hk_greatwall", "display_name": "中银长城国际卡", "alias": "长城国际", "issuer_code": "boc_hk", "network_code": "unionpay", "level_code": "platinum", "type_code": "credit"},
    # 东亚
    {"code": "bea_hk_world", "display_name": "东亚 World 万事达卡", "alias": "东亚 World", "issuer_code": "bea_hk", "network_code": "mastercard", "level_code": "world", "type_code": "credit"},
    {"code": "bea_hk_unionpay", "display_name": "东亚银联双币卡", "alias": "东亚双币", "issuer_code": "bea_hk", "network_code": "unionpay", "level_code": "platinum", "type_code": "credit"},
    # 花旗香港
    {"code": "citi_hk_premier", "display_name": "花旗 Premier 信用卡", "alias": "花旗 Premier", "issuer_code": "citi_hk", "network_code": "visa", "level_code": "signature", "type_code": "credit"},
    {"code": "citi_hk_rewards", "display_name": "花旗 Rewards 信用卡", "alias": "花旗 Rewards", "issuer_code": "citi_hk", "network_code": "mastercard", "level_code": "world", "type_code": "credit"},
    # 美国运通香港
    {"code": "amex_hk_explorer", "display_name": "美国运通 Explorer 信用卡", "alias": "Explorer", "issuer_code": "amex_hk", "network_code": "amex", "level_code": "gold", "type_code": "credit"},
    {"code": "amex_hk_platinum", "display_name": "美国运通白金卡（香港）", "alias": "AE白金", "issuer_code": "amex_hk", "network_code": "amex", "level_code": "platinum", "type_code": "credit"},
]


def seed_card_catalog(repository: CatalogRepository) -> dict[str, int]:
    issuers = 0
    for item in SEED_ISSUERS:
        repository.upsert_issuer(CreateIssuerCommand(**item))
        issuers += 1
    products = 0
    for item in SEED_CARD_PRODUCTS:
        repository.upsert_card_product(CreateCardProductCommand(**item))
        products += 1
    return {"issuers": issuers, "card_products": products}
