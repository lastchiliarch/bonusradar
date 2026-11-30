#!/usr/bin/env python3
"""本地微信活动抽取流水线：读多个群 → LLM 清洗 → activity 表。

微信数据库只能在本地读，所以这条链路不放进 MCP server：
* 读取复用 `wechat-summary` skill 的只读脚本（SQLCipher + Keychain）；
* LLM 只收到群昵称、时间、正文，以及卡目录/字段契约；
* 默认 dry-run，`--commit` 才写库；写入复用 `activity_ingest` 的校验逻辑。

示例：
    python scripts/wechat_activity_ingest.py \
        --group "通天马牌VIP服务群" --group "九分Club卡友4-农YYDS" \
        --since 2026-11-21 --until 2026-11-28 --commit
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.activity_row import validate_activity_row  # noqa: E402
from app.catalog_resolver import (  # noqa: E402
    auto_issuer_code,
    auto_product_code,
    level_for_weight,
    match_product,
    normalize_name,
    resolve_bank,
    single_card_type,
    single_network,
)
from app.env_loader import load_dotenv  # noqa: E402
from app.models import CardProductListQuery, Issuer  # noqa: E402
from app.mcp_server import ingest_activity_rows  # noqa: E402
from app.mysql_repository import create_mysql_repository_from_env  # noqa: E402
from app.memory_repository import MemoryRepository  # noqa: E402
from app.service import ActivityService, CardCatalogService  # noqa: E402

DEFAULT_READER = Path.home() / ".agents/skills/wechat-summary/scripts/wechat_reader.py"
DEFAULT_SKILL_ENV = Path.home() / ".agents/skills/wechat-summary/.env"
DEFAULT_TIMEZONE = "Asia/Shanghai"
MAX_CHARS = 60_000

CONTRACT_HINT = """活动行字段（只输出有把握的字段）：
title string 必填；banks string[] 发卡行 code 或中文简称（如 建行/工行）；product_ids string[] 卡产品 code 或卡名/简称；
countries string[]（CN/HK/ALL）；regions / issue_regions / merchant_regions string[]（GB/T 2260 省2位/市4位，ALL=不限）；
threshold_amount/discount_amount number；frequency daily|weekly|monthly|campaign|once；max_times int；
audience all|new|existing|invite_only；scenario repayment|fuel|grocery|dining|travel|cross_border|miles_points|welcome|shopping|other；
risk_level low|medium|high；stack_group string；need_location_change bool；
start_time/end_time ISO 8601（带时区）或 unix 秒；raw_json object（summary/description/participation_* 等）。
另外输出 source_message_ids（用输入消息的 id）和 evidence（原文句子）。没有把握的字段省略，禁止编造卡 code、地区码和日期。"""


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--group", action="append", required=True, help="群名/群 id，可重复")
    parser.add_argument("--since", help="起始时间（含），YYYY-MM-DD 或 ISO 8601")
    parser.add_argument("--until", help="结束时间（含）")
    parser.add_argument("--latest", type=int, help="不传 since/until 时每群读最近 N 条，默认 200")
    parser.add_argument("--timezone", default=DEFAULT_TIMEZONE)
    parser.add_argument("--account", help="微信账号（默认取 skill .env 的 WECHAT_ACCOUNT）")
    parser.add_argument("--reader", default=os.getenv("WECHAT_READER_SCRIPT", str(DEFAULT_READER)))
    parser.add_argument("--reader-python", default=os.getenv("WECHAT_READER_PYTHON", sys.executable))
    parser.add_argument("--skill-env", default=os.getenv("WECHAT_SKILL_ENV", str(DEFAULT_SKILL_ENV)))
    parser.add_argument("--llm-endpoint", default=os.getenv("LLM_END_POINT"))
    parser.add_argument("--llm-key", default=os.getenv("LLM_SECRET_KEY"))
    parser.add_argument("--llm-model", default=os.getenv("LLM_MODEL"))
    parser.add_argument("--llm-timeout", type=float, default=float(os.getenv("LLM_TIMEOUT", "180")))
    parser.add_argument("--max-chars", type=int, default=int(os.getenv("LLM_MAX_INPUT_CHARS", str(MAX_CHARS))))
    parser.add_argument("--commit", action="store_true", help="真正写库（默认只 dry-run）")
    parser.add_argument("--no-auto-cards", action="store_true", help="不自动创建缺失的卡目录")
    parser.add_argument("--output", help="把抽取结果/错误写到 JSON 文件")
    parser.add_argument("--ambiguous-log", default=os.getenv("WECHAT_AMBIGUOUS_LOG"))
    parser.add_argument("--state-file", default=os.getenv("WECHAT_ACTIVITY_STATE", "state/wechat_activity_watermark.json"))
    parser.add_argument("--no-watermark", action="store_true", help="不使用水位，每次按 since/latest 拉取")
    parser.add_argument("--context-messages", type=int, default=10, help="回扫多少条历史消息作为上下文")
    parser.add_argument("--remote-url", default=os.getenv("ACTIVITY_MCP_URL"))
    parser.add_argument("--remote-token", default=os.getenv("ACTIVITY_MCP_TOKEN"))
    return parser.parse_args(argv)


def read_env_file(path: str | Path) -> dict[str, str]:
    target = Path(path)
    if not target.exists():
        return {}
    values: dict[str, str] = {}
    for line in target.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def read_messages(
    args: argparse.Namespace,
    group: str,
    *,
    since: str | None = None,
    until: str | None = None,
    latest: int | None = None,
) -> dict[str, Any]:
    cmd = [args.reader_python, args.reader]
    if args.account:
        cmd += ["--account", args.account]
    cmd += ["--timezone", args.timezone, "messages", group]
    if since:
        cmd += ["--since", since]
    if until:
        cmd += ["--until", until]
    if latest is not None and not since and not until:
        cmd += ["--latest", str(latest)]
    elif latest is not None and until:
        cmd += ["--latest", str(latest)]
    completed = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    if completed.returncode != 0:
        raise RuntimeError((completed.stderr or completed.stdout or "reader failed").strip()[:500])
    return json.loads(completed.stdout)


def read_group_messages(args: argparse.Namespace, group: str) -> dict[str, Any]:
    return read_messages(
        args,
        group,
        since=args.since,
        until=args.until,
        latest=(args.latest or 200) if not args.since and not args.until else args.latest,
    )


def _identity(message: dict[str, Any]) -> tuple[int, int, str]:
    return (
        int(message.get("timestamp") or 0),
        int(message.get("sort_seq") or 0),
        str(message.get("server_id") or ""),
    )


def _watermark_identity(watermark: dict[str, Any]) -> tuple[int, int, str]:
    return (
        int(watermark.get("last_timestamp") or watermark.get("timestamp") or 0),
        int(watermark.get("last_sort_seq") or watermark.get("sort_seq") or 0),
        str(watermark.get("last_server_id") or watermark.get("server_id") or ""),
    )


def _iso_from_ts(timestamp: int, timezone_name: str) -> str:
    from zoneinfo import ZoneInfo

    return datetime.fromtimestamp(int(timestamp), ZoneInfo(timezone_name)).isoformat(timespec="seconds")


def load_watermark(path: str | None) -> dict[str, Any]:
    if not path:
        return {"groups": {}}
    target = Path(path)
    if not target.exists():
        return {"groups": {}}
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"groups": {}}
    if not isinstance(payload, dict) or not isinstance(payload.get("groups"), dict):
        return {"groups": {}}
    return payload


def save_watermark(path: str | None, state: dict[str, Any]) -> None:
    if not path:
        return
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(target)


def _dedupe_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen = set()
    result = []
    for message in messages:
        key = (str(message.get("server_id") or ""), int(message.get("sort_seq") or 0))
        if key in seen:
            continue
        seen.add(key)
        result.append(message)
    result.sort(key=_identity)
    return result


def prepare_group(
    args: argparse.Namespace,
    group: str,
    watermark: dict[str, Any] | None,
    *,
    use_watermark: bool,
) -> dict[str, Any]:
    if not use_watermark:
        payload = read_group_messages(args, group)
        messages = payload.get("messages") or []
        return {"group": group, "messages": messages, "new": messages, "last": messages[-1] if messages else None}

    if watermark:
        since = _iso_from_ts(int(watermark["last_timestamp"]), args.timezone)
        raw_new = read_messages(args, group, since=since).get("messages") or []
        new = [item for item in raw_new if _identity(item) > _watermark_identity(watermark)]
        if not new:
            return {"group": group, "messages": [], "new": [], "last": None}
        until = _iso_from_ts(int(watermark["last_timestamp"]), args.timezone)
        context = read_messages(
            args, group, until=until, latest=max(1, int(args.context_messages))
        ).get("messages") or []
        messages = _dedupe_messages([*context, *new])
        return {"group": group, "messages": messages, "new": new, "last": new[-1]}

    messages = read_messages(args, group, latest=args.latest or 200).get("messages") or []
    return {"group": group, "messages": messages, "new": messages, "last": messages[-1] if messages else None}


def message_lines(messages: list[dict[str, Any]]) -> list[tuple[int, str]]:
    lines: list[tuple[int, str]] = []
    for index, message in enumerate(messages, start=1):
        text = str(message.get("text") or message.get("content") or "").strip()
        if not text:
            continue
        sender = str(message.get("sender_name") or message.get("sender_username") or "未知")
        when = str(message.get("time") or "")
        message_id = str(message.get("server_id") or message.get("sort_seq") or index)
        lines.append((index, f"[{message_id}] {when} {sender}: {text}"))
    return lines


def chunk_lines(lines: list[tuple[int, str]], max_chars: int) -> list[list[tuple[int, str]]]:
    chunks: list[list[tuple[int, str]]] = []
    current: list[tuple[int, str]] = []
    size = 0
    for item in lines:
        length = len(item[1]) + 1
        if current and size + length > max_chars:
            chunks.append(current)
            current, size = [], 0
        current.append(item)
        size += length
    if current:
        chunks.append(current)
    return chunks


def catalog_context(service: CardCatalogService) -> str:
    metadata = service.metadata()
    issuers = ", ".join(f'{item["code"]}={item["name"]}' for item in metadata["issuers"])
    products = ", ".join(
        f'{item["code"]}={item["display_name"]}({item.get("alias") or "-"})'
        f'[{item.get("issuer_code")}/{item.get("network_code")}/{item.get("level_code")}/{item.get("type_code")}]'
        for item in metadata["card_products"]["items"]
    )
    networks = ", ".join(f'{item["code"]}={item["label"]}' for item in metadata["networks"])
    return f"发卡行：{issuers}\n卡产品：{products}\n卡组织：{networks}"


def build_prompt(group: str, lines: list[tuple[int, str]], catalog: str) -> list[dict[str, str]]:
    messages = "\n".join(line for _, line in lines)
    system = (
        "你是信用卡活动抽取器。只输出 JSON，不要解释。返回 {\"activities\": [...]}。\n"
        + CONTRACT_HINT
        + "\n活动必须来自给定聊天记录；同一活动多条消息合并为一条，source_message_ids 写全。\n"
        + "发卡行/卡产品优先用下面目录里的 code；也可以写中文全名或简称，脚本会先匹配目录，"
        + "匹配不到再自动创建（dry-run 会先预览）。不要编造 code。\n\n"
        + catalog
    )
    user = f"群：{group}\n聊天记录：\n{messages}"
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def call_llm(args: argparse.Namespace, messages: list[dict[str, str]]) -> str:
    import httpx

    endpoint = (args.llm_endpoint or "").rstrip("/")
    if not endpoint:
        raise RuntimeError("缺少 LLM_END_POINT（可用 --llm-endpoint 或 skill .env）")
    if not endpoint.endswith("/chat/completions"):
        endpoint += "/chat/completions"
    payload = {
        "model": args.llm_model,
        "messages": messages,
        "temperature": 0.1,
        "response_format": {"type": "json_object"},
    }
    response = httpx.post(
        endpoint,
        headers={"Authorization": f"Bearer {args.llm_key}", "Content-Type": "application/json"},
        json=payload,
        timeout=args.llm_timeout,
    )
    response.raise_for_status()
    body = response.json()
    return str(body["choices"][0]["message"]["content"])


def parse_llm_json(text: str) -> list[dict[str, Any]]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z]*\n?", "", cleaned)
        cleaned = re.sub(r"\n?```$", "", cleaned).strip()
    payload = json.loads(cleaned)
    if isinstance(payload, dict):
        payload = payload.get("activities", [])
    if not isinstance(payload, list):
        raise ValueError("LLM 返回不是活动数组")
    return [item for item in payload if isinstance(item, dict)]


def to_unix(value: Any, timezone_name: str) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).strip()
    if text.isdigit():
        return int(text)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        from zoneinfo import ZoneInfo

        parsed = parsed.replace(tzinfo=ZoneInfo(timezone_name))
    return int(parsed.timestamp())


def normalize_candidate(
    candidate: dict[str, Any],
    *,
    group: str,
    timezone_name: str,
    model: str,
) -> dict[str, Any]:
    # id / group_id 由脚本分配，不能信任模型（否则可能覆盖已有活动）
    row = {
        key: value
        for key, value in candidate.items()
        if key not in {"id", "group_id", "source_message_ids", "evidence"}
    }
    source_ids = candidate.get("source_message_ids") or []
    if isinstance(source_ids, str):
        source_ids = [source_ids]
    source_ids = sorted({str(item).strip() for item in source_ids if str(item).strip()})
    if not source_ids:
        digest = hashlib.sha1(
            f"{group}|{candidate.get('title')}|{candidate.get('start_time')}".encode("utf-8")
        ).hexdigest()[:16]
        source_ref = f"wechat:{group}:{digest}"
    else:
        source_ref = f"wechat:{group}:{'+'.join(source_ids)}"

    raw_json = dict(row.get("raw_json") or {}) if isinstance(row.get("raw_json"), dict) else {}
    raw_json.update(
        {
            "source_ref": source_ref,
            "source": "wechat",
            "source_group": group,
            "source_message_ids": source_ids,
            "evidence": candidate.get("evidence"),
            "extracted_by": model,
        }
    )
    row["raw_json"] = raw_json
    row["start_time"] = to_unix(candidate.get("start_time"), timezone_name)
    row["end_time"] = to_unix(candidate.get("end_time"), timezone_name)
    return row


def _dedupe(values: list[str]) -> list[str]:
    return list(dict.fromkeys(value for value in values if value))


def _looks_like_code(value: str) -> bool:
    """全大写/下划线的是 code；未知 code 不能自动当银行/卡名创建。"""

    return bool(re.fullmatch(r"[A-Z0-9_\-]+", value.strip())) and any(ch.isalpha() for ch in value)


def plan_catalog(
    rows: list[dict[str, Any]],
    repository: Any = None,
    *,
    issuers: list[Any] | None = None,
    products: list[Any] | None = None,
    auto_create: bool = True,
    require_id: bool = True,
) -> dict[str, Any]:
    """把 banks/product_ids 里的中文名对齐到目录；缺失的生成创建计划。

    本地模式传 repository；远程模式直接传 catalog_list 拿到的 issuers/products。
    返回 {plan, errors, invalid, ambiguous}；会就地改写 rows。
    """

    if issuers is None or products is None:
        if repository is None:
            raise ValueError("repository or issuers/products is required")
        issuers = list(repository.list_issuers(include_inactive=True))
        products = list(
            repository.list_card_products(CardProductListQuery(page=1, page_size=500)).items
        )
    else:
        issuers = list(issuers)
        products = list(products)
    plan: dict[str, list[dict[str, Any]]] = {"issuers": [], "products": []}
    planned_issuers: dict[str, str] = {}
    planned_products: dict[tuple[str, str], str] = {}
    errors: list[dict[str, Any]] = []
    invalid: list[dict[str, Any]] = []
    ambiguous: list[dict[str, Any]] = []

    for row in rows:
        row_errors = validate_activity_row(row, require_id=require_id)
        if row_errors:
            invalid.append({"title": row.get("title"), "errors": row_errors})
            continue

        countries = [str(item).upper() for item in row.get("countries") or []]
        resolved_banks: list[str] = []
        for token in row.get("banks") or []:
            token = str(token).strip()
            if not token or token.upper() == "ALL":
                resolved_banks.append("ALL")
                continue
            resolution = resolve_bank(token, issuers, countries=countries)
            if resolution.code:
                resolved_banks.append(resolution.code)
                continue
            if resolution.candidates:
                raw = row.get("raw_json") if isinstance(row.get("raw_json"), dict) else {}
                ambiguous.append(
                    {
                        "group": raw.get("source_group"),
                        "title": row.get("title"),
                        "field": "banks",
                        "value": token,
                        "candidates": list(resolution.candidates),
                        "source_message_ids": raw.get("source_message_ids") or [],
                        "evidence": raw.get("evidence"),
                    }
                )
                row["_blocked"] = True
                resolved_banks.append(token)
                continue
            if not auto_create or _looks_like_code(token):
                resolved_banks.append(token)
                if _looks_like_code(token):
                    errors.append({"title": row.get("title"), "bank": token, "error": "未知银行 code，不会自动创建"})
                continue
            key = normalize_name(token)
            code = planned_issuers.get(key)
            if code is None:
                code = auto_issuer_code(token)
                planned_issuers[key] = code
                country = next((item for item in countries if item != "ALL"), "CN")
                plan["issuers"].append({"code": code, "name": token, "country_code": country})
                issuers.append(Issuer(code=code, name=token, country_code=country, is_active=1, created_at=None, updated_at=None))
            resolved_banks.append(code)

        if row.get("_blocked"):
            continue
        row["banks"] = _dedupe(resolved_banks) or ["ALL"]
        bank_codes = [code for code in row["banks"] if code.upper() != "ALL"]

        resolved_products: list[str] = []
        for token in row.get("product_ids") or []:
            token = str(token).strip()
            if not token or token.upper() == "ALL":
                resolved_products.append("ALL")
                continue
            matched = match_product(token, products, issuer_codes=bank_codes)
            if matched is not None:
                resolved_products.append(matched.code)
                continue
            key = normalize_name(token)
            code = next(
                (planned_products[(issuer, key)] for issuer in bank_codes if (issuer, key) in planned_products),
                None,
            )
            if code is not None:
                resolved_products.append(code)
                continue
            if not auto_create or _looks_like_code(token):
                resolved_products.append(token)
                if _looks_like_code(token):
                    errors.append({"title": row.get("title"), "card": token, "error": "未知卡产品 code，不会自动创建"})
                continue
            if not bank_codes:
                errors.append(
                    {
                        "title": row.get("title"),
                        "card": token,
                        "error": "缺少发卡行，无法自动创建卡产品",
                    }
                )
                resolved_products.append(token)
                continue
            issuer_code = bank_codes[0]
            code = auto_product_code(issuer_code, token)
            network = single_network(row.get("networks") or [])
            card_type = single_card_type(row.get("card_types") or [])
            level = level_for_weight(row.get("min_level_weight"), network)
            product = {
                "code": code,
                "display_name": token,
                "alias": token,
                "issuer_code": issuer_code,
                "country_code": next((item for item in countries if item != "ALL"), "CN"),
                "network_code": network,
                "level_code": level,
                "type_code": card_type,
            }
            planned_products[(issuer_code, key)] = code
            plan["products"].append(product)
            resolved_products.append(code)

        row["product_ids"] = _dedupe(resolved_products) or ["ALL"]

    return {"plan": plan, "errors": errors, "invalid": invalid, "ambiguous": ambiguous}


def existing_source_refs(repository: Any) -> set[str]:
    refs: set[str] = set()
    for row in repository.load_activity_rows():
        raw = row.get("raw_json")
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except json.JSONDecodeError:
                raw = {}
        if isinstance(raw, dict) and raw.get("source_ref"):
            refs.add(str(raw["source_ref"]))
    return refs


def _remote_objects(catalog: dict[str, Any]) -> tuple[list[Any], list[Any]]:
    from app.models import CardProduct, Issuer

    now = None
    issuers = [
        Issuer(
            code=item["code"],
            name=item["name"],
            country_code=item.get("country_code"),
            is_active=1,
            created_at=now,
            updated_at=now,
        )
        for item in catalog.get("issuers", [])
    ]
    products = [
        CardProduct(
            code=item["code"],
            display_name=item["display_name"],
            issuer_code=item["issuer_code"],
            country_code=item.get("country_code") or "CN",
            network_code=item.get("network_code"),
            level_code=item.get("level_code"),
            type_code=item.get("type_code"),
            is_active=1,
            created_at=now,
            updated_at=now,
            alias=item.get("alias"),
            issuer_name=item.get("issuer_name"),
        )
        for item in catalog.get("products", [])
    ]
    return issuers, products


async def _remote_session(args: argparse.Namespace, rows: list[dict[str, Any]]) -> dict[str, Any]:
    import httpx2
    from mcp import Client
    from mcp.client.streamable_http import streamable_http_client

    headers = {}
    if args.remote_token:
        headers["Authorization"] = f"Bearer {args.remote_token}"
    timeout = httpx2.Timeout(30.0, read=300.0)
    async with httpx2.AsyncClient(headers=headers, timeout=timeout) as http_client:
        async with Client(streamable_http_client(args.remote_url, http_client=http_client)) as client:
            async def call(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
                result = await client.call_tool(name, arguments)
                if result.content and result.content[0].type == "text":
                    return json.loads(result.content[0].text)
                return {}

            catalog = await call("catalog_list", {})
            issuers, products = _remote_objects(catalog)
            planned = plan_catalog(
                rows,
                issuers=issuers,
                products=products,
                auto_create=not args.no_auto_cards,
                require_id=False,
            )
            rows = [row for row in rows if not row.pop("_blocked", False)]

            created: dict[str, Any] = {"issuers": [], "products": [], "errors": []}
            if args.commit:
                for issuer in planned["plan"]["issuers"]:
                    result = await call("catalog_create", {"issuer": issuer, "dry_run": False})
                    if result.get("ok"):
                        created["issuers"].append(result.get("issuer"))
                    else:
                        created["errors"].append({"issuer": issuer, "error": result.get("error")})
                for product in planned["plan"]["products"]:
                    result = await call(
                        "catalog_create", {"product": product, "dry_run": False}
                    )
                    if result.get("ok"):
                        created["products"].append(result.get("product"))
                    else:
                        created["errors"].append({"product": product, "error": result.get("error")})

            ingest = await call(
                "activity_ingest",
                {
                    "rows": rows,
                    "dry_run": not args.commit,
                    "strict_catalog": bool(args.commit),
                },
            )
            return {"planned": planned, "created": created, "ingest": ingest}


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    args = parse_args(argv)
    skill_env = read_env_file(args.skill_env)
    for key, attr in (("WECHAT_ACCOUNT", "account"), ("LLM_END_POINT", "llm_endpoint"), ("LLM_SECRET_KEY", "llm_key"), ("LLM_MODEL", "llm_model")):
        if getattr(args, attr, None) in (None, "") and skill_env.get(key):
            setattr(args, attr, skill_env[key])

    if not args.reader or not Path(args.reader).exists():
        print(f"找不到微信读取脚本：{args.reader}", file=sys.stderr)
        return 2
    missing = [
        name
        for name, value in (
            ("LLM_END_POINT", args.llm_endpoint),
            ("LLM_SECRET_KEY", args.llm_key),
            ("LLM_MODEL", args.llm_model),
        )
        if not value
    ]
    if missing:
        print(f"缺少模型配置：{', '.join(missing)}（可用 skill .env 或参数）", file=sys.stderr)
        return 2

    remote = bool(args.remote_url)
    if remote:
        if not args.remote_token:
            print("远程模式需要 ACTIVITY_MCP_TOKEN / --remote-token", file=sys.stderr)
            return 2
        repository = None
        activity_service = None
        catalog_service = None
        catalog = "（目录由远端 catalog_list 匹配；可写中文全名/简称）"
        known_refs = set()
    else:
        backend = (os.getenv("DATABASE_BACKEND", "mysql") or "mysql").strip().lower()
        repository = MemoryRepository() if backend == "memory" else create_mysql_repository_from_env()
        activity_service = ActivityService(repository, catalog_repository=repository)
        catalog_service = CardCatalogService(repository)
        catalog = catalog_context(catalog_service)
        known_refs = existing_source_refs(repository)

    report: dict[str, Any] = {"dry_run": not args.commit, "groups": [], "candidates": [], "duplicates": [], "errors": []}
    all_rows: list[dict[str, Any]] = []
    use_watermark = not args.no_watermark and not args.since and not args.until
    state = load_watermark(args.state_file) if use_watermark else {"groups": {}}
    group_reports: list[dict[str, Any]] = []
    group_work: list[dict[str, Any]] = []

    for group in args.group:
        group_report: dict[str, Any] = {"group": group, "messages": 0, "new_messages": 0, "candidates": 0, "chunks": 0}
        try:
            work = prepare_group(
                args,
                group,
                state["groups"].get(group) if use_watermark else None,
                use_watermark=use_watermark,
            )
            work["report"] = group_report
            group_report["messages"] = len(work["messages"])
            group_report["new_messages"] = len(work["new"])
            if use_watermark and not work["new"]:
                group_reports.append(group_report)
                continue
            if not work["messages"]:
                group_reports.append(group_report)
                continue
            lines = message_lines(work["messages"])
            group_report["chunks"] = len(chunk_lines(lines, args.max_chars))
        except Exception as error:  # noqa: BLE001 - 单个群失败不阻塞其它群
            group_report["error"] = str(error)
            group_reports.append(group_report)
            report["errors"].append({"group": group, "stage": "read", "error": str(error)})
            continue
        group_work.append(work)
        group_reports.append(group_report)

    report["groups"] = group_reports
    if not group_work:
        report["skipped"] = "no_new_messages"
        print(json.dumps(report, ensure_ascii=False, indent=2))
        if args.output:
            Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return 0

    for work in group_work:
        group = work["group"]
        group_report = work["report"]
        for chunk in chunk_lines(message_lines(work["messages"]), args.max_chars):
            if not chunk:
                continue
            try:
                raw = call_llm(args, build_prompt(group, chunk, catalog))
                candidates = parse_llm_json(raw)
            except Exception as error:  # noqa: BLE001
                report["errors"].append({"group": group, "stage": "llm", "error": str(error)})
                continue
            group_report["candidates"] += len(candidates)
            for candidate in candidates:
                row = normalize_candidate(
                    candidate,
                    group=group,
                    timezone_name=args.timezone,
                    model=args.llm_model or "unknown",
                )
                source_ref = row["raw_json"]["source_ref"]
                if source_ref in known_refs:
                    report["duplicates"].append({"source_ref": source_ref, "title": row.get("title")})
                    continue
                known_refs.add(source_ref)
                all_rows.append(row)
                report["candidates"].append({"group": group, "source_ref": source_ref, "title": row.get("title")})

    if remote:
        import anyio

        try:
            remote_result = anyio.run(_remote_session, args, all_rows)
        except Exception as error:  # noqa: BLE001
            report["errors"].append({"stage": "remote", "error": str(error)})
            report["catalog_plan"] = {"issuers": [], "products": []}
            report["invalid"] = []
            report["ambiguous"] = []
            report["catalog_created"] = {"issuers": [], "products": [], "errors": []}
            report["ingest"] = {"ok": False, "imported": 0, "rejected": [], "duplicates": []}
        else:
            planned = remote_result["planned"]
            report["catalog_plan"] = planned["plan"]
            report["invalid"] = planned["invalid"]
            report["ambiguous"] = planned["ambiguous"]
            report["errors"].extend(planned["errors"])
            report["catalog_created"] = remote_result["created"]
            report["ingest"] = remote_result["ingest"]
            if planned["ambiguous"]:
                log_path = Path(args.ambiguous_log) if args.ambiguous_log else ROOT / "log/ambiguous-catalog.jsonl"
                log_path.parent.mkdir(parents=True, exist_ok=True)
                with log_path.open("a", encoding="utf-8") as handle:
                    for item in planned["ambiguous"]:
                        handle.write(json.dumps(item, ensure_ascii=False) + "\n")
                report["ambiguous_log"] = str(log_path)

    else:
        # 先分配 id，校验和写入才能看到同一份数据；写入时 ingest 会沿用这些 id
        existing_ids = [int(row["id"]) for row in repository.load_activity_rows()]
        next_id = max(existing_ids, default=0) + 1
        for row in all_rows:
            if not row.get("id"):
                row["id"] = next_id
                next_id += 1
            row.setdefault("group_id", str(row["id"]))

        # 银行/卡名对齐；缺的生成创建计划（默认 dry-run 只预览）
        planned = plan_catalog(all_rows, repository, auto_create=not args.no_auto_cards)
        report["catalog_plan"] = planned["plan"]
        report["invalid"] = planned["invalid"]
        report["ambiguous"] = planned["ambiguous"]
        report["errors"].extend(planned["errors"])
        if planned["ambiguous"]:
            log_path = Path(args.ambiguous_log) if args.ambiguous_log else ROOT / "log/ambiguous-catalog.jsonl"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with log_path.open("a", encoding="utf-8") as handle:
                for item in planned["ambiguous"]:
                    handle.write(json.dumps(item, ensure_ascii=False) + "\n")
            report["ambiguous_log"] = str(log_path)
        all_rows = [row for row in all_rows if not row.pop("_blocked", False)]

        catalog_created: dict[str, list[dict[str, Any]]] = {"issuers": [], "products": [], "errors": []}
        if args.commit and (planned["plan"]["issuers"] or planned["plan"]["products"]):
            for issuer in planned["plan"]["issuers"]:
                try:
                    saved = catalog_service.upsert_issuer(issuer)
                    catalog_created["issuers"].append({"code": saved.code, "name": saved.name})
                except Exception as error:  # noqa: BLE001
                    catalog_created["errors"].append({"issuer": issuer, "error": str(error)})
            for product in planned["plan"]["products"]:
                try:
                    saved = catalog_service.upsert_card_product(product)
                    catalog_created["products"].append({"code": saved.code, "display_name": saved.display_name})
                except Exception as error:  # noqa: BLE001
                    catalog_created["errors"].append({"product": product, "error": str(error)})
        report["catalog_created"] = catalog_created
        if catalog_created["errors"]:
            report["errors"].extend(
                {"stage": "catalog", **item} for item in catalog_created["errors"]
            )

        if all_rows:
            result = ingest_activity_rows(
                activity_service,
                repository,
                all_rows,
                dry_run=not args.commit,
                strict_catalog=bool(args.commit),
            )
            if not args.commit:
                planned_codes = {
                    str(item["code"]).upper()
                    for item in planned["plan"]["products"]
                }
                planned_banks = {
                    str(item["code"]).upper()
                    for item in planned["plan"]["issuers"]
                }
                result["unknown_product_ids"] = [
                    code for code in result.get("unknown_product_ids", []) if code not in planned_codes
                ]
                result["unknown_issuers"] = [
                    code for code in result.get("unknown_issuers", []) if code not in planned_banks
                ]
            report["ingest"] = result
        else:
            report["ingest"] = {
                "ok": True,
                "dry_run": not args.commit,
                "imported": 0,
                "rejected": [],
                "assigned_ids": [],
                "unknown_issuers": [],
                "unknown_product_ids": [],
            }

    if (
        use_watermark
        and args.commit
        and not report["errors"]
        and not report["invalid"]
        and not report["ambiguous"]
        and report["ingest"].get("ok")
    ):
        for work in group_work:
            last = work.get("last")
            if last:
                state["groups"][work["group"]] = {
                    "last_timestamp": int(last.get("timestamp") or 0),
                    "last_sort_seq": int(last.get("sort_seq") or 0),
                    "last_server_id": str(last.get("server_id") or ""),
                }
        save_watermark(args.state_file, state)

    if args.output:
        Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["errors"] or report["invalid"] or not report["ingest"].get("ok", False):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
