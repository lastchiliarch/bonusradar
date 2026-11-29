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
3. 缺卡时把 issuer/product 放进 catalog，与活动一起提交；
4. 第一次调用保持 dry_run=True 复核，确认后再 dry_run=False；
5. 不合格行会返回 errors，并落 activity_rejected。
"""


def _next_activity_id(repository: ActivityRepository, count: int) -> list[int]:
    existing = repository.load_activity_rows()
    start = max((int(row["id"]) for row in existing), default=0) + 1
    return list(range(start, start + count))


def _unknown_product_ids(
    repository: CatalogRepository, rows: Iterable[Mapping[str, Any]]
) -> list[str]:
    wanted: set[str] = set()
    for row in rows:
        values = row.get("product_ids") or []
        if isinstance(values, str):
            values = [values]
        wanted.update(str(value).strip().upper() for value in values if str(value).strip())
    wanted.discard("ALL")
    if not wanted:
        return []
    known = {
        product.code.upper()
        for product in repository.list_card_products_by_codes(sorted(code.lower() for code in wanted))
    }
    return sorted(wanted - known)


def ingest_activity_rows(
    activity_service: ActivityService,
    catalog_service: CardCatalogService,
    repository: ActivityRepository,
    rows: list[dict[str, Any]],
    *,
    catalog: list[dict[str, Any]] | None = None,
    dry_run: bool = True,
) -> dict[str, Any]:
    """纯函数形式的核心逻辑，便于测试；MCP 工具只是加鉴权后调用它。"""

    if not isinstance(rows, list) or not rows:
        raise ValidationError("rows must be a non-empty list")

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

    catalog_result: dict[str, Any] = {"issuers": [], "products": [], "errors": []}
    for index, entry in enumerate(catalog or []):
        if not isinstance(entry, dict):
            catalog_result["errors"].append({"index": index, "error": "catalog item must be an object"})
            continue
        issuer = entry.get("issuer")
        product = entry.get("product")
        try:
            if issuer:
                if dry_run:
                    catalog_result["issuers"].append({"planned": issuer})
                else:
                    created = catalog_service.upsert_issuer(issuer)
                    catalog_result["issuers"].append({"code": created.code, "name": created.name})
            if product:
                if dry_run:
                    catalog_result["products"].append({"planned": product})
                else:
                    created = catalog_service.upsert_card_product(product)
                    catalog_result["products"].append(
                        {"code": created.code, "display_name": created.display_name}
                    )
        except ValidationError as error:
            catalog_result["errors"].append({"index": index, "error": str(error)})

    unknown_products = _unknown_product_ids(repository, prepared)
    result = activity_service.import_activity_rows(prepared, dry_run=dry_run)
    return {
        "ok": not result.rejected and not catalog_result["errors"],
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
        "catalog": catalog_result,
        "unknown_product_ids": unknown_products,
    }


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
    def activity_ingest(
        rows: list[dict],
        catalog: list[dict] | None = None,
        dry_run: bool = True,
    ) -> dict:
        """校验并写入活动（可选同时补卡目录）。

        rows: 活动行数组，字段见契约；缺 id 时自动分配。
        catalog: 可选，[{"issuer": {...}, "product": {...}}]，用于创建缺失的发卡行/卡产品。
        dry_run: 默认 True，只校验和预览；确认后再传 False 落库。
        """

        require_scope("activity:write")
        if catalog:
            require_scope("catalog:write")
        return ingest_activity_rows(
            activity_service,
            catalog_service,
            repository,
            rows,
            catalog=catalog,
            dry_run=dry_run,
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
