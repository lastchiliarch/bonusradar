from __future__ import annotations

from abc import ABC, abstractmethod
import base64
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
import time
from typing import Any

import httpx

from .logging_config import get_logger, mask_email


class EmailDeliveryError(RuntimeError):
    pass


@dataclass(slots=True)
class EmailSendResult:
    provider: str
    status_code: int
    external_message_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class EmailSender(ABC):
    @abstractmethod
    def send_verification_code(self, email: str, scene: str, code: str) -> EmailSendResult:
        raise NotImplementedError

    @abstractmethod
    def send_activity_match_notification(self, email: str, subject: str, text: str) -> EmailSendResult:
        raise NotImplementedError


@dataclass(slots=True)
class MagicLinkEmailSendResult:
    provider: str
    status_code: int
    external_message_id: str | None = None

    def to_dict(self) -> dict[str, str | int | None]:
        return asdict(self)


class MagicLinkEmailSender(ABC):
    @abstractmethod
    def send_magic_link(self, email: str, magic_link: str, redirect_to: str | None) -> MagicLinkEmailSendResult:
        raise NotImplementedError


def build_verification_subject(scene: str) -> str:
    if scene == "change_email":
        return "Bonusraders 邮箱变更验证码"
    if scene == "reactivate":
        return "Bonusraders 账户恢复验证码"
    if scene == "delete_account":
        return "Bonusraders 账户注销验证码"
    return "Bonusraders 注册验证码"


def build_verification_text(scene: str, code: str) -> str:
    action_label = {
        "change_email": "邮箱变更",
        "reactivate": "恢复账户",
        "delete_account": "注销账户",
    }.get(scene, "注册")
    return f"你正在进行{action_label}操作，验证码是：{code}。10 分钟内有效。"


def build_magic_link_text(magic_link: str, redirect_to: str | None) -> str:
    if redirect_to:
        return f"点击登录 Bonusraders：{magic_link}\n\n登录后会继续跳转到：{redirect_to}"
    return f"点击登录 Bonusraders：{magic_link}"


class FakeEmailSender(EmailSender):
    def __init__(self) -> None:
        self.messages: list[dict[str, str]] = []
        self.activity_messages: list[dict[str, str]] = []

    def send_verification_code(self, email: str, scene: str, code: str) -> EmailSendResult:
        self.messages.append({"email": email, "scene": scene, "code": code})
        return EmailSendResult(provider="fake", status_code=200, external_message_id=f"fake_{len(self.messages)}")

    def send_activity_match_notification(self, email: str, subject: str, text: str) -> EmailSendResult:
        self.activity_messages.append({"email": email, "subject": subject, "text": text})
        return EmailSendResult(
            provider="fake",
            status_code=200,
            external_message_id=f"fake_activity_{len(self.activity_messages)}",
        )


class FakeMagicLinkEmailSender(MagicLinkEmailSender):
    def __init__(self) -> None:
        self.messages: list[dict[str, str | None]] = []

    def send_magic_link(self, email: str, magic_link: str, redirect_to: str | None) -> MagicLinkEmailSendResult:
        self.messages.append(
            {
                "email": email,
                "magic_link": magic_link,
                "redirect_to": redirect_to,
            }
        )
        return MagicLinkEmailSendResult(provider="fake_magic_link", status_code=200, external_message_id=f"fake_{len(self.messages)}")


