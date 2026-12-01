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
import calendar
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.activity_dedupe import (  # noqa: E402
    ActivityDedupeIndex,
    day_window,
    window_inferred,
)
from app.activity_row import validate_activity_row  # noqa: E402
from app.catalog_resolver import (  # noqa: E402
    auto_issuer_code,
    auto_product_code,
    LEVEL_WEIGHTS,
    is_generic_product,
    level_for_weight,
    level_from_token,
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
from app.regions import RegionCodeError, is_region_code, normalize_region  # noqa: E402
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
    parser.add_argument(
        "--reader-app",
        default=os.getenv("WECHAT_READER_APP", ""),
        help="改用签名 app 读微信（推荐：TCC 只授权一次，且 app 只能读白名单群）",
    )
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
    parser.add_argument(
        "--bootstrap-days",
        type=int,
        default=int(os.getenv("WECHAT_ACTIVITY_BOOTSTRAP_DAYS", "2")),
        help="首次接入某群（没有水位）时只看最近 N 天，避免把历史过期活动灌进池子",
    )
    parser.add_argument(
        "--dump-rows",
        action="store_true",
        help="把对齐后的活动行（判重用的字段）写进报告，排查误合并/漏合并时用",
    )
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


def _app_executable(app_path: str) -> Path:
    """从 .app 里取可执行文件（读 Info.plist，不猜名字）。"""

    app = Path(app_path).expanduser()
    if app.suffix != ".app":
        raise RuntimeError(f"--reader-app 必须指向 .app：{app}")
    info = app / "Contents/Info.plist"
    executable = app / "Contents/MacOS"
    if not info.is_file():
        raise RuntimeError(f"app 结构不完整：{app}")
    import plistlib

    name = plistlib.loads(info.read_bytes()).get("CFBundleExecutable")
    if not isinstance(name, str) or not name:
        raise RuntimeError(f"app 缺少 CFBundleExecutable：{app}")
    target = executable / name
    if not os.access(target, os.X_OK):
        raise RuntimeError(f"app 可执行文件不可用：{target}")
    return target


def _iso_bound(value: str, timezone_name: str, *, end: bool = False) -> str:
    """把 ``2026-11-30`` / ``2026-11-30T00:00:00`` 补成 app 要求的 +08 ISO。"""

    from zoneinfo import ZoneInfo

    text = str(value).strip()
    if len(text) == 10:
        text = f"{text}T{'23:59:59' if end else '00:00:00'}"
    parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ZoneInfo(timezone_name))
    return parsed.isoformat(timespec="seconds")


#: app 侧单次窗口上限（26 小时），这里留一小时余量切段
APP_MAX_WINDOW_SECONDS = 25 * 3600
#: 单次读库超时。卡在 TCC 授权弹窗上时 app 会一直不返回，别让 3 个群各耗 3 分钟
APP_READ_TIMEOUT_SECONDS = 60
#: 开跑前的探活：连着读完 N 条就说明授权没问题
APP_PROBE_TIMEOUT_SECONDS = 20


def _call_reader_app(executable: Path, request: dict[str, Any]) -> dict[str, Any]:
    completed = subprocess.run(
        [str(executable)],
        input=json.dumps(request, ensure_ascii=False),
        capture_output=True,
        text=True,
        timeout=APP_READ_TIMEOUT_SECONDS,
    )
    try:
        payload = json.loads(completed.stdout or "{}")
    except json.JSONDecodeError:
        payload = {}
    if not payload.get("ok"):
        detail = payload.get("error") or (completed.stderr or "").strip() or "reader app failed"
        raise RuntimeError(str(detail)[:300])
    return payload.get("data") or {}


