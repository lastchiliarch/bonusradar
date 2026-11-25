from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import base64
import json
import logging
import os
import re
from typing import Any

from openai import AsyncOpenAI, DefaultAsyncHttpxClient

from .user_card_catalog import get_user_card_bank_label, normalize_user_card_bank_code


logger = logging.getLogger("bonusraders.activity_parser")


@dataclass(slots=True)
class ActivityDraftParseResult:
    parsed_fields: dict[str, Any]
    warnings: list[str]
    confidence: float
    parser_status: str
    extracted_text: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "parsed_fields": self.parsed_fields,
            "warnings": self.warnings,
            "confidence": self.confidence,
            "parser_status": self.parser_status,
            "extracted_text": self.extracted_text,
        }


class ActivityDraftParser:
    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str | None = None,
        base_url: str | None = None,
        provider: str | None = None,
        proxy_url: str | None = None,
        timeout: float | None = None,
        max_retries: int | None = None,
    ) -> None:
        self.provider = self._normalize_provider(
            provider
            if provider is not None
            else self._first_env("ACTIVITY_PARSE_PROVIDER", "LLM_PROVIDER", default="openai_compatible")
        )
        self.api_key = (
            api_key
            if api_key is not None
            else self._first_env("ACTIVITY_PARSE_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "LLM_API_KEY", "OPENAI_API_KEY")
        ).strip()
        self.model = (
            model
            if model is not None
            else self._first_env("ACTIVITY_PARSE_MODEL", "LLM_MODEL")
        ).strip()
        self.base_url = (
            base_url
            if base_url is not None
            else self._first_env(
                "ACTIVITY_PARSE_BASE_URL",
                "LLM_BASE_URL",
                "OPENAI_BASE_URL",
            )
        ).rstrip("/")
        self.proxy_url = (
            proxy_url
            if proxy_url is not None
            else self._first_env("ACTIVITY_PARSE_PROXY", "LLM_PROXY")
        ).strip()
        self.timeout = timeout if timeout is not None else self._float_env("ACTIVITY_PARSE_TIMEOUT", "LLM_TIMEOUT", default=12.0)
        self.max_retries = (
            max_retries
            if max_retries is not None
            else self._int_env("ACTIVITY_PARSE_MAX_RETRIES", "LLM_MAX_RETRIES", default=0)
        )

    @staticmethod
    def _first_env(*names: str, default: str = "") -> str:
        for name in names:
            value = os.getenv(name)
            if value:
                return value
        return default

    @classmethod
    def _float_env(cls, *names: str, default: float) -> float:
        value = cls._first_env(*names)
        if not value:
            return default
        try:
            return float(value)
        except ValueError:
            return default

    @classmethod
    def _int_env(cls, *names: str, default: int) -> int:
        value = cls._first_env(*names)
        if not value:
            return default
        try:
            return int(value)
        except ValueError:
            return default

    @staticmethod
    def _normalize_provider(provider: str) -> str:
        normalized = provider.strip().lower().replace("-", "_")
        if normalized in {"gemini", "google", "google_gemini"}:
            return "gemini"
        return "openai_compatible"

    async def parse(
        self,
        *,
        note: str | None = None,
        image_bytes: bytes | None = None,
        image_content_type: str | None = None,
    ) -> ActivityDraftParseResult:
        combined_text = (note or "").strip()
        if image_bytes and self.api_key and self.model and self.base_url:
            try:
                vision_result = await self._parse_with_openai_sdk_chat(
                    note=combined_text,
                    image_bytes=image_bytes,
                    image_content_type=image_content_type or "image/png",
                )
                heuristic = self._heuristic_parse(
                    "\n".join(filter(None, [combined_text, vision_result.get("extracted_text")]))
                )
                merged_fields = {**heuristic.parsed_fields, **(vision_result.get("parsed_fields") or {})}
                warnings = list(dict.fromkeys([*heuristic.warnings, *(vision_result.get("warnings") or [])]))
                self._finalize_defaults(merged_fields, warnings)
                confidence = float(vision_result.get("confidence") or heuristic.confidence or 0.0)
                return ActivityDraftParseResult(
                    parsed_fields=merged_fields,
                    warnings=warnings,
                    confidence=max(0.0, min(1.0, confidence)),
                    parser_status="vision",
                    extracted_text=vision_result.get("extracted_text"),
                )
            except Exception as error:
                logger.warning(
                    "vision activity draft parse failed; falling back to heuristic parser",
                    extra={
                        "event": "activity_draft_parse.vision_failed",
                        "provider": self.provider,
                        "model": self.model,
                        "base_url": self.base_url,
                        "proxy_configured": bool(self.proxy_url),
                        "timeout": self.timeout,
                        "max_retries": self.max_retries,
                        "exception_type": error.__class__.__name__,
                        "exception": str(error),
                    },
                    exc_info=True,
                )
                fallback = self._heuristic_parse(combined_text)
                fallback.warnings.append("视觉识别接口暂时不可用，已使用基础文本解析。")
                self._finalize_defaults(fallback.parsed_fields, fallback.warnings)
                return fallback
        heuristic = self._heuristic_parse(combined_text)
        self._finalize_defaults(heuristic.parsed_fields, heuristic.warnings)
        if image_bytes and (not self.api_key or not self.model or not self.base_url):
            heuristic.warnings.append("未配置视觉识别接口或模型，当前只根据一句话做了基础预填。")
        return heuristic

    async def _parse_with_openai_sdk_chat(
        self,
        *,
        note: str,
        image_bytes: bytes,
        image_content_type: str,
    ) -> dict[str, Any]:
        image_base64 = base64.b64encode(image_bytes).decode("ascii")
        image_url = f"data:{image_content_type};base64,{image_base64}"
        schema = {
            "name": "activity_draft",
            "schema": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "parsed_fields": {"type": "object"},
                    "warnings": {"type": "array", "items": {"type": "string"}},
                    "confidence": {"type": "number"},
                    "extracted_text": {"type": "string"},
                },
                "required": ["parsed_fields", "warnings", "confidence", "extracted_text"],
            },
            "strict": True,
        }
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": self._system_prompt()},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": f"用户描述：{note or '（无）'}"},
                        {"type": "image_url", "image_url": {"url": image_url}},
                    ],
                },
            ],
            "response_format": {"type": "json_schema", "json_schema": schema},
        }
        async with self._openai_client() as client:
            response = await client.chat.completions.create(**payload)
        content = response.choices[0].message.content
        if isinstance(content, list):
            text = "".join(
                getattr(item, "text", "") if not isinstance(item, dict) else item.get("text", "")
                for item in content
                if (getattr(item, "type", None) or (item.get("type") if isinstance(item, dict) else None)) in {"text", "output_text"}
            )
        else:
            text = content or ""
        parsed = self._load_json_text(text)
        if not isinstance(parsed.get("parsed_fields"), dict):
            parsed["parsed_fields"] = {}
        return parsed

    def _openai_client(self) -> AsyncOpenAI:
        options: dict[str, Any] = {
            "api_key": self.api_key,
            "base_url": self.base_url,
            "timeout": self.timeout,
            "max_retries": self.max_retries,
        }
        if self.proxy_url:
            options["http_client"] = DefaultAsyncHttpxClient(proxy=self.proxy_url, timeout=self.timeout)
        return AsyncOpenAI(**options)

    @staticmethod
    def _load_json_text(text: str) -> dict[str, Any]:
        stripped = (text or "").strip()
        if stripped.startswith("```"):
            stripped = re.sub(r"^```(?:json)?\s*", "", stripped)
            stripped = re.sub(r"\s*```$", "", stripped)
        parsed = json.loads(stripped)
        return parsed if isinstance(parsed, dict) else {}

    @staticmethod
    def _system_prompt() -> str:
        return (
            "你是银行卡活动录入助手。请从截图和一句话描述里抽取活动信息，"
            "返回适合表单预填的 JSON。优先抽取 title、summary、content、reward_detail、"
            "participation_condition、tags、event_type_code、issuer_bank_code、issuer_bank_name、"
            "country_code、region_code、start_at、end_at、estimated_value_amount、card_network_code。"
            "如果截图没有明确写出卡组织，不要编造，留空即可。"
            "日期请输出 ISO 8601 带时区格式；如果只看得到截止日，start_at 可留空。"
            "event_type_code 只允许 cashback、lottery、points、welcome_bonus、spend_target、travel、shopping。"
            "country_code 用两位大写国家码；香港请用 HK。region_code 如果是香港也可填 HK。"
        )

    def _heuristic_parse(self, text: str) -> ActivityDraftParseResult:
        parsed_fields: dict[str, Any] = {}
        warnings: list[str] = []
        normalized_text = (text or "").strip()
        if not normalized_text:
            return ActivityDraftParseResult(parsed_fields, ["请先输入一句话描述，或上传活动截图。"], 0.0, "heuristic")

        issuer_code = self._infer_issuer_bank_code(normalized_text)
        if issuer_code:
            parsed_fields["issuer_bank_code"] = issuer_code
            parsed_fields["issuer_bank_name"] = get_user_card_bank_label(issuer_code)
        event_type = self._infer_event_type(normalized_text)
        if event_type:
            parsed_fields["event_type_code"] = event_type
        country_code, region_code = self._infer_region(normalized_text, issuer_code)
        if country_code:
            parsed_fields["country_code"] = country_code
        if region_code:
            parsed_fields["region_code"] = region_code
        end_at = self._extract_end_at(normalized_text)
        if end_at:
            parsed_fields["end_at"] = end_at
        max_amount = self._extract_money_amount(normalized_text)
        if max_amount is not None and any(token in normalized_text for token in ("返现", "立减", "奖赏", "奖励")):
            parsed_fields["estimated_value_amount"] = max_amount
        participation = self._extract_condition(normalized_text)
        if participation:
            parsed_fields["participation_condition"] = participation
        reward = self._extract_reward_detail(normalized_text)
        if reward:
            parsed_fields["reward_detail"] = reward
        title = self._build_title(normalized_text, parsed_fields)
        if title:
            parsed_fields["title"] = title
        summary = self._build_summary(parsed_fields, normalized_text)
        if summary:
            parsed_fields["summary"] = summary
        content = normalized_text
        if content:
            parsed_fields["content"] = content
        tags = self._build_tags(parsed_fields, normalized_text)
        if tags:
            parsed_fields["tags"] = tags
        parsed_fields.setdefault("activity_type", "bank")
        warnings.extend(self._build_missing_field_warnings(parsed_fields))
        confidence = 0.25
        if issuer_code:
            confidence += 0.2
        if event_type:
            confidence += 0.2
        if end_at:
            confidence += 0.2
        if participation or reward:
            confidence += 0.1
        return ActivityDraftParseResult(parsed_fields, warnings, min(confidence, 0.95), "heuristic")

    def _finalize_defaults(self, parsed_fields: dict[str, Any], warnings: list[str]) -> None:
        if not parsed_fields.get("start_at"):
            parsed_fields["start_at"] = datetime.now(timezone.utc).replace(
                hour=0, minute=0, second=0, microsecond=0
            ).isoformat()
            warnings.append("开始时间未识别到，先按今天 00:00 预填，请提交前确认。")
        if parsed_fields.get("end_at") and parsed_fields["start_at"] >= parsed_fields["end_at"]:
            start_at = datetime.fromisoformat(parsed_fields["end_at"]) - timedelta(days=30)
            parsed_fields["start_at"] = start_at.isoformat()
            warnings.append("开始时间被自动回拨到截止日前 30 天，请提交前确认。")

    def _infer_issuer_bank_code(self, text: str) -> str | None:
        candidates = ("bea_hk", "hsbc_hk", "hsbc_cn", "cmb_cn", "citic_cn", "boc_cn")
        lowered = text.casefold()
        for candidate in candidates:
            label = get_user_card_bank_label(candidate) or ""
            if normalize_user_card_bank_code(candidate) == candidate and (
                candidate in lowered or label.casefold() in lowered or self._contains_bank_alias(candidate, text)
            ):
                return candidate
        normalized = normalize_user_card_bank_code(text)
        return normalized if normalized in candidates else None

    @staticmethod
    def _contains_bank_alias(candidate: str, text: str) -> bool:
        alias_map = {
            "bea_hk": ("东亚", "东亚银行", "bank of east asia", "bea"),
            "hsbc_hk": ("香港汇丰", "汇丰香港", "hsbc hk"),
            "hsbc_cn": ("汇丰中国", "中国汇丰", "hsbc cn"),
            "cmb_cn": ("招行", "招商"),
            "citic_cn": ("中信",),
            "boc_cn": ("中行", "中国银行"),
        }
        lowered = text.casefold()
        return any(alias.casefold() in lowered for alias in alias_map.get(candidate, ()))

    @staticmethod
    def _infer_event_type(text: str) -> str | None:
        checks = [
            ("points", ("积分", "里数", "外币签账", "奖分")),
            ("cashback", ("返现", "回赠", "立减", "刷返")),
            ("lottery", ("抽奖", "抽签")),
            ("welcome_bonus", ("迎新", "新户", "首刷礼")),
            ("spend_target", ("达标", "消费满", "签账满", "刷满")),
            ("travel", ("机场", "贵宾厅", "酒店", "里程")),
            ("shopping", ("购物", "商超", "电商")),
        ]
        for code, aliases in checks:
            if any(alias in text for alias in aliases):
                return code
        return None

    @staticmethod
    def _infer_region(text: str, issuer_code: str | None) -> tuple[str | None, str | None]:
        if "香港" in text or "港币" in text or issuer_code == "bea_hk":
            return "HK", "HK"
        if "上海" in text:
            return "CN", "SH"
        if "中国" in text:
            return "CN", None
        return (None, None)

    @staticmethod
    def _extract_end_at(text: str) -> str | None:
        patterns = [
            r"(?:截止|至|到|推广期至|有效期至)\s*(\d{4})[./年-](\d{1,2})[./月-](\d{1,2})",
            r"(?:截止|至|到|推广期至|有效期至)\s*(\d{1,2})[./月-](\d{1,2})日?",
        ]
        for index, pattern in enumerate(patterns):
            match = re.search(pattern, text)
            if not match:
                continue
            if index == 0:
                year, month, day = (int(value) for value in match.groups())
            else:
                today = datetime.now(timezone.utc)
                year = today.year
                month, day = (int(value) for value in match.groups())
            return datetime(year, month, day, 23, 59, 59, tzinfo=timezone.utc).isoformat()
        return None

    @staticmethod
    def _extract_money_amount(text: str) -> float | None:
        matches = re.findall(r"(?:HK\$|港币|人民币|¥|￥)\s*([0-9][0-9,]*(?:\.\d{1,2})?)", text, flags=re.IGNORECASE)
        if not matches:
            return None
        amounts = [float(value.replace(",", "")) for value in matches]
        return max(amounts) if amounts else None

    @staticmethod
    def _extract_condition(text: str) -> str | None:
        patterns = [
            r"(签账满[^，。\n]+)",
            r"(消费满[^，。\n]+)",
            r"(外币签账[^，。\n]+)",
            r"(累积消费[^，。\n]+)",
        ]
        for pattern in patterns:
            match = re.search(pattern, text)
            if match:
                return match.group(1).strip()
        return None

    @staticmethod
    def _extract_reward_detail(text: str) -> str | None:
        lines = [line.strip(" ，。") for line in re.split(r"[\n\r]+", text) if line.strip()]
        reward_lines = [
            line for line in lines
            if any(keyword in line for keyword in ("奖赏", "积分", "里", "回赠", "额外签账", "每阶段", "可获"))
        ]
        if reward_lines:
            return "\n".join(reward_lines[:6])
        return None

    @staticmethod
    def _build_title(text: str, parsed_fields: dict[str, Any]) -> str | None:
        issuer = parsed_fields.get("issuer_bank_name") or parsed_fields.get("issuer_bank_code")
        event_type = parsed_fields.get("event_type_code")
        event_map = {
            "points": "外币积分活动",
            "cashback": "返现活动",
            "spend_target": "消费达标活动",
            "lottery": "抽奖活动",
            "welcome_bonus": "迎新活动",
            "travel": "出行权益活动",
            "shopping": "购物活动",
        }
        if issuer and event_type:
            return f"{issuer}{event_map.get(event_type, '活动')}"
        first_line = text.splitlines()[0].strip() if text.strip() else ""
        return first_line[:60] if first_line else None

    @staticmethod
    def _build_summary(parsed_fields: dict[str, Any], text: str) -> str | None:
        summary_parts = [
            parsed_fields.get("participation_condition"),
            parsed_fields.get("reward_detail"),
        ]
        summary = "；".join(part for part in summary_parts if part)
        if summary:
            return summary[:120]
        compact = re.sub(r"\s+", " ", text).strip()
        return compact[:120] if compact else None

    @staticmethod
    def _build_tags(parsed_fields: dict[str, Any], text: str) -> str | None:
        tags: list[str] = []
        issuer = parsed_fields.get("issuer_bank_name")
        if issuer:
            tags.append(issuer.replace("银行", ""))
        event_type = parsed_fields.get("event_type_code")
        event_tag_map = {
            "points": "积分",
            "cashback": "返现",
            "spend_target": "达标",
            "travel": "外币",
        }
        if event_type in event_tag_map:
            tags.append(event_tag_map[event_type])
        if "香港" in text or parsed_fields.get("region_code") == "HK":
            tags.append("香港")
        return ",".join(dict.fromkeys(filter(None, tags))) or None

    @staticmethod
    def _build_missing_field_warnings(parsed_fields: dict[str, Any]) -> list[str]:
        warnings: list[str] = []
        for field_name, label in (
            ("issuer_bank_code", "发卡行"),
            ("event_type_code", "事件类型"),
            ("card_network_code", "卡组织"),
            ("end_at", "结束时间"),
        ):
            if not parsed_fields.get(field_name):
                warnings.append(f"{label}还没自动识别出来，建议手动确认。")
        return warnings
