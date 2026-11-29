"""管理员 MCP server：只暴露一个活动录入工具。

设计取舍（见 docs/admin-mcp-plan.md）：
* 活动清洗/抽取在调用侧（Pi/LLM）完成，这里只做**确定性校验 + 入库**；
* 只有一个工具 ``activity_ingest``，把「补卡目录 + 写活动」放在同一次调用里，
  但默认 ``dry_run=True``；
* stdio 传输不做鉴权（进程边界）；HTTP 传输要求配置文件里的 Bearer token；
* token 权限用 ``require_scope`` 在工具内检查，scope 为 ``activity:write`` /
  ``catalog:write``。

启动：
    python -m app.mcp_server                         # stdio（Pi 直接拉起）
    python -m app.mcp_server --transport http --port 8765
"""

from __future__ import annotations

import argparse
import os
from typing import Any, Iterable, Mapping

from .card_catalog_seed import seed_card_catalog
from .env_loader import load_dotenv
from .mcp_auth import BearerAuthMiddleware, TokenConfig, require_scope, set_transport_mode
from .memory_repository import MemoryRepository
from .models import CardProductListQuery
from .repository import ActivityRepository, CatalogRepository
from .service import ActivityService, CardCatalogService, ValidationError

MCP_INSTRUCTIONS = """Bonusradar 活动录入。

调用方（Pi/LLM）负责从微信群记录里抽取结构化候选。本工具只做校验与入库：
1. 先读 docs/activity-dimension-model.md §5.4 的字段契约；
2. 地区用 GB/T 2260（省 2 位 / 市 4 位），不确定就先不要填；
3. 活动引用的 banks / product_ids 必须已在目录里；缺卡先用 catalog_search 查，
   再用 catalog_create 创建（默认 dry_run）；
4. 第一次调用保持 dry_run=True 复核，确认后再 dry_run=False；
5. 不合格行会返回 errors，并落 activity_rejected。
"""


def _next_activity_id(repository: ActivityRepository, count: int) -> list[int]:
    existing = repository.load_activity_rows()
    start = max((int(row["id"]) for row in existing), default=0) + 1
    return list(range(start, start + count))


def _tokens(value: Any) -> set[str]:
    if value is None:
        return set()
    if isinstance(value, str):
        value = [value]
    return {
        str(item).strip().upper()
        for item in value
        if str(item).strip() and str(item).strip().upper() != "ALL"
    }


def _unknown_catalog_refs(
    repository: CatalogRepository, rows: Iterable[Mapping[str, Any]]
) -> tuple[list[str], list[str]]:
    """返回 (未知发卡行 code, 未知卡产品 code)。"""

    banks: set[str] = set()
    products: set[str] = set()
    for row in rows:
        banks.update(_tokens(row.get("banks")))
        products.update(_tokens(row.get("product_ids")))

    unknown_banks = sorted(code for code in banks if repository.get_issuer(code.lower()) is None)
    known_products = {
        product.code.upper()
        for product in repository.list_card_products_by_codes(sorted(code.lower() for code in products))
    } if products else set()
    return unknown_banks, sorted(products - known_products)


def ingest_activity_rows(
    activity_service: ActivityService,
    repository: ActivityRepository,
    rows: list[dict[str, Any]],
    *,
    dry_run: bool = True,
    strict_catalog: bool = True,
) -> dict[str, Any]:
    """纯函数形式的核心逻辑，便于测试；MCP 工具只是加鉴权后调用它。

    ``strict_catalog=True`` 时，引用了目录里不存在的 banks / product_ids 会**整批拒绝**，
    避免写入一条永远匹配不到任何人的活动。缺卡应先用 ``catalog_create`` 创建。
    """

    if not isinstance(rows, list) or not rows:
        raise ValidationError("rows must be a non-empty list")

    unknown_banks, unknown_products = _unknown_catalog_refs(repository, rows)
    if strict_catalog and (unknown_banks or unknown_products):
        return {
            "ok": False,
            "dry_run": dry_run,
            "imported": 0,
            "rejected": [],
            "assigned_ids": [],
            "unknown_issuers": unknown_banks,
            "unknown_product_ids": unknown_products,
            "message": (
                "活动引用了目录中不存在的发卡行/卡产品；先用 catalog_search 查询，"
                "再用 catalog_create 创建（dry_run 复核后落库），然后重新导入。"
            ),
        }

    prepared: list[dict[str, Any]] = []
    assigned: list[dict[str, int]] = []
    bulk_ids = _next_activity_id(repository, sum(1 for row in rows if not row.get("id")))
    cursor = 0
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValidationError(f"rows[{index}] must be an object")
        item = dict(row)
        if not item.get("id"):
            item["id"] = bulk_ids[cursor]
            cursor += 1
            assigned.append({"index": index, "id": int(item["id"])})
        item.setdefault("group_id", str(item["id"]))
        prepared.append(item)

    result = activity_service.import_activity_rows(prepared, dry_run=dry_run)
    return {
        "ok": not result.rejected,
        "dry_run": dry_run,
        "imported": result.imported,
        "rejected": [
            {
                "id": item.payload.get("id"),
                "title": item.payload.get("title"),
                "errors": list(item.errors),
            }
            for item in result.rejected
        ],
        "assigned_ids": assigned,
        "unknown_issuers": unknown_banks,
        "unknown_product_ids": unknown_products,
    }


