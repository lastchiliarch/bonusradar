from __future__ import annotations

import argparse
import os

import uvicorn

from .activity_matcher import get_engine
from .activity_reload import build_reloader_from_env
from .account_support import (
    InMemoryVerificationCodeStore,
    create_email_sender_from_env,
    create_verification_code_store_from_env,
)
from .auth_service import AuthService
from .card_catalog_seed import seed_card_catalog
from .env_loader import load_dotenv
from .http_app import create_app
from .logging_config import configure_logging
from .memory_repository import MemoryRepository
from .models import CardProductListQuery
from .mysql_repository import create_mysql_repository_from_env
from .service import AccountService, ActivityService, CardCatalogService, ResendWebhookService, UserCardService


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Bonusraders activity service")
    subparsers = parser.add_subparsers(dest="command")

    serve_parser = subparsers.add_parser("serve")
    serve_parser.add_argument("--host", default="127.0.0.1")
    serve_parser.add_argument("--port", type=int, default=8000)
    serve_parser.add_argument("--backend", default=None, choices=["mysql", "memory"])

    seed_parser = subparsers.add_parser("seed-catalog")
    seed_parser.add_argument("--backend", default=None, choices=["mysql", "memory"])

    import_parser = subparsers.add_parser(
        "import-activities",
        help="把线报 JSON/JSONL 写进新 activity 表（不合格行落 activity_rejected）",
    )
    import_parser.add_argument("--file", required=True)
    import_parser.add_argument("--backend", default=None, choices=["mysql", "memory"])
    import_parser.add_argument("--dry-run", action="store_true", help="只校验不落库")

    push_parser = subparsers.add_parser(
        "dispatch-pushes", help="给命中新活动的持卡人发推送邮件（幂等，可挂 cron）"
    )
    push_parser.add_argument("--activity-id", type=int, default=None)
    push_parser.add_argument("--user-id", default=None)
    push_parser.add_argument("--backend", default=None, choices=["mysql", "memory"])
    push_parser.add_argument(
        "--loop",
        type=int,
        default=0,
        metavar="SECONDS",
        help="常驻模式：每 N 秒扫一次未推送的新活动（生产用，幂等）",
    )

    parser.set_defaults(command="serve", host="127.0.0.1", port=8000, backend=None)
    return parser.parse_args(argv)


def build_services(repository):
    service = ActivityService(repository, catalog_repository=repository)
    if isinstance(repository, MemoryRepository):
        code_store = InMemoryVerificationCodeStore()
    else:
        code_store = create_verification_code_store_from_env()
    account_service = AccountService(repository, code_store, create_email_sender_from_env())
    auth_service = AuthService(repository, repository)
    resend_webhook_service = ResendWebhookService(repository, os.getenv("RESEND_WEBHOOK_SECRET"))
    user_card_service = UserCardService(
        repository,
        catalog_repository=repository,
        activity_repository=repository,
        account_service=account_service,
    )
    catalog_service = CardCatalogService(repository)
    return {
        "service": service,
        "account_service": account_service,
        "auth_service": auth_service,
        "resend_webhook_service": resend_webhook_service,
        "user_card_service": user_card_service,
        "catalog_service": catalog_service,
    }


def main() -> None:
    load_dotenv()
    configure_logging()
    args = parse_args()
    repository = create_repository(getattr(args, "backend", None))

    if args.command == "seed-catalog":
        counts = seed_card_catalog(repository)
        print(f"seeded {counts['issuers']} issuers and {counts['card_products']} card products")
        return

    if args.command == "import-activities":
        from .activity_import import load_rows_from_file

        rows = load_rows_from_file(args.file)
        result = build_services(repository)["service"].import_activity_rows(
            rows, dry_run=bool(getattr(args, "dry_run", False))
        )
        print(f"imported={result.imported} rejected={len(result.rejected)} dry_run={result.dry_run}")
        for item in result.rejected[:10]:
            print(f"- id={item.payload.get('id')!r}: {'; '.join(item.errors)}")
        return

    if args.command == "dispatch-pushes":
        services = build_services(repository)

        def expire_finished() -> int:
            """过了 end_time 的活动自动下线：列表/匹配/推送都不该再出现。"""

            import time

            try:
                expired = repository.expire_activity_rows(int(time.time()))
            except Exception:  # noqa: BLE001 - 下线失败不该拖垮推送
                print("expire failed", flush=True)
                return 0
            return expired

        def dispatch_once() -> None:
            expired = expire_finished()
            result = services["user_card_service"].dispatch_index_push_notifications(
                activity_id=args.activity_id, user_id=args.user_id
            )
            print(
                f"dispatched={result.dispatched} skipped={result.skipped} failed={result.failed}"
                f" expired={expired}",
                flush=True,
            )

        if not args.loop or args.loop <= 0:
            dispatch_once()
            return

        # 常驻模式：扫群入库是异步的（本地 Mac 推送 → 远端 MCP），这里按固定节奏
        # 把「已上线但还没推给命中用户」的活动推掉。dispatch 表本身幂等。
        import time

        interval = max(30, int(args.loop))
        print(f"push dispatcher loop started, interval={interval}s", flush=True)
        try:
            while True:
                dispatch_once()
                time.sleep(interval)
        except KeyboardInterrupt:
            print("push dispatcher stopped", flush=True)
        return

    if isinstance(repository, MemoryRepository) and not repository.list_card_products(
        CardProductListQuery(page=1, page_size=1)
    ).items:
        counts = seed_card_catalog(repository)
        print(f"memory backend seeded: {counts['issuers']} issuers, {counts['card_products']} card products")

    services = build_services(repository)
    # 索引是派生视图：ACTIVITY_INDEX_ENABLED=1 时才启用轮询重载
    reloader = build_reloader_from_env(get_engine(), getattr(repository, "_fetch_all", None))
    app = create_app(
        services["service"],
        user_card_service=services["user_card_service"],
        account_service=services["account_service"],
        resend_webhook_service=services["resend_webhook_service"],
        auth_service=services["auth_service"],
        card_catalog_service=services["catalog_service"],
        activity_reloader=reloader,
    )
    uvicorn.run(app, host=args.host, port=args.port)


def create_repository(backend: str | None = None):
    """There are exactly two storage backends: MySQL and an in-memory mock."""

    selected = (backend or os.getenv("DATABASE_BACKEND", "mysql")).strip().lower() or "mysql"
    if selected == "sqlite":
        raise RuntimeError("sqlite backend has been removed, use mysql or memory")
    if selected == "memory":
        return MemoryRepository()
    if selected == "mysql":
        return create_mysql_repository_from_env()
    raise RuntimeError(f"unsupported DATABASE_BACKEND: {selected}")


if __name__ == "__main__":
    main()
