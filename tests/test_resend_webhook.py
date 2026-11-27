from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import unittest

from tests.support import WEBHOOK_SECRET, HarnessTestCase


def build_signature(msg_id: str, timestamp: str, payload: str) -> str:
    secret = WEBHOOK_SECRET.removeprefix("whsec_")
    secret_bytes = base64.b64decode(secret)
    signed = f"{msg_id}.{timestamp}.{payload}".encode("utf-8")
    digest = hmac.new(secret_bytes, signed, hashlib.sha256).digest()
    return base64.b64encode(digest).decode("utf-8")


class ResendWebhookTest(HarnessTestCase):
    def _headers(self, msg_id: str, payload: str, *, timestamp: str | None = None) -> dict[str, str]:
        stamp = timestamp or str(int(time.time()))
        signature = build_signature(msg_id, stamp, payload)
        return {
            "svix-id": msg_id,
            "svix-timestamp": stamp,
            "svix-signature": f"v1,{signature}",
            "content-type": "application/json",
        }

    def test_delivered_event_updates_email_log(self) -> None:
        log = self.h.repository.create_email_send_log(
            provider="resend",
            scene="register",
            recipient_email="user@example.com",
            recipient_email_masked="u***@example.com",
            subject="code",
            status="sent",
            resend_email_id="re_123",
            error_code=None,
            error_message=None,
            last_webhook_event=None,
            created_at=__import__("app.models", fromlist=["utc_now"]).utc_now(),
        )
        payload = json.dumps({"type": "email.delivered", "data": {"email_id": "re_123"}})
        response = self.h.client.post(
            "/api/webhooks/resend", content=payload, headers=self._headers("msg_1", payload)
        )
        self.assertEqual(200, response.status_code, response.text)
        self.assertTrue(response.json()["received"])
        self.assertEqual("delivered", self.h.repository.get_email_send_log(log.id).status)

    def test_duplicate_event_is_flagged(self) -> None:
        payload = json.dumps({"type": "email.sent", "data": {"email_id": "re_999"}})
        headers = self._headers("msg_dup", payload)
        first = self.h.client.post("/api/webhooks/resend", content=payload, headers=headers)
        second = self.h.client.post("/api/webhooks/resend", content=payload, headers=headers)
        self.assertFalse(first.json()["duplicate"])
        self.assertTrue(second.json()["duplicate"])

    def test_invalid_signature_is_rejected(self) -> None:
        payload = json.dumps({"type": "email.sent", "data": {}})
        headers = {
            "svix-id": "msg_bad",
            "svix-timestamp": str(int(time.time())),
            "svix-signature": "v1,deadbeef",
        }
        response = self.h.client.post("/api/webhooks/resend", content=payload, headers=headers)
        self.assertEqual(400, response.status_code)
        self.assertEqual("WEBHOOK_INVALID", response.json()["error_code"])

    def test_stale_timestamp_is_rejected(self) -> None:
        payload = json.dumps({"type": "email.sent", "data": {}})
        headers = self._headers("msg_old", payload, timestamp="1000000000")
        response = self.h.client.post("/api/webhooks/resend", content=payload, headers=headers)
        self.assertEqual(400, response.status_code)


if __name__ == "__main__":
    unittest.main()