def read_messages_via_app(
    args: argparse.Namespace,
    group: str,
    *,
    since: str | None = None,
    until: str | None = None,
    latest: int | None = None,
) -> dict[str, Any]:
    """走签名 app：请求只有一个 group + 时间范围/条数，app 侧再做白名单校验。

    app 只接受「条数」或「时间窗（≤26h）」，而增量拉取常常只给 ``since``，
    所以这里补 ``until=now``，并按 ≤25h 切段多次取，避免水位隔了好几天时被拒。
    """

    from zoneinfo import ZoneInfo

    executable = _app_executable(args.reader_app)
    zone = ZoneInfo(args.timezone)

    # 只给条数：单次调用
    if latest is not None and not since and not until:
        data = _call_reader_app(executable, {"group": group, "latest": int(latest)})
        messages = data.get("messages") or []
        return {"group": data.get("group") or {"display_name": group}, "messages": messages, "count": len(messages)}

    # 截至某刻往前 N 条：单次调用
    if latest is not None and until and not since:
        data = _call_reader_app(
            executable, {"group": group, "until": _iso_bound(until, args.timezone, end=True), "latest": int(latest)}
        )
        messages = data.get("messages") or []
        return {"group": data.get("group") or {"display_name": group}, "messages": messages, "count": len(messages)}

    # 时间窗：app 单次上限 26h，这里按 ≤25h 切段再合并（回补 30 天也不会被拒）
    start = datetime.fromisoformat(_iso_bound(since, args.timezone))
    end = datetime.fromisoformat(_iso_bound(until, args.timezone, end=True)) if until else datetime.now(zone)
    chunks: list[dict[str, Any]] = []
    cursor = start
    while cursor < end:
        chunk_end = min(cursor + timedelta(seconds=APP_MAX_WINDOW_SECONDS), end)
        chunks.append(
            _call_reader_app(
                executable,
                {
                    "group": group,
                    "since": cursor.isoformat(timespec="seconds"),
                    "until": chunk_end.isoformat(timespec="seconds"),
                },
            )
        )
        cursor = chunk_end + timedelta(seconds=1)
    seen: dict[tuple[int, int], dict[str, Any]] = {}
    for chunk in chunks:
        for message in chunk.get("messages") or []:
            key = (int(message.get("timestamp") or 0), int(message.get("sort_seq") or 0))
            seen.setdefault(key, message)
    messages = [seen[key] for key in sorted(seen)]
    return {
        "group": (chunks[0].get("group") if chunks else {"display_name": group}) or {},
        "messages": messages,
        "count": len(messages),
    }


