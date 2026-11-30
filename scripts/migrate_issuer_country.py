#!/usr/bin/env python3
"""把香港发卡行合并成英文 code，并给卡产品加独立 country_code。

背景：code 里不再带 `_hk`，国家放到 `card_products.country_code` /
`issuers.country_code`。汇丰、BOC 这类跨国家银行共用一个 code，由产品的
country_code 区分 CN/HK；issuer.country_code 置 NULL 表示多国家。

用法：
    python scripts/migrate_issuer_country.py --dry-run
    python scripts/migrate_issuer_country.py --commit
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.env_loader import load_dotenv  # noqa: E402
from app.mysql_repository import create_mysql_repository_from_env  # noqa: E402

FK_NAME = "fk_card_products_issuer"
MERGE = {
    "hsbc_hk": ("hsbc", True),
    "boc_hk": ("boc", True),
    "scb_hk": ("scb", False),
    "bea_hk": ("bea", False),
    "citi_hk": ("citi", False),
    "amex_hk": ("amex", False),
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commit", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    if args.commit and args.dry_run:
        parser.error("--commit and --dry-run cannot be used together")
    load_dotenv()
    repository = create_mysql_repository_from_env()

    issuers = {row["code"]: row for row in repository._fetch_all("SELECT code, name, country_code FROM issuers")}
    plan = []
    for old, (new, target_exists) in MERGE.items():
        if old not in issuers:
            continue
        plan.append(
            {
                "old": old,
                "new": new,
                "action": "merge" if target_exists or new in issuers else "rename",
                "country": issuers[old].get("country_code") or "HK",
            }
        )
    summary = {
        "dry_run": not args.commit,
        "plan": plan,
        "products": 0,
        "activities": 0,
    }
    if not plan or not args.commit:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0

    connection = repository.connection
    fk_dropped = False
    try:
        if repository._fetch_one(
            "SELECT 1 FROM information_schema.TABLE_CONSTRAINTS "
            "WHERE CONSTRAINT_SCHEMA = DATABASE() AND TABLE_NAME = 'card_products' "
            "AND CONSTRAINT_NAME = %s AND CONSTRAINT_TYPE = 'FOREIGN KEY'",
            (FK_NAME,),
        ):
            repository._execute(f"ALTER TABLE card_products DROP FOREIGN KEY {FK_NAME}")
            fk_dropped = True

        # 先按旧 issuer 把产品国家补上（HK 产品 -> HK，其余 -> issuer country/CN）
        repository._execute(
            "UPDATE card_products cp JOIN issuers i ON i.code = cp.issuer_code "
            "SET cp.country_code = COALESCE(i.country_code, 'CN')"
        )

        for item in plan:
            old, new = item["old"], item["new"]
            exists = repository._fetch_one("SELECT 1 FROM issuers WHERE code = %s", (new,)) is not None
            if exists:
                repository._execute(
                    "UPDATE card_products SET issuer_code = %s, updated_at = UTC_TIMESTAMP(3) "
                    "WHERE issuer_code = %s",
                    (new, old),
                )
                repository._execute("DELETE FROM issuers WHERE code = %s", (old,))
                repository._execute(
                    "UPDATE issuers SET country_code = NULL, updated_at = UTC_TIMESTAMP(3) "
                    "WHERE code = %s",
                    (new,),
                )
            else:
                repository._execute(
                    "UPDATE issuers SET code = %s, country_code = COALESCE(country_code, 'HK'), "
                    "updated_at = UTC_TIMESTAMP(3) WHERE code = %s",
                    (new, old),
                )
                repository._execute(
                    "UPDATE card_products SET issuer_code = %s, updated_at = UTC_TIMESTAMP(3) "
                    "WHERE issuer_code = %s",
                    (new, old),
                )

            product_count = repository._fetch_one(
                "SELECT COUNT(*) AS total FROM card_products WHERE issuer_code = %s", (new,)
            )
            summary["products"] += int(product_count["total"]) if product_count else 0
            activities = repository._fetch_all(
                "SELECT id, banks FROM activity WHERE JSON_CONTAINS(banks, JSON_QUOTE(%s))",
                (old.upper(),),
            )
            for activity in activities:
                banks = activity["banks"]
                if isinstance(banks, str):
                    banks = json.loads(banks)
                replaced = [new.upper() if str(value).upper() == old.upper() else value for value in banks]
                repository._execute(
                    "UPDATE activity SET banks = %s, updated_at = UTC_TIMESTAMP(3) WHERE id = %s",
                    (json.dumps(replaced, ensure_ascii=False), activity["id"]),
                )
                summary["activities"] += 1

        if fk_dropped:
            repository._execute(
                "ALTER TABLE card_products ADD CONSTRAINT "
                f"{FK_NAME} FOREIGN KEY (issuer_code) REFERENCES issuers (code)"
            )
        repository._commit()
    except Exception:
        connection.rollback()
        raise
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
