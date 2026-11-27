from __future__ import annotations

import logging
import os
import unittest
import json
from unittest.mock import patch

from app.account_support import create_email_sender_from_env
from app.email_delivery import (
    EmailDeliveryError,
    FakeEmailSender,
    ResendEmailSender,
    TencentCloudSesEmailSender,
)


class StubResponse:
    def __init__(self, status_code: int, payload: dict | None = None) -> None:
        self.status_code = status_code
        self.payload = payload or {"id": "re_test_email_id"}

    def json(self):
        return self.payload


class StubHttpClient:
    def __init__(self, status_code: int = 200, payload: dict | None = None) -> None:
        self.status_code = status_code
        self.payload = payload
        self.calls: list[dict] = []

    def post(self, url, headers=None, json=None, content=None):
        payload = json
        if content is not None:
            payload = content.decode("utf-8") if isinstance(content, bytes) else content
        self.calls.append({"url": url, "headers": headers, "json": json, "content": content, "payload": payload})
        return StubResponse(self.status_code, self.payload)


class EmailSenderTest(unittest.TestCase):
    def setUp(self) -> None:
        self.log_handler = CollectingHandler()
        self.logger = logging.getLogger("bonusraders.email")
        self.logger.addHandler(self.log_handler)
        self.logger.setLevel(logging.INFO)

    def tearDown(self) -> None:
        self.logger.removeHandler(self.log_handler)

    def test_resend_sender_builds_request_payload(self) -> None:
        client = StubHttpClient(status_code=200)
        sender = ResendEmailSender(
            api_key="resend-key",
            from_email="Bonusraders <no-reply@example.com>",
            http_client=client,
        )

        sender.send_verification_code("user@example.com", "register", "123456")

        self.assertEqual(1, len(client.calls))
        call = client.calls[0]
        self.assertEqual("https://api.resend.com/emails", call["url"])
        self.assertEqual("Bearer resend-key", call["headers"]["Authorization"])
        self.assertEqual("Bonusraders <no-reply@example.com>", call["json"]["from"])
        self.assertEqual(["user@example.com"], call["json"]["to"])
        self.assertIn("验证码", call["json"]["subject"])
        self.assertIn("123456", call["json"]["text"])
        self.assertEqual(["email.send.started", "email.send.succeeded"], [record.event for record in self.log_handler.records])
        self.assertEqual("re_test_email_id", self.log_handler.records[-1].resend_email_id)

    def test_resend_sender_raises_when_provider_fails(self) -> None:
        client = StubHttpClient(status_code=500)
        sender = ResendEmailSender(
            api_key="resend-key",
            from_email="Bonusraders <no-reply@example.com>",
            http_client=client,
        )

        with self.assertRaises(EmailDeliveryError):
            sender.send_verification_code("user@example.com", "delete_account", "654321")
        self.assertEqual("email.send.failed", self.log_handler.records[-1].event)

    def test_email_sender_factory_supports_fake_and_resend(self) -> None:
        with patch.dict(os.environ, {"EMAIL_PROVIDER": "fake"}, clear=False):
            fake_sender = create_email_sender_from_env()
            self.assertIsInstance(fake_sender, FakeEmailSender)

        with patch.dict(
            os.environ,
            {
                "EMAIL_PROVIDER": "resend",
                "RESEND_API_KEY": "resend-key",
                "EMAIL_FROM": "Bonusraders <no-reply@example.com>",
            },
            clear=False,
        ):
            resend_sender = create_email_sender_from_env()
            self.assertIsInstance(resend_sender, ResendEmailSender)

        with patch.dict(
            os.environ,
            {
                "EMAIL_PROVIDER": "tencentcloud",
                "TENCENTCLOUD_SECRET_ID": "secret-id",
                "TENCENTCLOUD_SECRET_KEY": "secret-key",
                "TENCENTCLOUD_SES_REGION": "ap-guangzhou",
                "EMAIL_FROM": "Bonusraders <no-reply@example.com>",
                "TENCENTCLOUD_SES_VERIFICATION_TEMPLATE_ID": "101",
                "TENCENTCLOUD_SES_ACTIVITY_TEMPLATE_ID": "202",
            },
            clear=False,
        ):
            tencent_sender = create_email_sender_from_env()
            self.assertIsInstance(tencent_sender, TencentCloudSesEmailSender)

    def test_email_sender_factory_rejects_unknown_provider(self) -> None:
        with patch.dict(os.environ, {"EMAIL_PROVIDER": "unknown"}, clear=False):
            with self.assertRaises(ValueError):
                create_email_sender_from_env()

    def test_tencent_cloud_sender_builds_template_payload(self) -> None:
        client = StubHttpClient(status_code=200, payload={"Response": {"MessageId": "qcloud-ses-messageid"}})
        sender = TencentCloudSesEmailSender(
            secret_id="secret-id",
            secret_key="secret-key",
            region="ap-guangzhou",
            from_email="Bonusraders <no-reply@example.com>",
            verification_template_id="101",
            http_client=client,
        )

        sender.send_verification_code("user@example.com", "register", "123456")

        self.assertEqual(1, len(client.calls))
        call = client.calls[0]
        self.assertEqual("https://ses.tencentcloudapi.com", call["url"])
        self.assertEqual("SendEmail", call["headers"]["X-TC-Action"])
        self.assertEqual("ap-guangzhou", call["headers"]["X-TC-Region"])
        self.assertIn("TC3-HMAC-SHA256", call["headers"]["Authorization"])
        payload = json.loads(call["payload"])
        self.assertEqual("Bonusraders <no-reply@example.com>", payload["FromEmailAddress"])
        self.assertEqual(["user@example.com"], payload["Destination"])
        self.assertEqual(101, payload["Template"]["TemplateID"])
        template_data = json.loads(payload["Template"]["TemplateData"])
        self.assertEqual("123456", template_data["code"])
        self.assertIn("验证码", payload["Subject"])
        self.assertEqual("qcloud-ses-messageid", self.log_handler.records[-1].resend_email_id)

    def test_tencent_cloud_sender_can_fallback_to_simple_text(self) -> None:
        client = StubHttpClient(status_code=200, payload={"Response": {"MessageId": "qcloud-ses-messageid"}})
        sender = TencentCloudSesEmailSender(
            secret_id="secret-id",
            secret_key="secret-key",
            region="ap-guangzhou",
            from_email="Bonusraders <no-reply@example.com>",
            allow_simple_email=True,
            http_client=client,
        )

        sender.send_activity_match_notification("user@example.com", "活动提醒", "命中一条活动")

        payload = json.loads(client.calls[0]["payload"])
        self.assertEqual("活动提醒", payload["Subject"])
        self.assertIn("Simple", payload)

    def test_tencent_cloud_sender_raises_when_api_returns_error(self) -> None:
        client = StubHttpClient(status_code=200)
        client.post = lambda url, headers=None, json=None, content=None: StubResponse(200, {"Response": {"Error": {"Code": "FailedOperation.WithOutPermission", "Message": "template required"}}})
        sender = TencentCloudSesEmailSender(
            secret_id="secret-id",
            secret_key="secret-key",
            region="ap-guangzhou",
            from_email="Bonusraders <no-reply@example.com>",
            verification_template_id="101",
            http_client=client,
        )

        with self.assertRaises(EmailDeliveryError):
            sender.send_verification_code("user@example.com", "register", "123456")


class CollectingHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)