class ResendEmailSender(EmailSender):
    api_url = "https://api.resend.com/emails"

    def __init__(
        self,
        api_key: str,
        from_email: str,
        http_client: Any | None = None,
    ) -> None:
        if not api_key:
            raise ValueError("RESEND_API_KEY is required")
        if not from_email:
            raise ValueError("EMAIL_FROM is required")
        self.api_key = api_key
        self.from_email = from_email
        self.http_client = http_client or httpx.Client(timeout=10.0)
        self.logger = get_logger("bonusraders.email")

    def send_verification_code(self, email: str, scene: str, code: str) -> EmailSendResult:
        return self._send_text_email(
            email,
            scene=scene,
            subject=build_verification_subject(scene),
            text=build_verification_text(scene, code),
        )

    def send_activity_match_notification(self, email: str, subject: str, text: str) -> EmailSendResult:
        return self._send_text_email(email, scene="activity_match", subject=subject, text=text)

    def _send_text_email(self, email: str, scene: str, subject: str, text: str) -> EmailSendResult:
        started_at = time.perf_counter()
        self.logger.info(
            "email send started",
            extra={
                "event": "email.send.started",
                "provider": "resend",
                "scene": scene,
                "email_masked": mask_email(email),
            },
        )
        response = self.http_client.post(
            self.api_url,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            json={
                "from": self.from_email,
                "to": [email],
                "subject": subject,
                "text": text,
            },
        )
        duration_ms = int((time.perf_counter() - started_at) * 1000)
        response_json = {}
        if hasattr(response, "json"):
            try:
                response_json = response.json()
            except Exception:
                response_json = {}
        resend_email_id = response_json.get("id") if isinstance(response_json, dict) else None
        if response.status_code >= 400:
            self.logger.warning(
                "email send failed",
                extra={
                    "event": "email.send.failed",
                    "provider": "resend",
                    "scene": scene,
                    "email_masked": mask_email(email),
                    "status_code": response.status_code,
                    "duration_ms": duration_ms,
                    "error_code": "EMAIL_SEND_FAILED",
                },
            )
            raise EmailDeliveryError(f"resend email send failed: {response.status_code}")
        self.logger.info(
            "email send succeeded",
            extra={
                "event": "email.send.succeeded",
                "provider": "resend",
                "scene": scene,
                "email_masked": mask_email(email),
                "status_code": response.status_code,
                "duration_ms": duration_ms,
                "resend_email_id": resend_email_id,
            },
        )
        return EmailSendResult(provider="resend", status_code=response.status_code, external_message_id=resend_email_id)


class ResendMagicLinkEmailSender(MagicLinkEmailSender):
    api_url = "https://api.resend.com/emails"

    def __init__(self, api_key: str, from_email: str, http_client: Any | None = None) -> None:
        if not api_key:
            raise ValueError("RESEND_API_KEY is required")
        if not from_email:
            raise ValueError("EMAIL_FROM is required")
        self.api_key = api_key
        self.from_email = from_email
        self.http_client = http_client or httpx.Client(timeout=10.0)
        self.logger = get_logger("bonusraders.email")

    def send_magic_link(self, email: str, magic_link: str, redirect_to: str | None) -> MagicLinkEmailSendResult:
        self.logger.info(
            "magic link email send started",
            extra={
                "event": "email.send.started",
                "provider": "resend",
                "scene": "auth_magic_link",
                "email_masked": mask_email(email),
            },
        )
        response = self.http_client.post(
            self.api_url,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            json={
                "from": self.from_email,
                "to": [email],
                "subject": "Bonusraders 登录链接",
                "text": build_magic_link_text(magic_link, redirect_to),
            },
        )
        response_json = {}
        if hasattr(response, "json"):
            try:
                response_json = response.json()
            except Exception:
                response_json = {}
        external_id = response_json.get("id") if isinstance(response_json, dict) else None
        if response.status_code >= 400:
            self.logger.warning(
                "magic link email send failed",
                extra={
                    "event": "email.send.failed",
                    "provider": "resend",
                    "scene": "auth_magic_link",
                    "email_masked": mask_email(email),
                    "status_code": response.status_code,
                    "error_code": "EMAIL_SEND_FAILED",
                },
            )
            raise EmailDeliveryError(f"resend magic link send failed: {response.status_code}")
        self.logger.info(
            "magic link email send succeeded",
            extra={
                "event": "email.send.succeeded",
                "provider": "resend",
                "scene": "auth_magic_link",
                "email_masked": mask_email(email),
                "status_code": response.status_code,
                "resend_email_id": external_id,
            },
        )
        return MagicLinkEmailSendResult(provider="resend", status_code=response.status_code, external_message_id=external_id)


