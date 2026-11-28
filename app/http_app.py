from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
from urllib.parse import urlencode
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError as PydanticValidationError

from .account_support import EmailDeliveryError
from .auth_service import (
    AuthService,
    AuthenticationError,
    AuthorizationError,
    DuplicateUsernameError,
)
from .email_validation import EmailValidationError
from .file_storage import FileStorage, StoredFile, build_file_storage_from_env
from .logging_config import configure_logging, get_logger
from .models import (
    AccountStatus,
    LifecycleStatus,
    utc_now,
)
from .rate_limit import SlidingWindowRateLimiter
from .regions import region_payload
from .request_context import set_request_id
from .service import (
    PUBLIC_ACTIVITY_NOT_FOUND_MESSAGE,
    AccountNotFoundError,
    AccountService,
    ActivityNotFoundError,
    ActivityService,
    CardCatalogService,
    DuplicateAccountError,
    InvalidStateTransitionError,
    RateLimitError,
    ResendWebhookService,
    UserCardNotFoundError,
    UserCardService,
    ValidationError,
    VerificationCodeError,
    WebhookVerificationError,
)

PUBLIC_PAGE_MAP = {
    "/": "home.html",
    "/register": "register.html",
    "/account": "account.html",
    "/cards/new": "user-card-self-service.html",
    "/activities": "activity-list.html",
    "/activities/submit": "activity-submit.html",
}

USER_ID_PATTERN = r"[A-Za-z0-9_-]{3,64}"


class HealthResponse(BaseModel):
    status: str


class RegisterRequest(BaseModel):
    username: str
    password: str
    email: str | None = None


class LoginRequest(BaseModel):
    username: str
    password: str


class ChangePasswordRequest(BaseModel):
    user_id: str | None = None
    current_password: str
    new_password: str


class EmailBindRequest(BaseModel):
    user_id: str | None = None
    email: str


class EmailBindConfirmRequest(BaseModel):
    user_id: str | None = None
    email: str
    code: str


class AccountIdentityRequest(BaseModel):
    user_id: str | None = None


class PushPreferenceRequest(BaseModel):
    user_id: str | None = None
    push_email_enabled: bool = True
    push_min_value_amount: float | None = None


class RegionPreferenceRequest(BaseModel):
    """用户所在省市。两项都空 = 清空地区，匹配回到「放宽 + degraded」。"""

    user_id: str | None = None
    province_code: str | None = None
    city_code: str | None = None


class UserCardCreateRequest(BaseModel):
    user_id: str | None = None
    product_code: str
    nickname: str | None = None
    #: 发卡地（GB/T 2260 省/市码），选填；None = 不限制发卡地
    issue_region: str | None = None


class UserCardUpdateRequest(BaseModel):
    """只允许改昵称与发卡地。卡模板、卡组织、等级由目录决定，不接受用户输入。"""

    user_id: str | None = None
    nickname: str | None = None
    issue_region: str | None = None


class UserCardListQueryRequest(BaseModel):
    user_id: str | None = None
    issuer_code: str | None = None
    network_code: str | None = None
    type_code: str | None = None
    page: int = Field(default=1, gt=0)
    page_size: int = Field(default=20, gt=0, le=100)


class CardRequestCreateRequest(BaseModel):
    user_id: str | None = None
    input_text: str
    nickname: str | None = None
    note: str | None = None


class CardProductQueryRequest(BaseModel):
    keyword: str | None = None
    issuer_code: str | None = None
    network_code: str | None = None
    page: int = Field(default=1, gt=0)
    page_size: int = Field(default=50, gt=0, le=500)


class ActivityQueryRequest(BaseModel):
    keyword: str | None = None
    activity_type: str | None = None
    issuer_bank_code: str | None = None
    event_type_code: str | None = None
    card_code: str | None = None
    card_network_code: str | None = None
    lifecycle_status: int | None = None
    verification_status: int | None = None
    created_by: str | None = None
    ends_before: str | None = None
    page: int = Field(default=1, gt=0)
    page_size: int = Field(default=20, gt=0, le=100)


def _coerce_pydantic_error(error: PydanticValidationError) -> ValidationError:
    issue = error.errors()[0]
    location = ".".join(str(part) for part in issue.get("loc", ()) if part != "body")
    message = issue.get("msg", "invalid payload")
    return ValidationError(f"{location}: {message}" if location else message)


