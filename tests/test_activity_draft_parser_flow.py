from __future__ import annotations

import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.account_support import FakeEmailSender, InMemoryVerificationCodeStore
from app.activity_parser import ActivityDraftParseResult, ActivityDraftParser
from app.admin_service import AdminService
from app.auth_service import AuthService
from app.auth_support import FakeMagicLinkEmailSender
from app.http_app import create_app
from app.service import AccountService, ActivityService, UserCardService
from app.sqlite_repository import create_sqlite_repository
from tests.catalog_fixtures import seed_test_card_catalog


class FakeActivityDraftParser:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    async def parse(self, *, note: str | None = None, image_bytes: bytes | None = None, image_content_type: str | None = None):
        self.calls.append(
            {
                "note": note,
                "image_bytes": image_bytes,
                "image_content_type": image_content_type,
            }
        )
        return ActivityDraftParseResult(
            parsed_fields={
                "title": "香港东亚银行外币积分活动",
                "issuer_bank_code": "bea_hk",
                "issuer_bank_name": "香港东亚银行",
                "event_type_code": "points",
                "country_code": "HK",
                "region_code": "HK",
                "end_at": "2026-06-30T23:59:59+00:00",
            },
            warnings=["卡组织还没自动识别出来，建议手动确认。"],
            confidence=0.88,
            parser_status="vision",
            extracted_text="东亚 外币签账",
        )


class ActivityDraftParserFlowTest(unittest.TestCase):
    def setUp(self) -> None:
        self.repository = create_sqlite_repository()
        seed_test_card_catalog(self.repository)
        self.email_sender = FakeEmailSender()
        self.account_service = AccountService(self.repository, InMemoryVerificationCodeStore(), self.email_sender)
        self.user_card_service = UserCardService(self.repository, account_service=self.account_service)
        self.auth_service = AuthService(self.repository, self.repository, FakeMagicLinkEmailSender())
        self.admin_service = AdminService(self.repository, self.repository, self.repository)
        self.admin_service.create_admin("admin@example.com", "AdminPass123!")
        self.parser = FakeActivityDraftParser()
        self.client = TestClient(
            create_app(
                ActivityService(self.repository),
                self.user_card_service,
                self.account_service,
                auth_service=self.auth_service,
                admin_service=self.admin_service,
                activity_draft_parser=self.parser,
            )
        )

    def tearDown(self) -> None:
        self.client.close()
        self.repository.connection.close()

    def test_parse_activity_draft_requires_authentication(self) -> None:
        fresh_client = TestClient(self.client.app, cookies={})
        try:
            response = fresh_client.post("/api/activity-drafts/parse", data={"note": "东亚又来了"})
            self.assertEqual(401, response.status_code)
            self.assertIn("error", response.json())
        finally:
            fresh_client.close()

    def test_active_user_can_parse_note_and_image(self) -> None:
        self.client.post("/api/auth/register/request-code", json={"email": "user@example.com"})
        code = self.email_sender.messages[-1]["code"]
        self.client.post("/api/auth/register/verify", json={"email": "user@example.com", "code": code})

        response = self.client.post(
            "/api/activity-drafts/parse",
            data={"note": "东亚又来了 外汇严重不够"},
            files={"file": ("promo.png", b"fake-image", "image/png")},
        )
        self.assertEqual(200, response.status_code)
        body = response.json()
        self.assertEqual("bea_hk", body["parsed_fields"]["issuer_bank_code"])
        self.assertEqual("points", body["parsed_fields"]["event_type_code"])
        self.assertEqual("vision", body["parser_status"])
        self.assertTrue(self.parser.calls)
        self.assertEqual("image/png", self.parser.calls[-1]["image_content_type"])

    def test_active_user_can_upload_activity_image(self) -> None:
        self.client.post("/api/auth/register/request-code", json={"email": "upload@example.com"})
        code = self.email_sender.messages[-1]["code"]
        self.client.post("/api/auth/register/verify", json={"email": "upload@example.com", "code": code})

        response = self.client.post(
            "/api/user/uploads/images",
            files={"file": ("activity.jpg", b"fake-image", "image/jpeg")},
        )
        self.assertEqual(201, response.status_code)
        body = response.json()
        self.assertIn("/api/files/", body["image_url"])
        self.assertIn("/api/files/", body["image_download_url"])
        self.assertIsInstance(body["image_asset_id"], int)


