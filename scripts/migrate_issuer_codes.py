#!/usr/bin/env python3
"""把历史发卡行 code（ccb_cn / hsbc_cn …）迁移成英文 code（ccb / hsbc …）。

规则：去掉 `_cn` 后缀；`_hk` 保持不变（香港是独立法人实体，code 需要区分）。
会同步：
* `issuers.code`
* `card_products.issuer_code`
* `activity.banks` JSON 数组里的 code

用法：
    python scripts/migrate_issuer_codes.py --dry-run
    python scripts/migrate_issuer_codes.py --commit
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


def mapping_for(code: str) -> str | None:
    return code[:-3] if code.endswith("_cn") else None


def load_banks(value):
    if isinstance(value, (list, tuple)):
        return list(value)
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return []
        return parsed if isinstance(parsed, list) else []
    return []


def exists(repository, sql: str, params=()) -> bool:
    return repository._fetch_one(sql, params) is not None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commit", action="store_true", help="真正执行（默认 dry-run）")
    parser.add_argument("--dry-run", action="store_true", help="只打印迁移计划")
    args = parser.parse_args(argv)
    if args.commit and args.dry_run:
        parser.error("--commit and --dry-run cannot be used together")
    load_dotenv()
    repository = create_mysql_repository_from_env()

    issuers = repository._fetch_all("SELECT code, name, country_code FROM issuers ORDER BY code")
    plan = []
    for issuer in issuers:
        new_code = mapping_for(issuer["code"])
        if not new_code:
            continue
        target = next((item for item in issuers if item["code"] == new_code), None)
        plan.append(
            {
                "old": issuer["code"],
                "new": new_code,
                "name": issuer["name"],
                "action": "merge" if target else "rename",
            }
        )

    summary = {
        "dry_run": not args.commit,
        "plan": plan,
        "updated_issuers": 0,
        "updated_products": 0,
        "updated_activities": 0,
    }
    if not plan:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0
    if not args.commit:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0

    connection = repository.connection
    fk_dropped = False
    try:
        if exists(
            repository,
            "SELECT 1 FROM information_schema.TABLE_CONSTRAINTS "
            "WHERE CONSTRAINT_SCHEMA = DATABASE() AND TABLE_NAME = 'card_products' "
            "AND CONSTRAINT_NAME = %s AND CONSTRAINT_TYPE = 'FOREIGN KEY'",
            (FK_NAME,),
        ):
            repository._execute(f"ALTER TABLE card_products DROP FOREIGN KEY {FK_NAME}")
            fk_dropped = True

        for item in plan:
            old, new = item["old"], item["new"]
            product_count = repository._fetch_one(
                "SELECT COUNT(*) AS total FROM card_products WHERE issuer_code = %s", (old,)
            )
            summary["updated_products"] += int(product_count["total"]) if product_count else 0
            summary["updated_issuers"] += 1
            if item["action"] == "merge":
                repository._execute(
                    "UPDATE card_products SET issuer_code = %s, updated_at = UTC_TIMESTAMP(3) "
                    "WHERE issuer_code = %s",
                    (new, old),
                )
                repository._execute("DELETE FROM issuers WHERE code = %s", (old,))
            else:
                repository._execute(
                    "UPDATE issuers SET code = %s, updated_at = UTC_TIMESTAMP(3) WHERE code = %s",
                    (new, old),
                )
                repository._execute(
                    "UPDATE card_products SET issuer_code = %s, updated_at = UTC_TIMESTAMP(3) "
                    "WHERE issuer_code = %s",
                    (new, old),
                )
            # 活动里的 banks 是 JSON 数组，元素为大写 code
            activities = repository._fetch_all(
                "SELECT id, banks FROM activity WHERE JSON_CONTAINS(banks, JSON_QUOTE(%s))",
                (old.upper(),),
            )
            for activity in activities:
                banks = load_banks(activity["banks"])
                replaced = [new.upper() if str(value).upper() == old.upper() else value for value in banks]
                repository._execute(
                    "UPDATE activity SET banks = %s, updated_at = UTC_TIMESTAMP(3) WHERE id = %s",
                    (json.dumps(replaced, ensure_ascii=False), activity["id"]),
                )
                summary["updated_activities"] += 1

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