class TencentCloudSesClient:
    service = "ses"
    host = "ses.tencentcloudapi.com"
    endpoint = f"https://{host}"
    version = "2020-10-02"
    algorithm = "TC3-HMAC-SHA256"

    def __init__(
        self,
        secret_id: str,
        secret_key: str,
        region: str,
        http_client: Any | None = None,
    ) -> None:
        if not secret_id:
            raise ValueError("TENCENTCLOUD_SECRET_ID is required")
        if not secret_key:
            raise ValueError("TENCENTCLOUD_SECRET_KEY is required")
        self.secret_id = secret_id
        self.secret_key = secret_key
        self.region = region or "ap-guangzhou"
        self.http_client = http_client or httpx.Client(timeout=10.0)

    def send_email(self, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        action = "SendEmail"
        request_payload = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        timestamp = int(time.time())
        date = datetime.fromtimestamp(timestamp, timezone.utc).strftime("%Y-%m-%d")
        authorization = self._build_authorization(request_payload, action, timestamp, date)
        headers = {
            "Authorization": authorization,
            "Content-Type": "application/json; charset=utf-8",
            "Host": self.host,
            "X-TC-Action": action,
            "X-TC-Timestamp": str(timestamp),
            "X-TC-Version": self.version,
            "X-TC-Region": self.region,
        }
        response = self.http_client.post(self.endpoint, headers=headers, content=request_payload.encode("utf-8"))
        response_json = {}
        if hasattr(response, "json"):
            try:
                response_json = response.json()
            except Exception:
                response_json = {}
        return response.status_code, response_json if isinstance(response_json, dict) else {}

    def _build_authorization(self, payload: str, action: str, timestamp: int, date: str) -> str:
        credential_scope = f"{date}/{self.service}/tc3_request"
        canonical_headers = f"content-type:application/json; charset=utf-8\nhost:{self.host}\n"
        signed_headers = "content-type;host"
        canonical_request = "\n".join(
            [
                "POST",
                "/",
                "",
                canonical_headers,
                signed_headers,
                hashlib.sha256(payload.encode("utf-8")).hexdigest(),
            ]
        )
        string_to_sign = "\n".join(
            [
                self.algorithm,
                str(timestamp),
                credential_scope,
                hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
            ]
        )
        secret_date = self._sign(("TC3" + self.secret_key).encode("utf-8"), date)
        secret_service = self._sign(secret_date, self.service)
        secret_signing = self._sign(secret_service, "tc3_request")
        signature = hmac.new(secret_signing, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
        return (
            f"{self.algorithm} Credential={self.secret_id}/{credential_scope}, "
            f"SignedHeaders={signed_headers}, Signature={signature}"
        )

    @staticmethod
    def _sign(key: bytes, message: str) -> bytes:
        return hmac.new(key, message.encode("utf-8"), hashlib.sha256).digest()


class TencentCloudSesEmailSender(EmailSender):
    provider_name = "tencent_cloud_ses"

    def __init__(
        self,
        secret_id: str,
        secret_key: str,
        region: str,
        from_email: str,
        reply_to: str | None = None,
        verification_template_id: str | None = None,
        activity_template_id: str | None = None,
        allow_simple_email: bool = False,
        trigger_type: int = 1,
        http_client: Any | None = None,
    ) -> None:
        if not from_email:
            raise ValueError("EMAIL_FROM is required")
        self.from_email = from_email
        self.reply_to = reply_to
        self.verification_template_id = verification_template_id
        self.activity_template_id = activity_template_id
        self.allow_simple_email = allow_simple_email
        self.trigger_type = trigger_type
        self.client = TencentCloudSesClient(secret_id, secret_key, region, http_client=http_client)
        self.logger = get_logger("bonusraders.email")

    def send_verification_code(self, email: str, scene: str, code: str) -> EmailSendResult:
        subject = build_verification_subject(scene)
        text = build_verification_text(scene, code)
        if self.verification_template_id:
            return self._send_email(
                email=email,
                scene=scene,
                subject=subject,
                template_id=self.verification_template_id,
                template_data={
                    "subject": subject,
                    "scene": scene,
                    "action_label": {
                        "change_email": "邮箱变更",
                        "reactivate": "恢复账户",
                        "delete_account": "注销账户",
                    }.get(scene, "注册"),
                    "code": code,
                    "text": text,
                },
            )
        if not self.allow_simple_email:
            raise ValueError("TENCENTCLOUD_SES_VERIFICATION_TEMPLATE_ID is required unless TENCENTCLOUD_SES_ALLOW_SIMPLE_EMAIL=true")
        return self._send_email(email=email, scene=scene, subject=subject, text=text)

    def send_activity_match_notification(self, email: str, subject: str, text: str) -> EmailSendResult:
        if self.activity_template_id:
            return self._send_email(
                email=email,
                scene="activity_match",
                subject=subject,
                template_id=self.activity_template_id,
                template_data={"subject": subject, "text": text},
            )
        if not self.allow_simple_email:
            raise ValueError("TENCENTCLOUD_SES_ACTIVITY_TEMPLATE_ID is required unless TENCENTCLOUD_SES_ALLOW_SIMPLE_EMAIL=true")
        return self._send_email(email=email, scene="activity_match", subject=subject, text=text)

    def _send_email(
        self,
        *,
        email: str,
        scene: str,
        subject: str,
        template_id: str | None = None,
        template_data: dict[str, Any] | None = None,
        text: str | None = None,
    ) -> EmailSendResult:
        payload: dict[str, Any] = {
            "FromEmailAddress": self.from_email,
            "Destination": [email],
            "Subject": subject,
            "TriggerType": self.trigger_type,
        }
        if self.reply_to:
            payload["ReplyToAddresses"] = self.reply_to
        if template_id:
            payload["Template"] = {
                "TemplateID": int(template_id),
                "TemplateData": json.dumps(template_data or {}, ensure_ascii=False, separators=(",", ":")),
            }
        elif text is not None:
            payload["Simple"] = {
                "Text": base64.b64encode(text.encode("utf-8")).decode("ascii"),
            }
        else:
            raise ValueError("either template_id or text is required")
        return self._perform_send(email=email, scene=scene, payload=payload)

    def _perform_send(self, *, email: str, scene: str, payload: dict[str, Any]) -> EmailSendResult:
        started_at = time.perf_counter()
        self.logger.info(
            "email send started",
            extra={
                "event": "email.send.started",
                "provider": self.provider_name,
                "scene": scene,
                "email_masked": mask_email(email),
            },
        )
        status_code, response_json = self.client.send_email(payload)
        duration_ms = int((time.perf_counter() - started_at) * 1000)
        response_body = response_json.get("Response") if isinstance(response_json, dict) else None
        if not isinstance(response_body, dict):
            response_body = {}
        error = response_body.get("Error")
        message_id = response_body.get("MessageId")
        if status_code >= 400 or isinstance(error, dict):
            error_code = error.get("Code") if isinstance(error, dict) else "EMAIL_SEND_FAILED"
            error_message = error.get("Message") if isinstance(error, dict) else f"http {status_code}"
            self.logger.warning(
                "email send failed",
                extra={
                    "event": "email.send.failed",
                    "provider": self.provider_name,
                    "scene": scene,
                    "email_masked": mask_email(email),
                    "status_code": status_code,
                    "duration_ms": duration_ms,
                    "error_code": error_code,
                },
            )
            raise EmailDeliveryError(f"tencent cloud ses email send failed: {error_code} {error_message}".strip())
        self.logger.info(
            "email send succeeded",
            extra={
                "event": "email.send.succeeded",
                "provider": self.provider_name,
                "scene": scene,
                "email_masked": mask_email(email),
                "status_code": status_code,
                "duration_ms": duration_ms,
                "resend_email_id": message_id,
            },
        )
        return EmailSendResult(provider=self.provider_name, status_code=status_code, external_message_id=message_id)


class TencentCloudSesMagicLinkEmailSender(MagicLinkEmailSender):
    provider_name = "tencent_cloud_ses"

    def __init__(
        self,
        secret_id: str,
        secret_key: str,
        region: str,
        from_email: str,
        reply_to: str | None = None,
        magic_link_template_id: str | None = None,
        allow_simple_email: bool = False,
        trigger_type: int = 1,
        http_client: Any | None = None,
    ) -> None:
        if not from_email:
            raise ValueError("EMAIL_FROM is required")
        self.from_email = from_email
        self.reply_to = reply_to
        self.magic_link_template_id = magic_link_template_id
        self.allow_simple_email = allow_simple_email
        self.trigger_type = trigger_type
        self.client = TencentCloudSesClient(secret_id, secret_key, region, http_client=http_client)
        self.logger = get_logger("bonusraders.email")

    def send_magic_link(self, email: str, magic_link: str, redirect_to: str | None) -> MagicLinkEmailSendResult:
        text = build_magic_link_text(magic_link, redirect_to)
        payload: dict[str, Any] = {
            "FromEmailAddress": self.from_email,
            "Destination": [email],
            "Subject": "Bonusraders 登录链接",
            "TriggerType": self.trigger_type,
        }
        if self.reply_to:
            payload["ReplyToAddresses"] = self.reply_to
        if self.magic_link_template_id:
            payload["Template"] = {
                "TemplateID": int(self.magic_link_template_id),
                "TemplateData": json.dumps(
                    {
                        "subject": "Bonusraders 登录链接",
                        "magic_link": magic_link,
                        "redirect_to": redirect_to or "",
                        "text": text,
                    },
                    ensure_ascii=False,
                    separators=(",", ":"),
                ),
            }
        elif self.allow_simple_email:
            payload["Simple"] = {
                "Text": base64.b64encode(text.encode("utf-8")).decode("ascii"),
            }
        else:
            raise ValueError("TENCENTCLOUD_SES_MAGIC_LINK_TEMPLATE_ID is required unless TENCENTCLOUD_SES_ALLOW_SIMPLE_EMAIL=true")
        self.logger.info(
            "magic link email send started",
            extra={
                "event": "email.send.started",
                "provider": self.provider_name,
                "scene": "auth_magic_link",
                "email_masked": mask_email(email),
            },
        )
        status_code, response_json = self.client.send_email(payload)
        response_body = response_json.get("Response") if isinstance(response_json, dict) else None
        if not isinstance(response_body, dict):
            response_body = {}
        error = response_body.get("Error")
        message_id = response_body.get("MessageId")
        if status_code >= 400 or isinstance(error, dict):
            error_code = error.get("Code") if isinstance(error, dict) else "EMAIL_SEND_FAILED"
            error_message = error.get("Message") if isinstance(error, dict) else f"http {status_code}"
            self.logger.warning(
                "magic link email send failed",
                extra={
                    "event": "email.send.failed",
                    "provider": self.provider_name,
                    "scene": "auth_magic_link",
                    "email_masked": mask_email(email),
                    "status_code": status_code,
                    "error_code": error_code,
                },
            )
            raise EmailDeliveryError(f"tencent cloud ses magic link send failed: {error_code} {error_message}".strip())
        self.logger.info(
            "magic link email send succeeded",
            extra={
                "event": "email.send.succeeded",
                "provider": self.provider_name,
                "scene": "auth_magic_link",
                "email_masked": mask_email(email),
                "status_code": status_code,
                "resend_email_id": message_id,
            },
        )
        return MagicLinkEmailSendResult(provider=self.provider_name, status_code=status_code, external_message_id=message_id)


def normalize_email_provider(provider: str) -> str:
    normalized = provider.strip().lower()
    if normalized in {"tencent", "tencentcloud", "tencent_cloud", "tencent-cloud", "ses", "tencent_cloud_ses"}:
        return "tencent_cloud_ses"
    return normalized


def create_email_sender_from_env() -> EmailSender:
    provider = normalize_email_provider(os.getenv("EMAIL_PROVIDER", "fake"))
    if provider == "fake":
        return FakeEmailSender()
    if provider == "resend":
        return ResendEmailSender(
            api_key=os.getenv("RESEND_API_KEY", ""),
            from_email=os.getenv("EMAIL_FROM", ""),
        )
    if provider == "tencent_cloud_ses":
        return TencentCloudSesEmailSender(
            secret_id=os.getenv("TENCENTCLOUD_SECRET_ID", ""),
            secret_key=os.getenv("TENCENTCLOUD_SECRET_KEY", ""),
            region=os.getenv("TENCENTCLOUD_SES_REGION", "ap-guangzhou"),
            from_email=os.getenv("EMAIL_FROM", ""),
            reply_to=os.getenv("EMAIL_REPLY_TO") or None,
            verification_template_id=os.getenv("TENCENTCLOUD_SES_VERIFICATION_TEMPLATE_ID") or None,
            activity_template_id=os.getenv("TENCENTCLOUD_SES_ACTIVITY_TEMPLATE_ID") or None,
            allow_simple_email=os.getenv("TENCENTCLOUD_SES_ALLOW_SIMPLE_EMAIL", "").strip().lower() in {"1", "true", "yes", "on"},
            trigger_type=int(os.getenv("TENCENTCLOUD_SES_TRIGGER_TYPE", "1")),
        )
    raise ValueError(f"unsupported EMAIL_PROVIDER: {provider}")


def create_magic_link_sender_from_env() -> MagicLinkEmailSender:
    provider = normalize_email_provider(os.getenv("EMAIL_PROVIDER", "fake"))
    if provider == "fake":
        return FakeMagicLinkEmailSender()
    if provider == "resend":
        return ResendMagicLinkEmailSender(
            api_key=os.getenv("RESEND_API_KEY", ""),
            from_email=os.getenv("EMAIL_FROM", ""),
        )
    if provider == "tencent_cloud_ses":
        return TencentCloudSesMagicLinkEmailSender(
            secret_id=os.getenv("TENCENTCLOUD_SECRET_ID", ""),
            secret_key=os.getenv("TENCENTCLOUD_SECRET_KEY", ""),
            region=os.getenv("TENCENTCLOUD_SES_REGION", "ap-guangzhou"),
            from_email=os.getenv("EMAIL_FROM", ""),
            reply_to=os.getenv("EMAIL_REPLY_TO") or None,
            magic_link_template_id=os.getenv("TENCENTCLOUD_SES_MAGIC_LINK_TEMPLATE_ID") or None,
            allow_simple_email=os.getenv("TENCENTCLOUD_SES_ALLOW_SIMPLE_EMAIL", "").strip().lower() in {"1", "true", "yes", "on"},
            trigger_type=int(os.getenv("TENCENTCLOUD_SES_TRIGGER_TYPE", "1")),
        )
    raise ValueError(f"unsupported EMAIL_PROVIDER: {provider}")