def catalog_options(catalog_service: CardCatalogService) -> dict[str, Any]:
    """卡目录的枚举与联动关系，供调用侧选合法 code。"""

    from .models import (
        CARD_LEVEL_OPTIONS_BY_NETWORK,
        CARD_NETWORK_OPTIONS,
        CARD_TYPE_OPTIONS,
    )

    countries = sorted(
        {
            issuer.country_code
            for issuer in catalog_service.repository.list_issuers(include_inactive=True)
            if issuer.country_code
        }
    )
    return {
        "networks": CARD_NETWORK_OPTIONS,
        "types": CARD_TYPE_OPTIONS,
        "levels_by_network": CARD_LEVEL_OPTIONS_BY_NETWORK,
        "countries": countries,
        "note": "network_code 与 level_code 必须成对：level_code 必须在 levels_by_network[network_code] 里；"
                "只填 level 不填 network 会被拒绝。",
    }


def search_catalog(
    catalog_service: CardCatalogService,
    query: str,
    *,
    limit: int = 20,
) -> dict[str, Any]:
    """按 code/名称/别名搜发卡行与卡产品，供调用侧映射。"""

    needle = (query or "").strip().lower()
    if not needle:
        raise ValidationError("query is required")
    limit = max(1, min(int(limit), 100))
    issuers = [
        {"code": issuer.code, "name": issuer.name, "country_code": issuer.country_code}
        for issuer in catalog_service.repository.list_issuers(include_inactive=True)
        if needle in issuer.code.lower() or needle in (issuer.name or "").lower()
    ][:limit]
    products = catalog_service.list_card_products({"keyword": query, "page": 1, "page_size": limit})
    return {"issuers": issuers, "products": products.get("items", []), "total_products": products.get("total", 0)}


def save_catalog(
    catalog_service: CardCatalogService,
    *,
    issuer: dict[str, Any] | None = None,
    product: dict[str, Any] | None = None,
    dry_run: bool = True,
    mode: str = "create",
) -> dict[str, Any]:
    """创建或更新发卡行/卡产品；mode 必须是 create 或 update。

    create：code 已存在则报错，绝不覆盖；
    update：code 不存在则报错；只更新传入的字段，其余保持原值。
    dry-run 也走同一套校验（network/level 联动、issuer 存在等）。
    """

    if mode not in {"create", "update"}:
        raise ValidationError("mode must be create or update")
    if not issuer and not product:
        raise ValidationError("issuer or product is required")

    repository = catalog_service.repository
    result: dict[str, Any] = {
        "ok": True,
        "dry_run": dry_run,
        "mode": mode,
        "issuer": None,
        "product": None,
    }
    try:
        assume_issuer = None
        if issuer:
            code = str(issuer.get("code") or "").strip()
            current = repository.get_issuer(code) if code else None
            if mode == "create" and current is not None:
                raise ValidationError(f"issuer {code} already exists")
            if mode == "update" and current is None:
                raise ValidationError(f"issuer {code} does not exist")
            merged = {
                **(
                    {}
                    if current is None
                    else {"code": current.code, "name": current.name, "country_code": current.country_code}
                ),
                **issuer,
            }
            validated = catalog_service.validate_issuer(merged)
            assume_issuer = validated["code"]
            if dry_run:
                result["issuer"] = {"planned": validated}
            else:
                saved = catalog_service.upsert_issuer(validated)
                result["issuer"] = {"code": saved.code, "name": saved.name}

        if product:
            code = str(product.get("code") or "").strip()
            current_product = repository.get_card_product(code) if code else None
            if mode == "create" and current_product is not None:
                raise ValidationError(f"card product {code} already exists")
            if mode == "update" and current_product is None:
                raise ValidationError(f"card product {code} does not exist")
            merged_product = {
                **(
                    {}
                    if current_product is None
                    else {
                        "code": current_product.code,
                        "display_name": current_product.display_name,
                        "alias": current_product.alias,
                        "issuer_code": current_product.issuer_code,
                        "network_code": current_product.network_code,
                        "level_code": current_product.level_code,
                        "type_code": current_product.type_code,
                    }
                ),
                **product,
            }
            validated_product = catalog_service.validate_card_product(
                merged_product, assume_issuer=assume_issuer
            )
            if dry_run:
                result["product"] = {"planned": validated_product}
            else:
                saved_product = catalog_service.upsert_card_product(validated_product)
                result["product"] = {
                    "code": saved_product.code,
                    "display_name": saved_product.display_name,
                    "alias": saved_product.alias,
                    "issuer_code": saved_product.issuer_code,
                }
    except ValidationError as error:
        result.update({"ok": False, "error": str(error)})
    return result


