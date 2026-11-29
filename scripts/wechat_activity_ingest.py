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
from app.env_loader import load_dotenv  # noqa: E402
from app.mcp_server import ingest_activity_rows  # noqa: E402
from app.mysql_repository import create_mysql_repository_from_env  # noqa: E402
from app.memory_repository import MemoryRepository  # noqa: E402
from app.service import ActivityService, CardCatalogService  # noqa: E402

DEFAULT_READER = Path.home() / ".agents/skills/wechat-summary/scripts/wechat_reader.py"
DEFAULT_SKILL_ENV = Path.home() / ".agents/skills/wechat-summary/.env"
DEFAULT_TIMEZONE = "Asia/Shanghai"
MAX_CHARS = 60_000

CONTRACT_HINT = """活动行字段（只输出有把握的字段）：
title string 必填；banks string[] 发卡行 code；product_ids string[] 卡产品 code；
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
    parser.add_argument("--output", help="把抽取结果/错误写到 JSON 文件")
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


def read_group_messages(args: argparse.Namespace, group: str) -> dict[str, Any]:
    cmd = [args.reader_python, args.reader]
    if args.account:
        cmd += ["--account", args.account]
    cmd += ["--timezone", args.timezone, "messages", group]
    if args.since:
        cmd += ["--since", args.since]
    if args.until:
        cmd += ["--until", args.until]
    if not args.since and not args.until:
        cmd += ["--latest", str(args.latest or 200)]
    completed = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    if completed.returncode != 0:
        raise RuntimeError((completed.stderr or completed.stdout or "reader failed").strip()[:500])
    return json.loads(completed.stdout)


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
        + "卡产品/发卡行只能使用下面目录里的 code；目录没有的不要编造，留空让后续人工补。\n\n"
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

    backend = (os.getenv("DATABASE_BACKEND", "mysql") or "mysql").strip().lower()
    repository = MemoryRepository() if backend == "memory" else create_mysql_repository_from_env()
    activity_service = ActivityService(repository, catalog_repository=repository)
    catalog_service = CardCatalogService(repository)
    catalog = catalog_context(catalog_service)
    known_refs = existing_source_refs(repository)

    report: dict[str, Any] = {"dry_run": not args.commit, "groups": [], "candidates": [], "duplicates": [], "errors": []}
    all_rows: list[dict[str, Any]] = []

    for group in args.group:
        group_report: dict[str, Any] = {"group": group, "messages": 0, "candidates": 0, "chunks": 0}
        try:
            payload = read_group_messages(args, group)
            messages = payload.get("messages") or []
            group_report["messages"] = len(messages)
            lines = message_lines(messages)
            group_report["chunks"] = len(chunk_lines(lines, args.max_chars)) if lines else 0
        except Exception as error:  # noqa: BLE001 - 单个群失败不阻塞其它群
            group_report["error"] = str(error)
            report["groups"].append(group_report)
            report["errors"].append({"group": group, "stage": "read", "error": str(error)})
            continue

        for chunk in chunk_lines(lines, args.max_chars):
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
        report["groups"].append(group_report)

    # 先分配 id，校验和写入才能看到同一份数据；写入时 ingest 会沿用这些 id
    existing_ids = [int(row["id"]) for row in repository.load_activity_rows()]
    next_id = max(existing_ids, default=0) + 1
    for row in all_rows:
        if not row.get("id"):
            row["id"] = next_id
            next_id += 1
        row.setdefault("group_id", str(row["id"]))

    invalid = []
    for row in all_rows:
        errors = validate_activity_row(row)
        if errors:
            invalid.append({"title": row.get("title"), "errors": errors})
    report["invalid"] = invalid

    if all_rows:
        result = ingest_activity_rows(
            activity_service,
            repository,
            all_rows,
            dry_run=not args.commit,
            strict_catalog=True,
        )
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

    if args.output:
        Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["errors"] or invalid or not report["ingest"].get("ok", False):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