def probe_reader_app(app_path: str, group: str) -> None:
    """开跑前先读一条：TCC 没授权时 app 会卡在弹窗上，这里 20s 就暴露出来。"""

    executable = _app_executable(app_path)
    try:
        completed = subprocess.run(
            [str(executable)],
            input=json.dumps({"group": group, "latest": 1}, ensure_ascii=False),
            capture_output=True,
            text=True,
            timeout=APP_PROBE_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(
            f"读微信 app 超过 {APP_PROBE_TIMEOUT_SECONDS}s 无响应，通常是等待「访问其他 App 的数据」授权。\n"
            f"TCC 把这个权限算在**上级进程**头上，从 launchd 跑时主体是 python 自己，需要授权这两项"
            f"（系统设置 → 隐私与安全性 → 完全磁盘访问权限）：\n"
            f"  1) {sys.executable}（真实路径见 .venv/bin/python 的符号链接）\n"
            f"  2) {app_path}\n"
            f"临时验证也可以直接手动跑一次 app 批准授权。"
        ) from None
    try:
        payload = json.loads(completed.stdout or "{}")
    except json.JSONDecodeError:
        payload = {}
    if not payload.get("ok"):
        raise RuntimeError(f"读微信 app 预检失败：{payload.get('error') or completed.stderr.strip()[:200]}")


def read_messages(
    args: argparse.Namespace,
    group: str,
    *,
    since: str | None = None,
    until: str | None = None,
    latest: int | None = None,
) -> dict[str, Any]:
    if getattr(args, "reader_app", ""):
        return read_messages_via_app(args, group, since=since, until=until, latest=latest)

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

    # 首次接入（没有水位）：不只按条数取，还要按天卡住。
    # 线报群 300 条可能横跨两个月，全抽出来会把一堆过期活动灌进池子。
    messages = read_messages(args, group, latest=args.latest or 200).get("messages") or []
    cutoff = int(datetime.now(timezone.utc).timestamp()) - int(args.bootstrap_days) * 86400
    recent = [item for item in messages if int(item.get("timestamp") or 0) >= cutoff]
    dropped = len(messages) - len(recent)
    if dropped:
        print(
            f"[{group}] 首次接入只取最近 {args.bootstrap_days} 天：丢弃 {dropped} 条更早的历史消息",
            file=sys.stderr,
        )
    return {
        "group": group,
        "messages": recent,
        "new": recent,
        "last": recent[-1] if recent else None,
        "history_dropped": dropped,
    }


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
        + "只输出「说得清是谁家的、怎么参与」的活动：标题或 raw_json.description 里必须交代"
        + "是哪个银行/卡组织/平台/商户，以及入口或条件（APP/小程序/公众号/链接/报名/满减/邀约等）。"
        + "只有一句战报、说不清主体或参与方式（例如「1万微信给30」）的，直接不要输出。\n"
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


def message_time_index(messages: list[dict[str, Any]]) -> dict[str, int]:
    """消息 id -> 时间戳，供活动时间兜底用。

    模型回传的 ``source_message_ids`` 可能是 ``server_id``、``sort_seq`` 或行号，
    三种都登记一份，兜底时命中哪个用哪个。
    """

    index: dict[str, int] = {}
    for position, message in enumerate(messages, start=1):
        try:
            timestamp = int(message.get("timestamp") or 0)
        except (TypeError, ValueError):
            continue
        if timestamp <= 0:
            continue
        for key in (message.get("server_id"), message.get("sort_seq"), position):
            if key in (None, ""):
                continue
            index.setdefault(str(key), timestamp)
    return index


def _day_start(timestamp: int, timezone_name: str) -> int:
    from zoneinfo import ZoneInfo

    when = datetime.fromtimestamp(int(timestamp), ZoneInfo(timezone_name))
    return int(when.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())


def _month_end(timestamp: int, timezone_name: str) -> int:
    from zoneinfo import ZoneInfo

    when = datetime.fromtimestamp(int(timestamp), ZoneInfo(timezone_name))
    last_day = calendar.monthrange(when.year, when.month)[1]
    end = when.replace(day=last_day, hour=23, minute=59, second=59, microsecond=0)
    return int(end.timestamp())


def fill_time_window(
    row: dict[str, Any],
    source_ids: list[str],
    message_times: dict[str, int] | None,
    timezone_name: str,
) -> dict[str, str]:
    """补全缺失的起止时间：采集当天 00:00:00 → 当月底 23:59:59。

    群里的线报大多是「满30减10」这种没写周期的长期活动，模型不会编日期，
    而 ``activity_row`` 契约要求起止必填。兜底口径：

    * 缺 ``start_time``：取该活动来源消息里最早那天（没有来源就取采集当天）；
    * 缺 ``end_time``：取 ``start_time`` 所在月的最后一天 23:59:59；
    * 模型给了时间就不动，只在 ``raw_json.time_inferred`` 里记一笔来源。
    """

    inferred: dict[str, str] = {}
    start = row.get("start_time")
    end = row.get("end_time")
    if start is None:
        stamps = [message_times[item] for item in source_ids if message_times and item in message_times]
        if stamps:
            start = _day_start(min(stamps), timezone_name)
            inferred["start_time"] = "message_day"
        else:
            start = _day_start(int(datetime.now(timezone.utc).timestamp()), timezone_name)
            inferred["start_time"] = "collect_day"
    if end is None:
        end = _month_end(int(start), timezone_name)
        inferred["end_time"] = "month_end"
    if int(end) <= int(start):
        end = _month_end(int(start), timezone_name)
        inferred["end_time"] = "month_end"
    row["start_time"] = int(start)
    row["end_time"] = int(end)
    return inferred


def normalize_candidate(
    candidate: dict[str, Any],
    *,
    group: str,
    timezone_name: str,
    model: str,
    message_times: dict[str, int] | None = None,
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
    # 一条群消息里经常一次列出好几个活动（「今日线报」那种），只用「群 + 消息 id」当
    # source_ref 会把它们当成同一条的重复。所以后面统一再拼一个「活动自身」的指纹。
    activity_tag = hashlib.sha1(
        "|".join(
            str(candidate.get(key) or "")
            for key in ("title", "threshold_amount", "discount_amount", "start_time", "end_time")
        ).encode("utf-8")
    ).hexdigest()[:10]
    if not source_ids:
        digest = hashlib.sha1(
            f"{group}|{candidate.get('title')}|{candidate.get('start_time')}".encode("utf-8")
        ).hexdigest()[:16]
        source_ref = f"wechat:{group}:{digest}:{activity_tag}"
    else:
        source_ref = f"wechat:{group}:{'+'.join(source_ids)}:{activity_tag}"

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
    row["start_time"] = to_unix(candidate.get("start_time"), timezone_name)
    row["end_time"] = to_unix(candidate.get("end_time"), timezone_name)
    inferred = fill_time_window(row, source_ids, message_times, timezone_name)
    if inferred:
        raw_json["time_inferred"] = inferred
    row["raw_json"] = raw_json
    return row


def _as_token_list(value: Any) -> list[str]:
    """JSON 列可能是 str/list，统一成字符串列表。"""

    if value is None:
        return []
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        if text.startswith("["):
            try:
                return [str(item) for item in json.loads(text)]
            except json.JSONDecodeError:
                return [text]
        return [text]
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value]
    return [str(value)]


def _dedupe(values: list[str]) -> list[str]:
    return list(dict.fromkeys(value for value in values if value))


REGION_FIELDS = ("regions", "issue_regions", "merchant_regions")


def _normalize_region_token(token: str) -> tuple[str | None, str]:
    """把地区码/中文名归一成 GB/T 2260 码。返回 ``(code, how)``，未知码为 ``None``。

    模型常见的三种写法：
    * 合法码／中文名（``31`` / ``3101`` / ``上海``）——直接归一；
    * 6 位国标码（``310000`` / ``310100``）——取前 4 位市或前 2 位省；
    * 4 位但市级不合法（``3100`` 这种拍脑袋码）——降级到省，不让整行作废。
    """

    text = str(token).strip()
    if not text:
        return None, ""
    if text.upper() == "ALL":
        return "ALL", ""
    if is_region_code(text):
        return text, ""
    try:
        resolved = normalize_region(text)
    except RegionCodeError:
        resolved = None
    if resolved:
        return resolved, "name"
    if text.isdigit():
        if len(text) == 6:
            if is_region_code(text[:4]):
                return text[:4], "gb6_city"
            if is_region_code(text[:2]):
                return text[:2], "gb6_province"
        if len(text) == 4 and is_region_code(text[:2]):
            return text[:2], "prefix_province"
        if len(text) == 1:
            padded = text.zfill(2)
            if is_region_code(padded):
                return padded, "pad_province"
    return None, ""


def normalize_regions(row: dict[str, Any]) -> list[dict[str, Any]]:
    """就地归一地区字段，返回被改写的记录（写进报告，回查用）。"""

    notes: list[dict[str, Any]] = []
    skipped_vague: list[dict[str, Any]] = []
    skipped_expired: list[dict[str, Any]] = []
    for field in REGION_FIELDS:
        raw = row.get(field)
        if not isinstance(raw, (list, tuple)) or not raw:
            continue
        cleaned: list[str] = []
        for token in raw:
            code, how = _normalize_region_token(str(token))
            if code is None:
                raw_json = row.get("raw_json") if isinstance(row.get("raw_json"), dict) else {}
                notes.append(
                    {
                        "title": row.get("title"),
                        "field": field,
                        "value": str(token),
                        "action": "dropped",
                        "source_message_ids": (raw_json or {}).get("source_message_ids") or [],
                    }
                )
                continue
            if code != str(token).strip():
                notes.append(
                    {
                        "title": row.get("title"),
                        "field": field,
                        "value": str(token),
                        "normalized": code,
                        "how": how,
                    }
                )
            cleaned.append(code)
        cleaned = _dedupe(cleaned)
        row[field] = cleaned or ["ALL"]
    return notes


#: 标题/证据里能认出来的「平台或商户」。活动至少要说得清是谁家的。
PLATFORM_TOKENS: tuple[str, ...] = (
    "支付宝", "微信", "云闪付", "银联", "京东", "淘宝", "天猫", "美团", "饿了么", "拼多多",
    "抖音", "快手", "携程", "去哪儿", "飞猪", "星巴克", "瑞幸", "肯德基", "麦当劳", "必胜客",
    "山姆", "中石化", "中石油", "加油", "充电", "话费", "盒马", "永辉", "沃尔玛", "便利蜂",
    "铁路", "12306", "航空", "东航", "国航", "南航", "猫眼", "淘票票", "网易", "腾讯视频",
)

#: 能说明「怎么参与」的入口线索（小程序/APP/链接/报名/银行自己的 App 名…）。
#: 注意「满/减/返/折」只是优惠语义，单独出现不算交代了参与方式。
HOW_TOKENS: tuple[str, ...] = (
    "小程序", "公众号", "服务号", "app", "链接", "扫码", "报名", "入口", "搜索", "搜",
    "活动页", "http", "邀约", "折",
    # 银行/支付 App 名，用户照着就能找到入口
    "掌上生活", "建行生活", "买单吧", "发现精彩", "工银e生活", "e生活", "掌银",
    "手机银行", "动卡空间", "阳光惠生活", "云闪付",
)

#: raw_json 里能说明参与方式的字段。**不能把 description 算进来**：它是模型照着
#: 群聊随口一句生成的，会让「卧槽上个月汇丰餐饮忘刷了」这种也判成「说清了怎么参与」。
HOW_FIELDS: tuple[str, ...] = (
    "source_url", "deep_link", "landing_page_url",
    "participation_condition", "participation_steps",
)


def activity_is_vague(row: dict[str, Any]) -> str | None:
    """判断这条活动是不是「不值得进活动池」。返回原因，None 表示合格。

    两条硬规则（来自运营口径）：

    1. **主体**：得说清是哪家银行 / 卡组织 / 平台（banks、networks、product_ids、
       merchants 里有具体值，或标题与证据里出现已知平台名）；
    2. **参与方式**：得说清怎么参加——raw_json 里有描述/参与条件/链接，或正文里出现
       入口词（小程序/公众号/APP/链接/报名/邀约…），或「具体发卡行 + 有金额门槛/优惠」
       （银行短信通常没有链接，但「农行满 2 万返 30」本身就是可执行的）。

    这样两类会被挡在池子外面：只有一句口播的（「1万微信给30还没舍得刷」）、以及
    群友随口聊的（「上个月汇丰餐饮活动忘记刷卡」——没金额、没入口、没周期）。
    """

    raw_value = row.get("raw_json")
    if isinstance(raw_value, str):
        try:
            raw_value = json.loads(raw_value)
        except json.JSONDecodeError:
            raw_value = {}
    raw = raw_value if isinstance(raw_value, dict) else {}
    text = " ".join(
        [
            str(row.get("title") or ""),
            " ".join(str(item) for item in raw.get("evidence")) if isinstance(raw.get("evidence"), list) else str(raw.get("evidence") or ""),
            str(raw.get("summary") or ""),
            str(raw.get("description") or ""),
        ]
    ).lower()

    banks = [str(item).strip().upper() for item in _as_token_list(row.get("banks"))]
    specific_bank = any(token and token != "ALL" for token in banks)

    specific_card_brand = False
    has_subject = specific_bank
    if not has_subject:
        for name in ("networks", "product_ids", "merchants", "card_types"):
            tokens = [str(item).strip().upper() for item in _as_token_list(row.get(name))]
            if any(token and token != "ALL" for token in tokens):
                has_subject = True
                specific_card_brand = True
                break
    if not has_subject:
        has_subject = any(token.lower() in text for token in PLATFORM_TOKENS)

    try:
        amounts = float(row.get("threshold_amount") or 0) or float(row.get("discount_amount") or 0)
    except (TypeError, ValueError):
        amounts = 0

    has_how = any(str(raw.get(field) or "").strip() for field in HOW_FIELDS)
    if not has_how:
        has_how = any(token in text for token in HOW_TOKENS)
    if not has_how and (specific_bank or specific_card_brand):
        # 银行短信常见形态：没有链接，但「XX银行 满2万返30」「Visa 满3万送好礼」已经说清了
        if amounts > 0 or any(
            token in text
            for token in ("满", "减", "返", "折", "立减", "刷卡金", "倍积分", "抽奖", "转盘", "礼金", "好礼", "达标", "领取")
        ):
            has_how = True

    if not has_subject:
        return "vague:no_subject"
    if not has_how:
        return "vague:no_how"
    return None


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
    返回 {plan, errors, invalid, ambiguous, notes}；会就地改写 rows。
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
    notes: list[dict[str, Any]] = []
    skipped_vague: list[dict[str, Any]] = []
    skipped_expired: list[dict[str, Any]] = []

    for row in rows:
        notes.extend(normalize_regions(row))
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
                    # 未知 code 无法建目录：这一行整条跳过（不是整批报错）
                    row.setdefault("_unresolved", []).append(f"banks:{token}")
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
            if not token or token.upper() == "ALL" or is_generic_product(token):
                # 「信用卡/借记卡」这类不是具体卡，按不限卡处理，别自动建幽灵卡
                resolved_products.append("ALL")
                continue
            level_match = level_from_token(token)
            if level_match is not None:
                # 「Visa Infinite / 万事达世界之极」是卡等级，不是卡产品：转成
                # networks + min_level_weight，卡片条件退化成 ALL，否则整行会被跳过
                network, level_code = level_match
                networks = [str(item).upper() for item in _as_token_list(row.get("networks"))]
                if not networks or networks == ["ALL"]:
                    row["networks"] = [network.upper()]
                current_level = int(row.get("min_level_weight") or 0)
                row["min_level_weight"] = max(current_level, LEVEL_WEIGHTS.get(level_code, 0))
                notes.append(
                    {
                        "title": row.get("title"),
                        "field": "product_ids",
                        "value": token,
                        "normalized": "ALL",
                        "how": f"card_level:{network}:{level_code}",
                    }
                )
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
                    row.setdefault("_unresolved", []).append(f"product_ids:{token}")
                continue
            if not bank_codes:
                # 卡名认不出、又没有发卡行可以挂：这行跳过，别让整批被 strict_catalog 拒
                row.setdefault("_unresolved", []).append(f"product_ids:{token}")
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

    # 逐行标出「有 token 无论如何都进不了目录」的行：单条跳过，别让整批被
    # strict_catalog 拒掉（一条卡名找不到发卡行不该拖累其它 9 条活动）
    known_issuers = {str(getattr(item, "code", "")) .upper() for item in issuers} | {
        str(item["code"]).upper() for item in plan["issuers"]
    }
    known_products = {str(getattr(item, "code", "")) .upper() for item in products} | {
        str(item["code"]).upper() for item in plan["products"]
    }
    skipped: list[dict[str, Any]] = []
    for row in rows:
        missing: list[str] = list(row.pop("_unresolved", []))
        for token in row.get("banks") or []:
            token = str(token).strip()
            if token and token.upper() != "ALL" and token.upper() not in known_issuers:
                missing.append(f"banks:{token}")
        for token in row.get("product_ids") or []:
            token = str(token).strip()
            if token and token.upper() != "ALL" and token.upper() not in known_products:
                missing.append(f"product_ids:{token}")
        if missing:
            row["_skip"] = True
            raw = row.get("raw_json") if isinstance(row.get("raw_json"), dict) else {}
            skipped.append(
                {
                    "title": row.get("title"),
                    "missing": missing,
                    "source_group": raw.get("source_group"),
                    "source_message_ids": raw.get("source_message_ids") or [],
                }
            )

    # 目录对齐之后再判：先剔除「已经结束」的，再判模糊
    now_ts = int(datetime.now(timezone.utc).timestamp())
    for row in rows:
        if row.get("_blocked") or row.get("_skip"):
            continue
        try:
            end_ts = int(row.get("end_time") or 0)
        except (TypeError, ValueError):
            end_ts = 0
        if end_ts and end_ts < now_ts:
            row["_skip"] = True
            raw = row.get("raw_json") if isinstance(row.get("raw_json"), dict) else {}
            skipped_expired.append(
                {
                    "title": row.get("title"),
                    "reason": "expired",
                    "source_group": raw.get("source_group"),
                    "end_time": end_ts,
                }
            )
            continue
        vague = activity_is_vague(row)
        if vague is None:
            continue
        row["_skip"] = True
        raw = row.get("raw_json") if isinstance(row.get("raw_json"), dict) else {}
        skipped_vague.append(
            {
                "title": row.get("title"),
                "reason": vague,
                "source_group": raw.get("source_group"),
                "evidence": str(raw.get("evidence") or "")[:80],
            }
        )

    return {
        "plan": plan,
        "errors": errors,
        "invalid": invalid,
        "ambiguous": ambiguous,
        "notes": notes,
        "skipped": [*skipped_expired, *skipped_vague, *skipped],
    }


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
            rows = [row for row in rows if not row.pop("_blocked", False) and not row.pop("_skip", False)]
            if not rows:
                # 目录对齐后一条都不剩（卡名/发卡行解析不出来）：不要把空 rows 发给
                # activity_ingest（它要求非空，会变成工具内部异常把整轮跑挂）
                return {
                    "planned": planned,
                    "created": {"issuers": [], "products": [], "errors": []},
                    "ingest": {
                        "ok": True,
                        "dry_run": not args.commit,
                        "imported": 0,
                        "duplicates": [],
                        "near_duplicates": [],
                        "rejected": [],
                        "assigned_ids": [],
                        "unknown_issuers": [],
                        "unknown_product_ids": [],
                        "skipped": "no_rows_after_plan",
                    },
                }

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

    if args.reader_app:
        try:
            _app_executable(args.reader_app)
        except RuntimeError as error:
            print(str(error), file=sys.stderr)
            return 2
    if args.reader_app and args.group:
        try:
            probe_reader_app(args.reader_app, args.group[0])
        except RuntimeError as error:
            print(str(error), file=sys.stderr)
            return 2
    elif not args.reader or not Path(args.reader).exists():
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

    report: dict[str, Any] = {
        "dry_run": not args.commit,
        "groups": [],
        "candidates": [],
        "duplicates": [],
        "near_duplicates": [],
        "skipped_rows": [],
        "errors": [],
    }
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
        group_times = message_time_index(work["messages"])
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
                    message_times=group_times,
                )
                if row["raw_json"].get("time_inferred"):
                    group_report["time_inferred"] = group_report.get("time_inferred", 0) + 1
                source_ref = row["raw_json"]["source_ref"]
                if source_ref in known_refs:
                    # 同渠道同消息重跑：只是便宜的前置拦截，真正的活动判重在下游
                    report["duplicates"].append(
                        {"source_ref": source_ref, "title": row.get("title"), "reason": "source_ref"}
                    )
                    continue
                known_refs.add(source_ref)
                all_rows.append(row)
                report["candidates"].append({"group": group, "source_ref": source_ref, "title": row.get("title")})

    if remote and not all_rows:
        # 没有候选就别调远端：activity_ingest 明确要求 rows 非空，空调用会变成
        # 「工具内部异常」，把整轮跑挂（水位也就永远不前进）
        report["skipped"] = "no_candidates"
        report["ingest"] = {
            "ok": True,
            "dry_run": not args.commit,
            "imported": 0,
            "duplicates": [],
            "near_duplicates": [],
            "rejected": [],
            "assigned_ids": [],
            "unknown_issuers": [],
            "unknown_product_ids": [],
        }
        if args.output:
            Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=2))
        if use_watermark and args.commit and not report["errors"]:
            for work in group_work:
                last = work.get("last")
                if last:
                    state["groups"][work["group"]] = {
                        "last_timestamp": int(last.get("timestamp") or 0),
                        "last_sort_seq": int(last.get("sort_seq") or 0),
                        "last_server_id": str(last.get("server_id") or ""),
                    }
            save_watermark(args.state_file, state)
        return 0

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
            report["region_notes"] = planned.get("notes", [])
            report["skipped_rows"] = planned.get("skipped", [])
            report["errors"].extend(planned["errors"])
            report["catalog_created"] = remote_result["created"]
            report["ingest"] = remote_result["ingest"]
            report["duplicates"].extend(remote_result["ingest"].get("duplicates") or [])
            report["near_duplicates"].extend(remote_result["ingest"].get("near_duplicates") or [])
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
        report["region_notes"] = planned.get("notes", [])
        report["skipped_rows"] = planned.get("skipped", [])
        report["errors"].extend(planned["errors"])
        if planned["ambiguous"]:
            log_path = Path(args.ambiguous_log) if args.ambiguous_log else ROOT / "log/ambiguous-catalog.jsonl"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with log_path.open("a", encoding="utf-8") as handle:
                for item in planned["ambiguous"]:
                    handle.write(json.dumps(item, ensure_ascii=False) + "\n")
            report["ambiguous_log"] = str(log_path)
        all_rows = [row for row in all_rows if not row.pop("_blocked", False) and not row.pop("_skip", False)]

        if args.dump_rows:
            report["rows"] = [
                {
                    "id": row.get("id"),
                    "title": row.get("title"),
                    "banks": row.get("banks"),
                    "product_ids": row.get("product_ids"),
                    "countries": row.get("countries"),
                    "threshold_amount": row.get("threshold_amount"),
                    "discount_amount": row.get("discount_amount"),
                    "frequency": row.get("frequency"),
                    "reward_form": row.get("reward_form"),
                    "scenario": row.get("scenario"),
                    "window": day_window(row),
                    "time_inferred": window_inferred(row),
                }
                for row in all_rows
            ]

        # 渠道无关的活动判重：同一条活动换个群、换句措辞再报一次，不应该多一条记录。
        # 必须在目录对齐之后做——此时 banks/product_ids 已经是 code，才能和库里旧行比。
        dedupe_index = ActivityDedupeIndex(repository.load_activity_rows())
        kept_rows: list[dict[str, Any]] = []
        for row in all_rows:
            match = dedupe_index.check(row)
            if match["duplicate"] is not None:
                report["duplicates"].append({"title": row.get("title"), **match["duplicate"]})
                continue
            report["near_duplicates"].extend(
                {"title": row.get("title"), **item} for item in match["near_duplicates"]
            )
            dedupe_index.add(row)
            kept_rows.append(row)
        all_rows = kept_rows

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
