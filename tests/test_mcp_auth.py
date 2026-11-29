"""MCP token：配置文件加载、Bearer 中间件、scope 检查。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route

from app.mcp_auth import (
    AdminToken,
    BearerAuthMiddleware,
    TokenConfig,
    bind_token,
    current_token,
    require_scope,
    resolve_search_identity,
    set_transport_mode,
)


def write_tokens(path: Path, tokens: list[dict]) -> None:
    path.write_text(json.dumps({"tokens": tokens}), encoding="utf-8")
    path.chmod(0o600)


class TokenConfigTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "tokens.json"
        write_tokens(
            self.path,
            [
                {"name": "pi", "token": "br_plain", "scopes": ["activity:write", "catalog:write"]},
                {"name": "reader", "token": "br_read", "scopes": ["activity:read"]},
                {"name": "off", "token": "br_off", "scopes": ["*"], "enabled": False},
            ],
        )
        self.config = TokenConfig.load(self.path)

    def tearDown(self) -> None:
        self.tmp.cleanup()
        set_transport_mode("stdio")

    def test_authenticate_valid_and_invalid(self) -> None:
        self.assertEqual("pi", self.config.authenticate("Bearer br_plain").name)
        self.assertIsNone(self.config.authenticate("Bearer nope"))
        self.assertIsNone(self.config.authenticate("Basic br_plain"))
        self.assertIsNone(self.config.authenticate(None))

    def test_disabled_and_missing_scopes_are_skipped(self) -> None:
        self.assertIsNone(self.config.authenticate("Bearer br_off"))
        self.assertFalse(self.config.authenticate("Bearer br_read").can("activity:write"))
        self.assertTrue(self.config.authenticate("Bearer br_read").can("activity:read"))

    def test_token_can_bind_user(self) -> None:
        path = Path(self.tmp.name) / "bound.json"
        write_tokens(
            path,
            [
                {
                    "name": "alice",
                    "token": "br_alice",
                    "scopes": ["activity:read"],
                    "user_id": "user_alice",
                }
            ],
        )
        token = TokenConfig.load(path).authenticate("Bearer br_alice")
        self.assertEqual("user_alice", token.user_id)
        self.assertTrue(token.is_user_bound)

    def test_sha256_token_file(self) -> None:
        import hashlib

        path = Path(self.tmp.name) / "hashed.json"
        write_tokens(
            path,
            [
                {
                    "name": "hashed",
                    "token_sha256": hashlib.sha256(b"br_hash").hexdigest(),
                    "scopes": ["activity:write"],
                }
            ],
        )
        config = TokenConfig.load(path)
        self.assertEqual("hashed", config.authenticate("Bearer br_hash").name)


class BearerMiddlewareTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "tokens.json"
        write_tokens(
            self.path,
            [
                {"name": "pi", "token": "br_plain", "scopes": ["activity:write"]},
                {"name": "reader", "token": "br_read", "scopes": ["activity:read"]},
            ],
        )
        self.config = TokenConfig.load(self.path)
        set_transport_mode("http")

        async def write_endpoint(request):
            try:
                require_scope("activity:write")
            except PermissionError as error:
                return JSONResponse({"error": str(error)}, status_code=403)
            token = current_token()
            return JSONResponse({"ok": True, "token": token.name if token else None})

        app = Starlette(routes=[Route("/mcp", write_endpoint, methods=["POST"])])
        app.add_middleware(BearerAuthMiddleware, config=self.config)
        self.client = TestClient(app)

    def tearDown(self) -> None:
        self.client.close()
        self.tmp.cleanup()
        set_transport_mode("stdio")

    def test_missing_or_invalid_token_is_401(self) -> None:
        self.assertEqual(401, self.client.post("/mcp").status_code)
        self.assertEqual(401, self.client.post("/mcp", headers={"Authorization": "Bearer nope"}).status_code)

    def test_valid_token_sets_principal_and_scope(self) -> None:
        response = self.client.post("/mcp", headers={"Authorization": "Bearer br_plain"})
        self.assertEqual(200, response.status_code)
        self.assertEqual({"ok": True, "token": "pi"}, response.json())

    def test_scope_is_enforced(self) -> None:
        response = self.client.post("/mcp", headers={"Authorization": "Bearer br_read"})
        self.assertEqual(403, response.status_code)
        self.assertIn("missing scope", response.json()["error"])


class ResolveSearchIdentityTest(unittest.TestCase):
    def tearDown(self) -> None:
        set_transport_mode("stdio")

    def test_bound_token_defaults_to_self(self) -> None:
        set_transport_mode("http")
        token = AdminToken(
            name="alice", scopes=frozenset({"activity:read"}), token_hash="h", user_id="user_alice"
        )
        with bind_token(token):
            self.assertEqual(("user_alice", None), resolve_search_identity(None, None))
            self.assertEqual(("user_alice", None), resolve_search_identity("user_alice", None))
            with self.assertRaises(PermissionError):
                resolve_search_identity("user_bob", None)

    def test_unbound_admin_can_query_anyone_or_all(self) -> None:
        set_transport_mode("http")
        token = AdminToken(name="admin", scopes=frozenset({"*"}), token_hash="h")
        with bind_token(token):
            self.assertEqual((None, None), resolve_search_identity(None, None))
            self.assertEqual(("user_bob", None), resolve_search_identity("user_bob", None))

    def test_stdio_env_fallback(self) -> None:
        import os

        set_transport_mode("stdio")
        os.environ["MCP_USER_ID"] = "user_env"
        try:
            self.assertEqual(("user_env", None), resolve_search_identity(None, None))
        finally:
            os.environ.pop("MCP_USER_ID", None)


class StdioScopeTest(unittest.TestCase):
    def tearDown(self) -> None:
        set_transport_mode("stdio")

    def test_stdio_needs_no_token(self) -> None:
        set_transport_mode("stdio")
        require_scope("activity:write")  # 不抛错

    def test_http_without_token_is_rejected(self) -> None:
        set_transport_mode("http")
        with self.assertRaises(PermissionError):
            require_scope("activity:write")

    def test_bound_token_scope(self) -> None:
        from app.mcp_auth import AdminToken

        set_transport_mode("http")
        token = AdminToken(name="x", scopes=frozenset({"catalog:write"}), token_hash="h")
        with bind_token(token):
            require_scope("catalog:write")
            with self.assertRaises(PermissionError):
                require_scope("activity:write")


if __name__ == "__main__":
    unittest.main()
