from __future__ import annotations

import argparse
import os
import uvicorn

from .account_support import create_email_sender_from_env, create_verification_code_store_from_env
from .admin_service import AdminService
from .auth_service import AuthService
from .auth_support import create_magic_link_sender_from_env
from .env_loader import load_dotenv
from .http_app import create_app
from .logging_config import configure_logging
from .mysql_repository import create_mysql_repository_from_env
from .service import AccountService, ActivityService, ResendWebhookService, UserCardService
from .sqlite_repository import create_sqlite_repository


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Bonusraders activity service")
    subparsers = parser.add_subparsers(dest="command")

    serve_parser = subparsers.add_parser("serve")
    serve_parser.add_argument("--host", default="127.0.0.1")
    serve_parser.add_argument("--port", type=int, default=8000)
    serve_parser.add_argument("--db", default=":memory:")

    create_admin_parser = subparsers.add_parser("create-admin")
    create_admin_parser.add_argument("--db", default=":memory:")
    create_admin_parser.add_argument("--email", required=True)
    create_admin_parser.add_argument("--password", required=True)
    create_admin_parser.add_argument("--role", default="super_admin")

    parser.set_defaults(command="serve", host="127.0.0.1", port=8000, db=":memory:")
    return parser.parse_args(argv)


def main() -> None:
    load_dotenv()
    configure_logging()
    args = parse_args()
    repository = create_repository(args.db)
    code_store = None

    try:
        if args.command == "create-admin":
            magic_link_sender = create_magic_link_sender_from_env()
            admin_service = AdminService(repository, repository, repository, magic_link_sender)
            admin = admin_service.create_admin(args.email, args.password, role=args.role)
            print(f"created admin {admin.email} role={admin.role}")
            return
        service = ActivityService(repository)
        code_store = create_verification_code_store_from_env(getattr(repository, "connection", None))
        account_service = AccountService(repository, code_store, create_email_sender_from_env())
        magic_link_sender = create_magic_link_sender_from_env()
        admin_service = AdminService(repository, repository, repository, magic_link_sender)
        auth_service = AuthService(repository, repository, magic_link_sender)
        resend_webhook_service = ResendWebhookService(repository, os.getenv("RESEND_WEBHOOK_SECRET"))
        user_card_service = UserCardService(repository, account_service=account_service)
        app = create_app(service, user_card_service, account_service, resend_webhook_service, auth_service, admin_service)
        uvicorn.run(app, host=args.host, port=args.port)
    finally:
        code_store_connection = getattr(code_store, "connection", None) if code_store is not None else None
        if code_store_connection is not None and code_store_connection is not repository.connection:
            code_store_connection.close()
        repository.connection.close()


def create_repository(database_url: str = ":memory:"):
    backend = os.getenv("DATABASE_BACKEND", "sqlite").strip().lower() or "sqlite"
    if backend == "sqlite":
        return create_sqlite_repository(database_url)
    if backend == "mysql":
        os.environ.setdefault("VERIFICATION_CODE_STORE", "mysql")
        return create_mysql_repository_from_env()
    raise RuntimeError(f"unsupported DATABASE_BACKEND: {backend}")


if __name__ == "__main__":
    main()
