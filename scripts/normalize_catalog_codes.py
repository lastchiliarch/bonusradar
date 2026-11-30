#!/usr/bin/env python3
"""把目录里自动生成的 ``bank_<hash>`` / ``<issuer>_AUTO_<hash>`` 规范化掉。

两类历史包袱：

1. **自动建的发行行**：``bank_59050e73``（汇立）、``bank_76a97c05``（浙商）这种，
   是当时 `auto_issuer_code` 认不出中文名时兜底生成的。现在英文码表已经补齐，
   把它们改成 ``welab`` / ``czb``，并同步所有引用（卡目录、活动、用户持卡、卡请求）。
2. **幽灵卡产品**：模型把「信用卡」当卡名输出，我们自动建了一张
   ``<issuer>_auto_9a589a05``（display_name=信用卡），结果这条活动只匹配得到
   「持有这张不存在的卡」的人 = 谁都匹配不到。这种通用卡名一律退化成 ``ALL``，
   然后把幽灵卡删掉。

用法::

    .venv/bin/python scripts/normalize_catalog_codes.py                 # 预览
    .venv/bin/python scripts/normalize_catalog_codes.py --commit        # 落地（先备份）
    .venv/bin/python scripts/normalize_catalog_codes.py --map bank_59050e73=welab ...
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.catalog_resolver import is_generic_product  # noqa: E402
from app.env_loader import load_dotenv  # noqa: E402
from app.mysql_repository import create_mysql_repository_from_env  # noqa: E402

#: 默认改名表：自动生成的 code → 规范 code
DEFAULT_ISSUER_MAP = {
    "bank_59050e73": "welab",  # 汇立银行
    "bank_76a97c05": "czb",  # 浙商银行
    "bank_01667e87": "bob",  # 北京银行
    "bank_d332e538": None,  # 万事达：其实是卡组织，不是发卡行
}
GENERIC_PRODUCT_KEEP = "ALL"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--map", action="append", default=[], metavar="OLD=NEW", help="额外/覆盖的改名，可重复")
    parser.add_argument("--commit", action="store_true", help="真正写库（默认只预览）")
    parser.add_argument("--backup-dir", default=str(ROOT / "log"))
    return parser.parse_args(argv)


def load_map(overrides: list[str]) -> dict[str, str | None]:
    mapping: dict[str, str | None] = dict(DEFAULT_ISSUER_MAP)
    for item in overrides:
        if "=" not in item:
            raise SystemExit(f"--map 需要 OLD=NEW 形式：{item}")
        old, new = item.split("=", 1)
        mapping[old.strip().lower()] = new.strip() or None
    return mapping


def _as_list(value: Any) -> list[str]:
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value]
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("["):
            try:
                return [str(item) for item in json.loads(text)]
            except json.JSONDecodeError:
                return [text]
        return [text] if text else []
    return []


def _rewrite_codes(tokens: list[str], replacements: dict[str, str]) -> tuple[list[str], bool]:
    changed = False
    result: list[str] = []
    for token in tokens:
        replacement = replacements.get(token.upper())
        if replacement is None:
            result.append(token)
            continue
        changed = True
        for item in [part for part in replacement.split(",") if part]:
            if item not in result:
                result.append(item)
    return result, changed


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    load_dotenv()
    repository = create_mysql_repository_from_env()

    issuer_map = load_map(args.map)
    issuers = {row["code"].lower(): row for row in repository._fetch_all("SELECT code, name FROM issuers")}
    products = repository._fetch_all(
        "SELECT code, display_name, issuer_code FROM card_products ORDER BY code"
    )
    activities = repository._fetch_all("SELECT id, title, banks, product_ids FROM activity")

    plans: list[dict[str, Any]] = []
    rename: dict[str, str] = {}
    drop_issuers: list[str] = []
    for old, new in issuer_map.items():
        row = issuers.get(old)
        if row is None:
            continue
        if new is None:
            plans.append({"kind": "issuer-drop", "old": old, "name": row["name"]})
            drop_issuers.append(old)
            continue
        if new.lower() in issuers and new.lower() != old:
            print(f"跳过 {old} → {new}：目标 code 已存在", file=sys.stderr)
            continue
        plans.append({"kind": "issuer-rename", "old": old, "new": new, "name": row["name"]})
        rename[old.upper()] = new.upper()

    # 幽灵卡：display_name 是「信用卡/借记卡」这类通用名 → 活动侧退化成 ALL，卡删掉
    generic_products = [p for p in products if is_generic_product(p["display_name"])]
    for product in generic_products:
        plans.append(
            {
                "kind": "product-generic",
                "code": product["code"],
                "display_name": product["display_name"],
                "issuer": product["issuer_code"],
            }
        )
    generic_codes = {p["code"].upper() for p in generic_products}

    # 卡产品 code 里带着旧 issuer 前缀（bank_59050e73_auto_xxx）：跟着一起改
    product_code_map: dict[str, str] = {}
    for product in products:
        code = product["code"]
        issuer = str(product["issuer_code"] or "").lower()
        new_issuer = issuer_map.get(issuer)
        if not new_issuer or new_issuer == issuer:
            continue
        if code.lower().startswith(f"{issuer}_"):
            # 活动里存的是大写 code，这里统一大写避免再出现大小写混写
            renamed = (new_issuer + code[len(issuer):]).upper()
            product_code_map[code.upper()] = renamed
            plans.append({"kind": "product-rename", "old": code, "new": renamed})

    # 活动侧改写：banks 改名 / product_ids 去幽灵卡
    activity_updates: list[dict[str, Any]] = []
    for activity in activities:
        banks = _as_list(activity.get("banks"))
        products_of_activity = _as_list(activity.get("product_ids"))
        new_banks, banks_changed = _rewrite_codes(banks, rename)
        for dropped in drop_issuers:
            if dropped.upper() in {token.upper() for token in new_banks}:
                new_banks = [token for token in new_banks if token.upper() != dropped.upper()] or ["ALL"]
                banks_changed = True
        kept_products, codes_changed = _rewrite_codes(
            [token for token in products_of_activity if token.upper() not in generic_codes],
            product_code_map,
        )
        products_changed = codes_changed or len(kept_products) != len(products_of_activity)
        if products_changed and not kept_products:
            kept_products = ["ALL"]
        if not banks_changed and not products_changed:
            continue
        activity_updates.append(
            {
                "id": int(activity["id"]),
                "title": activity["title"],
                "banks": new_banks if banks_changed else banks,
                "product_ids": kept_products if products_changed else products_of_activity,
            }
        )

    print(f"发卡行改名 {len([p for p in plans if p['kind'] == 'issuer-rename'])} 个"
          f"，删除发卡行 {len(drop_issuers)} 个，幽灵卡 {len(generic_products)} 张"
          f"，待更新活动 {len(activity_updates)} 条\n")
    for plan in plans:
        if plan["kind"] == "issuer-rename":
            print(f"  issuer   {plan['old']} → {plan['new']}  （{plan['name']}）")
        elif plan["kind"] == "product-rename":
            print(f"  product  {plan['old']} → {plan['new']}")
        elif plan["kind"] == "issuer-drop":
            print(f"  issuer   {plan['old']} 删除并让相关活动变成 ALL（{plan['name']}，实为卡组织）")
        else:
            print(f"  product  {plan['code']}（{plan['display_name']}）→ 退化成 ALL 并删除")
    for update in activity_updates:
        print(f"  activity #{update['id']} {update['title'][:34]} → banks={update['banks']} products={update['product_ids']}")

    if not args.commit:
        print("\n（dry-run）加 --commit 才会写库")
        return 0

    backup_dir = Path(args.backup_dir)
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = backup_dir / f"catalog-normalize-{stamp}.json"
    backup.write_text(
        json.dumps(
            {
                "issuers": list(issuers.values()),
                "products": products,
                "activities": activities,
                "plans": plans,
                "activity_updates": activity_updates,
            },
            ensure_ascii=False,
            indent=2,
            default=str,
        )
        + "\n",
        encoding="utf-8",
    )

    # 目录里有 FK（card_products.issuer_code → issuers.code），改 code 时必须先关外键检查，
    # 否则「先改 issuer 还是先改 product」都会撞约束。
    repository._execute("SET FOREIGN_KEY_CHECKS = 0")
    try:
        _apply(repository, issuer_map, issuers, products, generic_products, generic_codes, product_code_map, activity_updates)
    finally:
        repository._execute("SET FOREIGN_KEY_CHECKS = 1")
    repository._commit()

    print(f"\n完成。备份：{backup}")
    remaining = repository._fetch_all(
        "SELECT code FROM issuers WHERE code LIKE 'bank\\_%' UNION ALL "
        "SELECT code FROM card_products WHERE code LIKE '%\\_AUTO\\_%'"
    )
    print("剩余自动生成 code：", [row["code"] for row in remaining] or "无")
    return 0


def _apply(repository, issuer_map, issuers, products, generic_products, generic_codes, product_code_map, activity_updates):
    # 1) 活动：banks / product_ids
    for update in activity_updates:
        repository._execute(
            "UPDATE activity SET banks = %s, product_ids = %s, updated_at = NOW(3) WHERE id = %s",
            (
                json.dumps(update["banks"], ensure_ascii=False),
                json.dumps(update["product_ids"], ensure_ascii=False),
                update["id"],
            ),
        )
    # 2) 发卡行先改名（产品要引用新的 code）
    for old, new in issuer_map.items():
        if old not in issuers or new is None or new.lower() in issuers:
            continue
        repository._execute("UPDATE issuers SET code = %s WHERE code = %s", (new, old))

    # 3) 卡产品：issuer_code / code 跟着改；幽灵卡删除（用户持卡也一起删，避免脏引用）
    for product in products:
        issuer = str(product["issuer_code"] or "").lower()
        new_issuer = issuer_map.get(issuer)
        if not new_issuer or new_issuer == issuer or product["code"].lower() in generic_codes:
            continue
        repository._execute(
            "UPDATE card_products SET issuer_code = %s WHERE code = %s", (new_issuer, product["code"])
        )
        renamed = product_code_map.get(product["code"].upper())
        if renamed:
            repository._execute(
                "UPDATE card_products SET code = %s WHERE code = %s", (renamed, product["code"])
            )
            repository._execute(
                "UPDATE user_cards SET product_code = %s WHERE product_code = %s", (renamed, product["code"])
            )
    for product in generic_products:
        # 幽灵卡可能刚被上面改过 code，删除时两种 code 都要试
        codes = {product["code"], product_code_map.get(product["code"].upper(), product["code"])}
        for code in codes:
            repository._execute("DELETE FROM user_cards WHERE product_code = %s", (code,))
            repository._execute("DELETE FROM card_products WHERE code = %s", (code,))
    # 4) 最后删掉那个「其实是卡组织」的发卡行（可能引用它的是活动 JSON，不是 FK）
    for old, new in issuer_map.items():
        if new is None and old in issuers:
            repository._execute("DELETE FROM issuers WHERE code = %s", (old,))


if __name__ == "__main__":
    raise SystemExit(main())