def create_app(
    service: ActivityService,
    user_card_service: UserCardService | None = None,
    account_service: AccountService | None = None,
    resend_webhook_service: ResendWebhookService | None = None,
    auth_service: AuthService | None = None,
    card_catalog_service: CardCatalogService | None = None,
    file_storage: FileStorage | None = None,
    activity_detail_rate_limit: int | None = None,
    activity_reloader: Any = None,
) -> FastAPI:
    configure_logging()
    catalog_repository = getattr(service, "catalog_repository", None)
    if card_catalog_service is None and catalog_repository is not None:
        card_catalog_service = CardCatalogService(catalog_repository)
    if user_card_service is None:
        user_card_service = UserCardService(
            service.repository,
            catalog_repository=catalog_repository,
            activity_repository=service.repository,
            account_service=account_service,
        )
    else:
        if getattr(user_card_service, "activity_repository", None) is None:
            user_card_service.activity_repository = service.repository
        if getattr(user_card_service, "catalog_repository", None) is None:
            user_card_service.catalog_repository = catalog_repository
        if getattr(user_card_service, "account_service", None) is None:
            user_card_service.account_service = account_service

    static_dir = Path(__file__).with_name("static")
    file_storage_root = Path(__file__).resolve().parents[1] / "storage"
    file_storage = file_storage or build_file_storage_from_env(file_storage_root)
    file_signing_secret = os.getenv("FILE_URL_SIGNING_SECRET", "dev-insecure-file-signing-secret").encode("utf-8")
    file_url_ttl_seconds = max(60, int(os.getenv("FILE_URL_TTL_SECONDS", "900")))

    @asynccontextmanager
    async def lifespan(app_instance):
        task = None
        if activity_reloader is not None:
            # 每个 worker 进程各跑一个轮询任务，索引在 interval 内追平 MySQL
            task = asyncio.create_task(activity_reloader.run_forever())
            logger.info("activity.reload.started")
        try:
            yield
        finally:
            if task is not None:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
                logger.info("activity.reload.stopped")

    app = FastAPI(lifespan=lifespan)
    logger = get_logger("bonusraders.http")
    detail_limiter = SlidingWindowRateLimiter(
        limit=(
            activity_detail_rate_limit
            if activity_detail_rate_limit is not None
            else int(os.getenv("ACTIVITY_DETAIL_RATE_LIMIT", "120"))
        ),
        window_seconds=int(os.getenv("ACTIVITY_DETAIL_RATE_WINDOW_SECONDS", "60")),
    )
    app.state.service = service
    app.state.user_card_service = user_card_service
    app.state.card_catalog_service = card_catalog_service
    app.state.account_service = account_service
    app.state.resend_webhook_service = resend_webhook_service
    app.state.auth_service = auth_service
    app.state.file_storage = file_storage
    app.state.activity_reloader = activity_reloader
    app.mount("/static", StaticFiles(directory=static_dir), name="static")

    # ------------------------------------------------------------------
    # middleware
    # ------------------------------------------------------------------

    @app.middleware("http")
    async def request_logging_middleware(request: Request, call_next):
        request_id = request.headers.get("X-Request-Id") or f"req_{uuid.uuid4().hex[:12]}"
        request.state.request_id = request_id
        set_request_id(request_id)
        started_at = datetime.now(timezone.utc)
        logger.info(
            "request started",
            extra={
                "event": "http.request.started",
                "request_id": request_id,
                "path": request.url.path,
                "method": request.method,
            },
        )
        try:
            response = await call_next(request)
        except Exception as error:
            duration_ms = int((datetime.now(timezone.utc) - started_at).total_seconds() * 1000)
            logger.exception(
                "request failed",
                extra={
                    "event": "http.request.failed",
                    "request_id": request_id,
                    "path": request.url.path,
                    "method": request.method,
                    "duration_ms": duration_ms,
                    "exception": error.__class__.__name__,
                },
            )
            set_request_id(None)
            raise
        duration_ms = int((datetime.now(timezone.utc) - started_at).total_seconds() * 1000)
        response.headers["X-Request-Id"] = request_id
        logger.info(
            "request completed",
            extra={
                "event": "http.request.completed",
                "request_id": request_id,
                "path": request.url.path,
                "method": request.method,
                "status_code": response.status_code,
                "duration_ms": duration_ms,
            },
        )
        set_request_id(None)
        return response

    @app.middleware("http")
    async def auth_session_middleware(request: Request, call_next):
        request.state.current_user_id = None
        request.state.current_session = None
        request.state.current_account = None
        if auth_service is not None:
            resolved = auth_service.resolve_user_session(request.cookies.get(AuthService.session_cookie_name))
            if resolved is not None:
                session, account = resolved
                request.state.current_session = session
                request.state.current_user_id = account.user_uid
                request.state.current_account = account
        return await call_next(request)

    # ------------------------------------------------------------------
    # error handlers
    # ------------------------------------------------------------------

    def _json_error(status_code: int, error: Exception, code: str | None = None, hint: str | None = None):
        content: dict[str, Any] = {"error": str(error)}
        if code:
            content["error_code"] = code
        if hint:
            content["hint"] = hint
        return JSONResponse(status_code=status_code, content=content)

    @app.exception_handler(ActivityNotFoundError)
    async def handle_activity_not_found(_request: Request, error: ActivityNotFoundError):
        return _json_error(404, error, "ACTIVITY_NOT_FOUND")

    @app.exception_handler(UserCardNotFoundError)
    async def handle_user_card_not_found(_request: Request, error: UserCardNotFoundError):
        return _json_error(404, error, "USER_CARD_NOT_FOUND")

    @app.exception_handler(AccountNotFoundError)
    async def handle_account_not_found(_request: Request, error: AccountNotFoundError):
        return _json_error(404, error, "ACCOUNT_NOT_FOUND")

    @app.exception_handler(ValidationError)
    async def handle_validation_error(_request: Request, error: ValidationError):
        return _json_error(400, error, "VALIDATION_FAILED")

    @app.exception_handler(DuplicateAccountError)
    async def handle_duplicate_account(_request: Request, error: DuplicateAccountError):
        return _json_error(409, error, "EMAIL_ALREADY_REGISTERED")

    @app.exception_handler(InvalidStateTransitionError)
    async def handle_invalid_state(_request: Request, error: InvalidStateTransitionError):
        return _json_error(409, error, "INVALID_STATE_TRANSITION")

    @app.exception_handler(RateLimitError)
    async def handle_rate_limit(_request: Request, error: RateLimitError):
        return _json_error(429, error, "EMAIL_SEND_RATE_LIMITED")

    @app.exception_handler(VerificationCodeError)
    async def handle_verification_code(_request: Request, error: VerificationCodeError):
        return _json_error(400, error, error.code)

    @app.exception_handler(EmailValidationError)
    async def handle_email_validation(_request: Request, error: EmailValidationError):
        content: dict[str, Any] = {"error": str(error), "error_code": error.code}
        if error.suggestion is not None:
            content["suggestion"] = error.suggestion
        return JSONResponse(status_code=400, content=content)

    @app.exception_handler(WebhookVerificationError)
    async def handle_webhook_verification(_request: Request, error: WebhookVerificationError):
        return _json_error(400, error, "WEBHOOK_INVALID")

    @app.exception_handler(EmailDeliveryError)
    async def handle_email_delivery_error(_request: Request, error: EmailDeliveryError):
        return _json_error(502, error, "EMAIL_SEND_FAILED")

    @app.exception_handler(DuplicateUsernameError)
    async def handle_duplicate_username(_request: Request, error: DuplicateUsernameError):
        return _json_error(409, error, error.code)

    @app.exception_handler(AuthenticationError)
    async def handle_authentication_error(_request: Request, error: AuthenticationError):
        return _json_error(401, error, error.code)

    @app.exception_handler(AuthorizationError)
    async def handle_authorization_error(_request: Request, error: AuthorizationError):
        return _json_error(403, error, error.code)

    @app.exception_handler(KeyError)
    async def handle_key_error(_request: Request, error: KeyError):
        return _json_error(404, error, "NOT_FOUND")

    @app.exception_handler(ValueError)
    async def handle_value_error(_request: Request, error: ValueError):
        return _json_error(400, error, "VALIDATION_FAILED")

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------

    def _set_session_cookie(response: JSONResponse, name: str, token: str, *, max_age: int) -> None:
        response.set_cookie(
            name,
            token,
            httponly=True,
            samesite="lax",
            secure=False,
            max_age=max_age,
            path="/",
        )

    def issue_user_session(request: Request, response: JSONResponse, account) -> JSONResponse:
        raw_token = require_auth_service().create_user_session(
            account,
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
        )
        _set_session_cookie(response, AuthService.session_cookie_name, raw_token, max_age=60 * 60 * 24 * 30)
        return response

    def require_account_service() -> AccountService:
        if account_service is None:
            raise ValidationError("account service is not configured")
        return account_service

    def require_resend_webhook_service() -> ResendWebhookService:
        if resend_webhook_service is None:
            raise ValidationError("resend webhook service is not configured")
        return resend_webhook_service

    def require_auth_service() -> AuthService:
        if auth_service is None:
            raise ValidationError("auth service is not configured")
        return auth_service

    def require_catalog_service() -> CardCatalogService:
        if card_catalog_service is None:
            raise ValidationError("card catalog service is not configured")
        return card_catalog_service

    def require_user_id(request: Request, explicit_user_id: str | None = None) -> str:
        """Resolve the caller's user id from the session cookie.

        Identity only ever comes from the session: `user_id` in the payload or
        query string is never trusted, and anonymous callers cannot pick an
        identity.
        """

        session_user_id = getattr(request.state, "current_user_id", None)
        if session_user_id:
            if explicit_user_id and explicit_user_id != session_user_id:
                raise AuthorizationError("AUTH_USER_MISMATCH", "session user does not match explicit user_id")
            return session_user_id
        raise AuthenticationError("AUTH_REQUIRED", "authentication required")

    def require_activity_index_engine():
        """索引是派生视图：未建索引（0 行）时返回 None，调用方回 503。"""

        from .activity_matcher import get_engine

        engine = get_engine()
        return engine if engine.row_count else None

    def index_not_ready_response() -> JSONResponse:
        return JSONResponse(
            status_code=503,
            content={"error": "活动索引尚未就绪", "error_code": "ACTIVITY_INDEX_NOT_READY"},
        )

    def build_index_context(
        user_id: str,
        *,
        keyword: str | None = None,
        merchant: str | None = None,
        pay_amount: float | None = None,
    ) -> tuple[Any, int]:
        """把「持仓卡 + 用户所在地区」翻译成引擎上下文，返回 (context, 卡数)。"""

        from .activity_query import build_context, build_user_cards
        from .regions import user_region_candidates

        holdings = user_card_service.list_user_cards({"user_id": user_id, "page_size": 100})
        profile = require_account_service().get_profile(user_id)
        cards = build_user_cards(
            require_catalog_service().repository,
            holdings.items,
            user_region_candidates(profile.province_code, profile.city_code),
        )
        context = build_context(
            cards,
            keyword=keyword,
            merchant=merchant,
            pay_amount=pay_amount,
        )
        return context, len(holdings.items)

    def require_file_asset_repository():
        if not hasattr(service.repository, "create_file_asset"):
            raise ValidationError("file asset repository is not configured")
        return service.repository

    def build_file_signature(*, asset_id: int, expires_at: int, disposition: str) -> str:
        payload = f"{asset_id}:{expires_at}:{disposition}".encode("utf-8")
        return hmac.new(file_signing_secret, payload, hashlib.sha256).hexdigest()

    def build_signed_file_url(request: Request, *, asset_id: int, disposition: str) -> str:
        expires_at = int(datetime.now(timezone.utc).timestamp()) + file_url_ttl_seconds
        query = urlencode(
            {
                "expires": str(expires_at),
                "disposition": disposition,
                "signature": build_file_signature(
                    asset_id=asset_id, expires_at=expires_at, disposition=disposition
                ),
            }
        )
        return f"{str(request.base_url).rstrip('/')}/api/files/{asset_id}/content?{query}"

    def serialize_activity_payload(request: Request, activity, *, audience: str) -> dict[str, Any]:
        if audience == "public":
            payload = activity.to_public_dict()
        else:
            payload = activity.to_member_dict()
        if activity.image_asset_id:
            payload["image_preview_url"] = build_signed_file_url(request, asset_id=activity.image_asset_id, disposition="inline")
            payload["image_download_url"] = build_signed_file_url(
                request, asset_id=activity.image_asset_id, disposition="attachment"
            )
        return payload

    async def persist_uploaded_image(request: Request, *, file: UploadFile, created_by: str | None) -> dict[str, Any]:
        if not file.content_type or not file.content_type.startswith("image/"):
            raise ValidationError("only image uploads are supported")
        content = await file.read()
        if not content:
            raise ValidationError("uploaded file is empty")
        stored = file_storage.save(
            content=content,
            filename=file.filename or "upload",
            content_type=file.content_type,
            category="activity-image",
        )
        now = utc_now()
        asset = require_file_asset_repository().create_file_asset(
            storage_backend=stored.backend,
            bucket_name=stored.bucket_name,
            object_key=stored.object_key,
            file_category="activity-image",
            original_filename=file.filename or "upload",
            content_type=file.content_type,
            size_bytes=len(content),
            md5_hex=hashlib.md5(content).hexdigest(),
            created_by=created_by,
            created_at=now,
            updated_at=now,
        )
        return {
            "image_url": build_signed_file_url(request, asset_id=asset.id, disposition="inline"),
            "image_preview_url": build_signed_file_url(request, asset_id=asset.id, disposition="inline"),
            "image_download_url": build_signed_file_url(request, asset_id=asset.id, disposition="attachment"),
            "image_asset_id": asset.id,
            "content_type": asset.content_type,
            "size_bytes": asset.size_bytes,
            "md5_hex": asset.md5_hex,
        }

    # ------------------------------------------------------------------
    # meta
    # ------------------------------------------------------------------

    @app.get("/health", response_model=HealthResponse)
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/meta/activity-options")
    async def activity_metadata() -> dict[str, Any]:
        return service.metadata()

    @app.get("/api/meta/card-catalog")
    async def card_catalog_metadata() -> dict[str, Any]:
        return require_catalog_service().metadata()

    @app.get("/api/meta/regions")
    async def region_metadata() -> dict[str, Any]:
        """省市码表（GB/T 2260 省 2 位 / 市 4 位），供前端的地区选择器使用。"""

        return region_payload()

    @app.get("/api/meta/user-card-options")
    async def user_card_metadata() -> dict[str, Any]:
        """Flat projection of the card catalog for the user-facing pages.

        It only reshapes catalog rows; matching always runs on `product_code`.
        """

        metadata = require_catalog_service().metadata()
        return {
            "banks": [
                {"code": issuer["code"], "label": issuer["name"]}
                for issuer in metadata["issuers"]
            ],
            "networks": metadata["networks"],
            "card_types": metadata["types"],
            "levels_by_network": metadata["levels_by_network"],
            "products": [
                {
                    "code": product["code"],
                    "label": product["display_name"],
                    "issuer_bank_code": product["issuer_code"],
                    "card_network_code": product["network_code"],
                    "card_level_code": product["level_code"],
                    "card_type_code": product["type_code"],
                }
                for product in metadata["card_products"]["items"]
            ],
        }

    # ------------------------------------------------------------------
    # registration / login (username + password)
    # ------------------------------------------------------------------

    @app.post("/api/auth/register", status_code=201)
    async def register(request: Request) -> JSONResponse:
        body = RegisterRequest.model_validate(await request.json())
        account = require_auth_service().register(body.username, body.password, body.email)
        return issue_user_session(request, JSONResponse(status_code=201, content=account.to_dict()), account)

    @app.post("/api/auth/login")
    async def login(request: Request) -> JSONResponse:
        body = LoginRequest.model_validate(await request.json())
        account = require_auth_service().login(body.username, body.password)
        return issue_user_session(request, JSONResponse(status_code=200, content=account.to_dict()), account)

    @app.post("/api/auth/logout")
    async def auth_logout(request: Request) -> JSONResponse:
        require_auth_service().logout_user(request.cookies.get(AuthService.session_cookie_name))
        response = JSONResponse(status_code=200, content={"ok": True, "message": "logged out"})
        response.delete_cookie(AuthService.session_cookie_name, path="/")
        return response

    # ------------------------------------------------------------------
    # account
    # ------------------------------------------------------------------

    @app.post("/api/account/password")
    async def change_password(request: Request) -> dict[str, Any]:
        body = ChangePasswordRequest.model_validate(await request.json())
        user_id = require_user_id(request, body.user_id)
        return require_auth_service().change_password(
            user_id, body.current_password, body.new_password
        ).to_dict()

    @app.patch("/api/account/region")
    async def update_account_region(request: Request) -> dict[str, Any]:
        body = RegionPreferenceRequest.model_validate(await request.json())
        user_id = require_user_id(request, body.user_id)
        return require_account_service().update_region(
            user_id, body.province_code, body.city_code
        ).to_dict()

    @app.post("/api/account/email/request-bind")
    async def request_email_bind(request: Request) -> dict[str, Any]:
        body = EmailBindRequest.model_validate(await request.json())
        user_id = require_user_id(request, body.user_id)
        return require_account_service().request_email_bind(user_id, body.email).to_dict()

    @app.post("/api/account/email/confirm-bind")
    async def confirm_email_bind(request: Request) -> dict[str, Any]:
        body = EmailBindConfirmRequest.model_validate(await request.json())
        user_id = require_user_id(request, body.user_id)
        return require_account_service().confirm_email_bind(user_id, body.email, body.code).to_dict()

    @app.get("/api/account/activity-matches")
    async def get_account_activity_matches(request: Request) -> dict[str, Any]:
        """旧匹配（wool_activities 卡交集）。

        **已降级为兜底**：主页/账户页/详情页默认走 ``/api/activity-index/matches``，
        只有索引未就绪（503）时前端才回退到这里。新代码不要再用。
        """

        body = AccountIdentityRequest.model_validate(dict(request.query_params))
        user_id = require_user_id(request, body.user_id)
        return user_card_service.list_matching_activities({"user_id": user_id}).to_dict()

    @app.get("/api/activity-index/matches")
    async def activity_index_matches(request: Request) -> Any:
        """按 tantivy 索引返回当前用户可参与的活动（游标分页）。

        这是主页、账户页和详情页的**唯一主路径**（地区/分行/邀约/名额都参与过滤）。
        索引未就绪时返回 503，让调用方区分「没有活动」和「索引没建」。
        """

        from .activity_query import serialize_match_page

        engine = require_activity_index_engine()
        if engine is None:
            return index_not_ready_response()

        body = AccountIdentityRequest.model_validate(dict(request.query_params))
        user_id = require_user_id(request, body.user_id)

        params = request.query_params
        try:
            page_size = min(max(int(params.get("page_size") or "20"), 1), 50)
        except ValueError:
            raise ValidationError("page_size: must be an integer") from None
        pay_amount = None
        if params.get("pay_amount"):
            try:
                pay_amount = float(params["pay_amount"])
            except ValueError:
                raise ValidationError("pay_amount: must be a number") from None
            if pay_amount < 0:
                raise ValidationError("pay_amount: must not be negative")

        context, _ = build_index_context(
            user_id,
            keyword=params.get("keyword"),
            merchant=params.get("merchant"),
            pay_amount=pay_amount,
        )
        try:
            page = engine.match_page(context, page_size=page_size, cursor=params.get("cursor"))
        except ValueError as exc:
            raise ValidationError(str(exc)) from None
        return serialize_match_page(page)

    @app.get("/api/activity-index/matches/{activity_id}")
    async def activity_index_match(activity_id: int, request: Request) -> Any:
        """单条活动是否命中当前用户（详情页用），看 group 聚合里的任意档位。"""

        from .activity_query import serialize_match_item

        engine = require_activity_index_engine()
        if engine is None:
            return index_not_ready_response()

        body = AccountIdentityRequest.model_validate(dict(request.query_params))
        user_id = require_user_id(request, body.user_id)
        context, card_count = build_index_context(user_id)
        item = engine.match_activity(context, activity_id)
        return {
            "activity_id": activity_id,
            # 迁移期：旧表活动不在新索引里，前端据此回退到旧的卡交集匹配
            "in_index": engine.has_activity(activity_id),
            "matched": item is not None,
            "user_card_count": card_count,
            "item": None if item is None else serialize_match_item(item),
        }

    @app.post("/api/account/activity-matches/notify")
    async def notify_account_activity_matches(request: Request) -> dict[str, Any]:
        payload = await request.json() if await request.body() else {}
        body = AccountIdentityRequest.model_validate(payload)
        user_id = require_user_id(request, body.user_id)
        return user_card_service.send_activity_match_notification({"user_id": user_id}).to_dict()

    @app.get("/api/account/profile")
    async def get_account_profile(request: Request) -> dict[str, Any]:
        """当前会话对应的账户资料。不接受 user_id，身份只来自 cookie。"""

        user_id = require_user_id(request)
        return require_account_service().get_profile(user_id).to_dict()

    @app.patch("/api/account/push-preferences")
    async def update_push_preferences(request: Request) -> dict[str, Any]:
        body = PushPreferenceRequest.model_validate(await request.json())
        user_id = require_user_id(request, body.user_id)
        return require_account_service().update_push_preferences(
            user_id, body.push_email_enabled, body.push_min_value_amount
        ).to_dict()

    @app.post("/api/webhooks/resend")
    async def resend_webhook(request: Request) -> dict[str, Any]:
        raw_payload = (await request.body()).decode("utf-8")
        headers = {key.lower(): value for key, value in request.headers.items()}
        return require_resend_webhook_service().process_event(raw_payload, headers)

    # ------------------------------------------------------------------
    # public activities
    # ------------------------------------------------------------------

    @app.get("/api/activities/{activity_id}")
    async def get_public_activity(activity_id: int, request: Request) -> dict[str, Any]:
        """对外活动详情。

        只允许读已上线活动；不存在、未审核、已下线、已删除一律返回同样的 404，
        不让调用方区分「不存在」与「不可见」。再按会话/IP 限流，抬高按 id 遍历的成本。
        """

        identity = getattr(request.state, "current_user_id", None) or (
            request.client.host if request.client else "anonymous"
        )
        allowed, retry_after = detail_limiter.hit(f"activity-detail:{identity}")
        if not allowed:
            logger.warning(
                "activity detail rate limited",
                extra={
                    "event": "activity.detail.rate_limited",
                    "request_id": getattr(request.state, "request_id", None),
                    "user_id": getattr(request.state, "current_user_id", None),
                    "retry_after_seconds": retry_after,
                },
            )
            return JSONResponse(
                status_code=429,
                content={
                    "error": "请求过于频繁，请稍后再试",
                    "error_code": "RATE_LIMITED",
                    "retry_after_seconds": retry_after,
                },
                headers={"Retry-After": str(retry_after)},
            )
        account = getattr(request.state, "current_account", None)
        audience = (
            "member"
            if account is not None and account.status == int(AccountStatus.ACTIVE)
            else "public"
        )
        # 数据源整表切换：新表有数据时不再读旧表（两套 id 空间不同，混读会串活动）
        if service.public_activity_source() == "activity":
            row = service.find_public_activity_row(activity_id)
            if row is None:
                raise ActivityNotFoundError(PUBLIC_ACTIVITY_NOT_FOUND_MESSAGE)
            return service.serialize_activity_row(row, audience=audience)

        activity = service.get_visible_activity(activity_id)
        return serialize_activity_payload(request, activity, audience=audience)

    @app.get("/api/activities")
    async def list_public_activities(request: Request) -> dict[str, Any]:
        query = ActivityQueryRequest.model_validate(dict(request.query_params))
        payload = query.model_dump(exclude_none=True)
        payload["lifecycle_status"] = int(LifecycleStatus.ONLINE)
        if service.public_activity_source() == "activity":
            return service.list_public_activity_rows(payload)
        result = service.list_activities(payload)
        return {
            "items": [serialize_activity_payload(request, item, audience="public") for item in result.items],
            "total": result.total,
            "page": result.page,
            "page_size": result.page_size,
        }

    # ------------------------------------------------------------------
    # user cards
    # ------------------------------------------------------------------

    @app.get("/api/user/cards")
    async def list_user_cards(request: Request) -> dict[str, Any]:
        query = UserCardListQueryRequest.model_validate(dict(request.query_params))
        user_id = require_user_id(request, query.user_id)
        return user_card_service.list_user_cards(
            {**query.model_dump(exclude_none=True), "user_id": user_id}
        ).to_dict()

    @app.get("/api/user/cards/{card_id}")
    async def get_user_card(card_id: int, request: Request) -> dict[str, Any]:
        body = AccountIdentityRequest.model_validate(dict(request.query_params))
        user_id = require_user_id(request, body.user_id)
        return user_card_service.get_user_card(card_id, user_id).to_dict()

    @app.post("/api/user/cards", status_code=201)
    async def create_user_card(request: Request) -> dict[str, Any]:
        """只负责保存持卡事实，不发任何通知；推送是独立的离线任务（见 `dispatch-pushes`）。"""

        body = UserCardCreateRequest.model_validate(await request.json())
        user_id = require_user_id(request, body.user_id)
        return user_card_service.create_user_card({**body.model_dump(exclude_none=True), "user_id": user_id}).to_dict()

    @app.put("/api/user/cards/{card_id}")
    async def update_user_card(card_id: int, request: Request) -> dict[str, Any]:
        body = UserCardUpdateRequest.model_validate(await request.json())
        user_id = require_user_id(request, body.user_id)
        payload = body.model_dump(exclude_unset=True)
        payload["user_id"] = user_id
        return user_card_service.update_user_card(card_id, payload).to_dict()

    @app.delete("/api/user/cards/{card_id}")
    async def delete_user_card(card_id: int, request: Request) -> dict[str, Any]:
        payload = await request.json() if await request.body() else {}
        body = AccountIdentityRequest.model_validate(payload)
        user_id = require_user_id(request, body.user_id)
        return user_card_service.delete_user_card(card_id, user_id).to_dict()

    @app.post("/api/user/card-requests", status_code=201)
    async def create_card_request(request: Request) -> dict[str, Any]:
        body = CardRequestCreateRequest.model_validate(await request.json())
        user_id = require_user_id(request, body.user_id)
        return require_catalog_service().create_card_request(
            user_id, body.model_dump(exclude_none=True)
        ).to_dict()

    @app.get("/api/user/card-catalog")
    async def list_user_card_catalog(request: Request) -> dict[str, Any]:
        query = CardProductQueryRequest.model_validate(dict(request.query_params))
        return user_card_service.list_catalog(query.model_dump(exclude_none=True)).to_dict()

    # ------------------------------------------------------------------
    # user submitted activities
    # ------------------------------------------------------------------

    @app.post("/api/user/activities", status_code=201)
    async def submit_user_activity(request: Request) -> dict[str, Any]:
        payload = await request.json()
        user_id = require_user_id(request, payload.get("user_id"))
        payload["created_by"] = user_id
        payload["submission_source"] = "user"
        activity = service.submit_user_activity(
            user_id, payload, account_service=require_account_service()
        )
        return serialize_activity_payload(request, activity, audience="member")

    @app.get("/api/user/activities")
    async def list_user_submitted_activities(request: Request) -> dict[str, Any]:
        query_params = dict(request.query_params)
        explicit_user_id = query_params.pop("user_id", None)
        user_id = require_user_id(request, explicit_user_id)
        query_params["created_by"] = user_id
        try:
            query = ActivityQueryRequest.model_validate(query_params)
        except PydanticValidationError as error:
            raise _coerce_pydantic_error(error) from error
        result = service.list_activities(query.model_dump(exclude_none=True))
        return {
            "items": [serialize_activity_payload(request, item, audience="member") for item in result.items],
            "total": result.total,
            "page": result.page,
            "page_size": result.page_size,
        }

    @app.post("/api/user/uploads/images", status_code=201)
    async def upload_user_image(request: Request, file: UploadFile = File(...)) -> dict[str, Any]:
        user_id = require_user_id(request, None)
        return await persist_uploaded_image(request, file=file, created_by=user_id)

    @app.get("/api/files/{asset_id}/content", name="serve_file_asset")
    async def serve_file_asset(
        asset_id: int,
        request: Request,
        expires: int,
        disposition: str,
        signature: str,
    ):
        if disposition not in {"inline", "attachment"}:
            raise ValidationError("invalid file disposition")
        now_ts = int(datetime.now(timezone.utc).timestamp())
        if expires < now_ts:
            raise AuthorizationError("FILE_URL_EXPIRED", "file url expired")
        expected_signature = build_file_signature(asset_id=asset_id, expires_at=expires, disposition=disposition)
        if not hmac.compare_digest(signature, expected_signature):
            raise AuthorizationError("FILE_URL_INVALID", "file url signature is invalid")
        asset = require_file_asset_repository().get_file_asset(asset_id)
        if asset is None:
            raise ActivityNotFoundError(f"file asset {asset_id} not found")
        content = file_storage.read_bytes(
            StoredFile(
                backend=asset.storage_backend,
                bucket_name=asset.bucket_name,
                object_key=asset.object_key,
            )
        )
        filename = Path(asset.original_filename).name or f"asset-{asset.id}"
        headers = {
            "Content-Disposition": f'{disposition}; filename="{filename}"',
            "Cache-Control": "private, max-age=60",
            "ETag": asset.md5_hex,
        }
        from fastapi import Response

        return Response(content=content, media_type=asset.content_type, headers=headers)

    # ------------------------------------------------------------------
    # pages
    # ------------------------------------------------------------------

    @app.get("/")
    @app.get("/register")
    @app.get("/account")
    @app.get("/cards/new")
    @app.get("/activities")
    @app.get("/activities/submit")
    async def public_pages(request: Request) -> FileResponse:
        return FileResponse(static_dir / PUBLIC_PAGE_MAP[request.url.path], media_type="text/html")

    @app.get("/activities/{activity_id}")
    async def activity_detail_page(activity_id: int) -> FileResponse:
        _ = activity_id
        return FileResponse(static_dir / "activity-detail.html", media_type="text/html")

    return app


def create_server(*args, **kwargs):
    return create_app(*args, **kwargs)
