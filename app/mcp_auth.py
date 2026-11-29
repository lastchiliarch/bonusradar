"""MCP 管理员 token：配置文件 + Bearer 中间件 + scope 检查。

保持轻量：
* token 由人工写进 `config/mcp_tokens.json`（0600，gitignore），支持明文 `token`
  或 `token_sha256`；
* HTTP 传输用 Starlette 中间件校验 `Authorization: Bearer ...`；
* stdio 传输没有 HTTP 头，安全边界就是启动它的进程，因此不做鉴权；
* 工具内用 ``require_scope()`` 做细粒度权限，避免解析 JSON-RPC body。
"""

from __future__ import annotations

import json
import logging
import os
import stat
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

from .auth_support import hash_auth_token

logger = logging.getLogger(__name__)

DEFAULT_TOKENS_FILE = "config/mcp_tokens.json"


@dataclass(frozen=True, slots=True)
class AdminToken:
    name: str
    scopes: frozenset[str]
    token_hash: str
    user_id: str | None = None
    username: str | None = None

    def can(self, scope: str) -> bool:
        return "*" in self.scopes or scope in self.scopes

    @property
    def is_user_bound(self) -> bool:
        return bool(self.user_id or self.username)


class TokenConfig:
    def __init__(self, tokens: dict[str, AdminToken]) -> None:
        self.tokens = tokens

    @classmethod
    def load(cls, path: str | Path | None = None) -> "TokenConfig":
        target = Path(path or os.getenv("MCP_TOKENS_FILE") or DEFAULT_TOKENS_FILE)
        if not target.exists():
            logger.warning("mcp.tokens.missing path=%s", target)
            return cls({})
        _warn_if_world_readable(target)
        try:
            payload = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            logger.error("mcp.tokens.invalid path=%s error=%s", target, error)
            return cls({})

        tokens: dict[str, AdminToken] = {}
        for index, entry in enumerate(payload.get("tokens") or []):
            if not isinstance(entry, dict) or entry.get("enabled", True) is False:
                continue
            name = str(entry.get("name") or f"token-{index}").strip()
            scopes = frozenset(str(scope).strip() for scope in entry.get("scopes") or [] if str(scope).strip())
            raw_token = entry.get("token")
            token_hash = entry.get("token_sha256")
            if raw_token:
                token_hash = hash_auth_token(str(raw_token))
            if not token_hash or not scopes:
                logger.warning("mcp.tokens.entry_skipped name=%s reason=missing token/scopes", name)
                continue
            tokens[str(token_hash)] = AdminToken(
                name=name,
                scopes=scopes,
                token_hash=str(token_hash),
                user_id=str(entry.get("user_id")).strip() or None if entry.get("user_id") else None,
                username=str(entry.get("username")).strip() or None if entry.get("username") else None,
            )
        return cls(tokens)

    def authenticate(self, authorization: str | None) -> AdminToken | None:
        if not authorization:
            return None
        scheme, _, token = authorization.partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            return None
        return self.tokens.get(hash_auth_token(token.strip()))


_current_token: ContextVar[AdminToken | None] = ContextVar("mcp_admin_token", default=None)
_transport_mode = "stdio"


def set_transport_mode(mode: str) -> None:
    global _transport_mode
    _transport_mode = mode


def current_token() -> AdminToken | None:
    return _current_token.get()


@contextmanager
def bind_token(token: AdminToken) -> Iterator[None]:
    marker = _current_token.set(token)
    try:
        yield
    finally:
        _current_token.reset(marker)


def resolve_search_identity(
    user_id: str | None, username: str | None
) -> tuple[str | None, str | None]:
    """把「token 绑定的用户」应用到检索参数上。

    * token 绑定用户：默认查自己；显式传别的 user_id/username 会被拒绝；
    * token 未绑定（管理员）：显式参数优先，不传就是全量检索；
    * stdio 没有 token，可用 MCP_USER_ID / MCP_USERNAME 环境变量模拟绑定。
    """

    token = current_token()
    if token is None:
        mapped_id = (os.getenv("MCP_USER_ID") or "").strip() or None
        mapped_name = (os.getenv("MCP_USERNAME") or "").strip() or None
        if not mapped_id and not mapped_name:
            return user_id, username
    else:
        if not token.is_user_bound:
            return user_id, username
        mapped_id, mapped_name = token.user_id, token.username

    if user_id and mapped_id and user_id != mapped_id:
        raise PermissionError("token is bound to another user")
    if username and mapped_name and username != mapped_name:
        raise PermissionError("token is bound to another user")
    return user_id or mapped_id, username or mapped_name


def require_scope(scope: str) -> None:
    """stdio 放行（进程边界），HTTP 必须带对应 scope。"""

    if _transport_mode == "stdio":
        return
    token = current_token()
    if token is None:
        raise PermissionError("authentication required")
    if not token.can(scope):
        raise PermissionError(f"missing scope: {scope}")


class BearerAuthMiddleware(BaseHTTPMiddleware):
    """只做认证；权限由工具内的 require_scope 决定。"""

    def __init__(self, app: Any, *, config: TokenConfig) -> None:
        super().__init__(app)
        self.config = config

    async def dispatch(self, request: Request, call_next):
        token = self.config.authenticate(request.headers.get("authorization"))
        if token is None:
            return JSONResponse(
                {"error": "unauthorized", "error_description": "valid bearer token required"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
        with bind_token(token):
            return await call_next(request)


def _warn_if_world_readable(path: Path) -> None:
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
    except OSError:
        return
    if mode & 0o077:
        logger.warning("mcp.tokens.permissions path=%s mode=%o expected 600", path, mode)