class ActivityDraftParserConfigTest(unittest.TestCase):
    def test_parser_uses_openai_compatible_activity_parse_env(self) -> None:
        with patch.dict(
            "os.environ",
            {
                "ACTIVITY_PARSE_PROVIDER": "openai_compatible",
                "ACTIVITY_PARSE_API_KEY": "activity-key",
                "ACTIVITY_PARSE_MODEL": "provider-model",
                "ACTIVITY_PARSE_BASE_URL": "https://llm.example.com/v1/",
                "ACTIVITY_PARSE_PROXY": "http://127.0.0.1:8888",
                "ACTIVITY_PARSE_TIMEOUT": "9.5",
                "ACTIVITY_PARSE_MAX_RETRIES": "1",
                "OPENAI_API_KEY": "legacy-key",
                "OPENAI_BASE_URL": "https://legacy.example.com/v1",
            },
            clear=False,
        ):
            parser = ActivityDraftParser()

        self.assertEqual("openai_compatible", parser.provider)
        self.assertEqual("activity-key", parser.api_key)
        self.assertEqual("provider-model", parser.model)
        self.assertEqual("https://llm.example.com/v1", parser.base_url)
        self.assertEqual("http://127.0.0.1:8888", parser.proxy_url)
        self.assertEqual(9.5, parser.timeout)
        self.assertEqual(1, parser.max_retries)

    def test_parser_supports_gemini_activity_parse_env(self) -> None:
        with patch.dict(
            "os.environ",
            {
                "ACTIVITY_PARSE_PROVIDER": "gemini",
                "ACTIVITY_PARSE_API_KEY": "gemini-key",
                "ACTIVITY_PARSE_MODEL": "gemini-flash-latest",
                "ACTIVITY_PARSE_BASE_URL": "https://gemini.example.com/v1beta/openai",
                "ACTIVITY_PARSE_PROXY": "http://proxy.example.com:8888",
            },
            clear=True,
        ):
            parser = ActivityDraftParser()

        self.assertEqual("gemini", parser.provider)
        self.assertEqual("gemini-key", parser.api_key)
        self.assertEqual("gemini-flash-latest", parser.model)
        self.assertEqual("https://gemini.example.com/v1beta/openai", parser.base_url)
        self.assertEqual("http://proxy.example.com:8888", parser.proxy_url)
        self.assertEqual(12.0, parser.timeout)
        self.assertEqual(0, parser.max_retries)

    def test_parser_does_not_bind_default_base_url(self) -> None:
        with patch.dict(
            "os.environ",
            {
                "ACTIVITY_PARSE_PROVIDER": "gemini",
                "ACTIVITY_PARSE_API_KEY": "gemini-key",
                "ACTIVITY_PARSE_MODEL": "gemini-flash-latest",
            },
            clear=True,
        ):
            parser = ActivityDraftParser()

        self.assertEqual("", parser.base_url)

    def test_parser_does_not_bind_default_model(self) -> None:
        with patch.dict(
            "os.environ",
            {
                "ACTIVITY_PARSE_API_KEY": "",
                "ACTIVITY_PARSE_MODEL": "",
                "LLM_API_KEY": "",
                "LLM_MODEL": "",
                "OPENAI_API_KEY": "",
            },
            clear=True,
        ):
            parser = ActivityDraftParser()

        self.assertEqual("", parser.api_key)
        self.assertEqual("", parser.model)