def create_catalog(catalog_service: CardCatalogService, **kwargs: Any) -> dict[str, Any]:
    return save_catalog(catalog_service, mode="create", **kwargs)


def update_catalog(catalog_service: CardCatalogService, **kwargs: Any) -> dict[str, Any]:
    return save_catalog(catalog_service, mode="update", **kwargs)


def create_mcp_server(
    activity_service: ActivityService,
    catalog_service: CardCatalogService,
    repository: ActivityRepository,
    *,
    transport_mode: str = "stdio",
):
    from mcp.server import MCPServer

    set_transport_mode(transport_mode)
    mcp = MCPServer("bonusradar-ops", instructions=MCP_INSTRUCTIONS)

    @mcp.tool()
    def catalog_options() -> dict:
        """返回卡组织、等级联动表、卡种与国家枚举，选 code 前先读它。"""

        require_scope("catalog:read")
        return catalog_options(catalog_service)

    @mcp.tool()
    def catalog_search(query: str, limit: int = 20) -> dict:
        """按 code / 名称 / 别名搜索发卡行与卡产品。"""

        require_scope("catalog:read")
        return search_catalog(catalog_service, query, limit=limit)

    @mcp.tool()
    def catalog_create(
        issuer: dict | None = None,
        product: dict | None = None,
        dry_run: bool = True,
    ) -> dict:
        """新建发卡行/卡产品；code 已存在会报错，不覆盖（默认 dry-run）。

        issuer:  {"code": "psbc_cn", "name": "中国邮政储蓄银行", "country_code": "CN"}
        product: {"code": "psbc_credit", "display_name": "邮储信用卡",
                  "alias": "邮储信用卡", "issuer_code": "psbc_cn",
                  "network_code": "unionpay", "level_code": "platinum",
                  "type_code": "credit"}
        """

        require_scope("catalog:write")
        return create_catalog(catalog_service, issuer=issuer, product=product, dry_run=dry_run)

    @mcp.tool()
    def catalog_update(
        issuer: dict | None = None,
        product: dict | None = None,
        dry_run: bool = True,
    ) -> dict:
        """更新已有发卡行/卡产品；只改传入字段，code 不存在会报错（默认 dry-run）。"""

        require_scope("catalog:write")
        return update_catalog(catalog_service, issuer=issuer, product=product, dry_run=dry_run)

    @mcp.tool()
    def activity_ingest(
        rows: list[dict],
        dry_run: bool = True,
        strict_catalog: bool = True,
    ) -> dict:
        """校验并写入活动。

        rows: 活动行数组，字段见契约；缺 id 时自动分配。
        dry_run: 默认 True，只校验和预览；确认后再传 False 落库。
        strict_catalog: 默认 True；banks/product_ids 不在目录里会整批拒绝，
                        先用 catalog_search / catalog_create 补齐。
        """

        require_scope("activity:write")
        return ingest_activity_rows(
            activity_service,
            repository,
            rows,
            dry_run=dry_run,
            strict_catalog=strict_catalog,
        )

    return mcp


def _build_services():
    load_dotenv()
    backend = (os.getenv("DATABASE_BACKEND", "mysql") or "mysql").strip().lower()
    if backend == "memory":
        repository = MemoryRepository()
    else:
        from .mysql_repository import create_mysql_repository_from_env

        repository = create_mysql_repository_from_env()
    if isinstance(repository, MemoryRepository) and not repository.list_card_products(
        CardProductListQuery(page=1, page_size=1)
    ).items:
        seed_card_catalog(repository)
    return (
        ActivityService(repository, catalog_repository=repository),
        CardCatalogService(repository),
        repository,
    )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Bonusradar admin MCP server")
    parser.add_argument("--transport", choices=["stdio", "http"], default="stdio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--tokens-file", default=None)
    parser.add_argument(
        "--allowed-host",
        action="append",
        default=[],
        help="HTTP 部署到非 localhost 时必填，可重复；用于 MCP transport security 白名单",
    )
    args = parser.parse_args(argv)

    activity_service, catalog_service, repository = _build_services()

    if args.transport == "stdio":
        mcp = create_mcp_server(activity_service, catalog_service, repository, transport_mode="stdio")
        mcp.run()
        return

    config = TokenConfig.load(args.tokens_file)
    if not config.tokens:
        raise SystemExit("MCP HTTP 传输需要 config/mcp_tokens.json 里至少一个启用 token")
    mcp = create_mcp_server(activity_service, catalog_service, repository, transport_mode="http")

    security = None
    if args.allowed_host:
        from mcp.server.transport_security import TransportSecuritySettings

        security = TransportSecuritySettings(allowed_hosts=args.allowed_host)
    app = mcp.streamable_http_app(transport_security=security)
    app.add_middleware(BearerAuthMiddleware, config=config)

    import uvicorn

    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
