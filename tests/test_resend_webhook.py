from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import unittest

from fastapi.testclient import TestClient

from app.account_support import FakeEmailSender, InMemoryVerificationCodeStore
from app.http_app import create_app
from app.service import AccountService, ActivityService, ResendWebhookService, UserCardService
from app.sqlite_repository import create_sqlite_repository


class ResendWebhookAcceptanceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.repository = create_sqlite_repository()
        self.activity_service = ActivityService(self.repository)
        self.account_service = AccountService(self.repository, InMemoryVerificationCodeStore(), FakeEmailSender())
        self.webhook_secret = "whsec_" + base64.b64encode(b"resend-webhook-secret").decode("utf-8")
        self.webhook_service = ResendWebhookService(self.repository, self.webhook_secret)
        self.client = TestClient(
            create_app(
                self.activity_service,
                UserCardService(self.repository, account_service=self.account_service),
                self.account_service,
                self.webhook_service,
            )
        )

    def tearDown(self) -> None:
        self.client.close()
        self.repository.connection.close()

    def test_resend_webhook_is_verified_persisted_and_idempotent(self) -> None:
        email_log = self.repository.create_email_send_log(
            provider="resend",
            scene="register",
            recipient_email="user@example.com",
            recipient_email_masked="u***@example.com",
            subject="Bonusraders 注册验证码",
            status="sent",
            resend_email_id="re_123",
            error_code=None,
            error_message=None,
            last_webhook_event=None,
            created_at="2026-04-03T10:00:00.000+00:00",
        )
        payload = json.dumps(
            {
                "type": "email.delivered",
                "created_at": "2026-04-03T10:00:00.000Z",
                "data": {
                    "email_id": "re_123",
                    "to": ["user@example.com"],
                },
            }
        )
        headers = self._build_svix_headers(payload, "msg_123")

        first = self.client.post("/api/webhooks/resend", content=payload, headers=headers)
        self.assertEqual(200, first.status_code)
        self.assertEqual({"received": True, "duplicate": False}, first.json())

        duplicate = self.client.post("/api/webhooks/resend", content=payload, headers=headers)
        self.assertEqual(200, duplicate.status_code)
        self.assertEqual({"received": True, "duplicate": True}, duplicate.json())

        row = self.repository.connection.execute(
            "SELECT svix_id, event_type, resend_email_id FROM resend_webhook_events WHERE svix_id = ?",
            ("msg_123",),
        ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual("email.delivered", row["event_type"])
        self.assertEqual("re_123", row["resend_email_id"])
        updated_email_log = self.repository.get_email_send_log(email_log.id)
        self.assertIsNotNone(updated_email_log)
        self.assertEqual("delivered", updated_email_log.status)
        self.assertEqual("email.delivered", updated_email_log.last_webhook_event)

    def test_resend_webhook_rejects_invalid_signature(self) -> None:
        payload = json.dumps({"type": "email.failed", "data": {"email_id": "re_456"}})
        headers = self._build_svix_headers(payload, "msg_bad")
        headers["svix-signature"] = "v1,invalid"

        response = self.client.post("/api/webhooks/resend", content=payload, headers=headers)
        self.assertEqual(400, response.status_code)
        self.assertEqual("WEBHOOK_INVALID", response.json()["error_code"])

    def _build_svix_headers(self, payload: str, msg_id: str) -> dict[str, str]:
        timestamp = str(int(time.time()))
        secret_bytes = base64.b64decode(self.webhook_secret.removeprefix("whsec_"))
        signed_content = f"{msg_id}.{timestamp}.{payload}".encode("utf-8")
        signature = base64.b64encode(hmac.new(secret_bytes, signed_content, hashlib.sha256).digest()).decode("utf-8")
        return {
            "svix-id": msg_id,
            "svix-timestamp": timestamp,
            "svix-signature": f"v1,{signature}",
            "content-type": "application/json",
        }
