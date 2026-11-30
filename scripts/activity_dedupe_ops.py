#!/usr/bin/env python3
"""活动判重的运维入口：列出疑似重复，把两条合并成一条。

判重规则见 ``app/activity_dedupe.py``。自动入库时只会跳过 ``identical`` /
``same_activity``，字段冲突但文案很像的只会进 ``near_duplicates`` 报告——
这里就是处理那份报告的入口。

用法::

    .venv/bin/python scripts/activity_dedupe_ops.py list                 # 看有哪些疑似重复
    .venv/bin/python scripts/activity_dedupe_ops.py list --json          # 给脚本用
    .venv/bin/python scripts/activity_dedupe_ops.py list --auto-only     # 只看能直接合并的
    .venv/bin/python scripts/activity_dedupe_ops.py merge --keep 12 --drop 36            # 预览
    .venv/bin/python scripts/activity_dedupe_ops.py merge --keep 12 --drop 36 --commit    # 真合并

合并做的事：字段取并集、更可信的时间覆盖兜底时间、来源记进
``raw_json.merged_sources``、推送记录挪到保留的那条，然后删掉被合并的那条。
默认 dry-run；``--commit`` 会先把两条原样备份到 ``log/activity-merge-<ts>.json``。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.activity_dedupe import (  # noqa: E402
    ActivityDedupeIndex,
    _codes,
    day_window,
    same_activity,
    title_similarity,
    window_inferred,
)
from app.activity_row import validate_activity_row  # noqa: E402
from app.env_loader import load_dotenv  # noqa: E402
from app.mysql_repository import create_mysql_repository_from_env  # noqa: E402

#: 合并时取并集的集合字段
LIST_FIELDS = (
    "merchants",
    "countries",
    "regions",
    "issue_regions",
    "merchant_regions",
    "banks",
    "networks",
    "card_types",
    "product_ids",
)
#: 保留行没填才用被合并行的单值字段
SCALAR_FALLBACK_FIELDS = (
    "scenario",
    "reward_form",
    "frequency",
    "audience",
    "risk_level",
    "stack_group",
    "quota_status",
)
#: 数值字段：保留行说了算，差异只记录不覆盖（可能是不同档位，覆盖会丢信息）
AMOUNT_FIELDS = ("threshold_amount", "discount_amount", "discount_max", "monthly_value")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--backend", choices=["mysql", "memory"], default=None)
    sub = parser.add_subparsers(dest="command", required=True)

    listing = sub.add_parser("list", help="列出疑似重复的活动对")
    listing.add_argument(
        "--min-similarity",
        type=float,
        default=0.6,
        help="标题相似度下限，默认 0.6（0.4 会把「同银行同月的不同券」全倒出来）",
    )
    listing.add_argument("--auto-only", action="store_true", help="只显示可以直接合并的（字段全兼容）")
    listing.add_argument("--json", action="store_true", help="输出 JSON")

    merge = sub.add_parser("merge", help="把 --drop 合并进 --keep，并删掉 --drop")
    merge.add_argument("--keep", type=int, required=True)
    merge.add_argument("--drop", type=int, required=True)
    merge.add_argument("--commit", action="store_true", help="真正写库（默认只预览）")
    merge.add_argument("--force", action="store_true", help="跳过判重校验，人工确认过的差异也合并")
    merge.add_argument("--backup-dir", default=str(ROOT / "log"))
    return parser.parse_args(argv)


def build_repository(backend: str | None):
    load_dotenv()
    resolved = (backend or os.getenv("DATABASE_BACKEND", "mysql") or "mysql").strip().lower()
    if resolved == "memory":
        raise SystemExit("memory 后端没有持久化数据，判重运维请用 --backend mysql")
    return create_mysql_repository_from_env()


def _as_list(value: Any) -> list[str]:
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value]
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("["):
            try:
                return [str(item) for item in json.loads(text)]
            except json.JSONDecodeError:
                return [text]
        return [text] if text else []
    return []


def raw_json_of(row: dict[str, Any]) -> dict[str, Any]:
    raw = row.get("raw_json")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            return {}
    return raw if isinstance(raw, dict) else {}


def find_pairs(rows: list[dict[str, Any]], *, min_similarity: float = 0.4) -> list[dict[str, Any]]:
    """找出疑似重复的活动对。

    只比「同一批发卡行」的候选（``ALL`` 桶跟谁都比），按相似度从高到低返回。
    ``auto`` 表示字段全兼容、合并不会丢信息；``review`` 表示字段有冲突，需要人看。
    """

    pairs: list[dict[str, Any]] = []
    index = ActivityDedupeIndex()
    for row in rows:
        banks = set(_codes(row.get("banks")))
        for candidate in index_candidates(index, row):
            other_banks = set(_codes(candidate.get("banks")))
            if banks and other_banks and "ALL" not in banks | other_banks and not banks & other_banks:
                continue
            matched, conflicts = same_activity(row, candidate)
            similarity = title_similarity(row.get("title"), candidate.get("title"))
            if not matched and similarity < min_similarity:
                continue
            pairs.append(
                {
                    "auto": matched,
                    "similarity": round(similarity, 3),
                    "conflicts": conflicts,
                    "keep": _pair_side(candidate),
                    "drop": _pair_side(row),
                }
            )
        index.add(row)
    pairs.sort(key=lambda item: (not item["auto"], -item["similarity"]))
    return pairs


def index_candidates(index: ActivityDedupeIndex, row: dict[str, Any]) -> list[dict[str, Any]]:
    """复用索引的候选集：判重运维要看到所有可能的对，不做「最像的那一条」收敛。"""

    return list(index.candidates(row))


def _pair_side(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row.get("id"),
        "title": row.get("title"),
        "banks": _codes(row.get("banks")),
        "window": day_window(row),
    }


def merge_rows(keep: dict[str, Any], drop: dict[str, Any]) -> dict[str, Any]:
    """把 ``drop`` 合并进 ``keep``：并集字段、补空字段、记来源。"""

    merged = dict(keep)

    for name in LIST_FIELDS:
        left = _as_list(keep.get(name))
        right = _as_list(drop.get(name))
        if "ALL" in {item.upper() for item in left} or "ALL" in {item.upper() for item in right}:
            merged[name] = ["ALL"]
            continue
        union: list[str] = []
        for item in [*left, *right]:
            if item not in union:
                union.append(item)
        merged[name] = union or ["ALL"]

    for name in SCALAR_FALLBACK_FIELDS:
        if not str(keep.get(name) or "").strip():
            merged[name] = drop.get(name)

    differences: dict[str, dict[str, Any]] = {}
    for name in AMOUNT_FIELDS:
        if _number(keep.get(name)) != _number(drop.get(name)):
            differences[name] = {"keep": _plain(keep.get(name)), "drop": _plain(drop.get(name))}

    # 保留行的时间是兜底出来的（采集当天→月底）而对方是模型给的明确周期时，换成更可信的
    keep_inferred = window_inferred(keep)
    drop_inferred = window_inferred(drop)
    time_source = "keep"
    if keep_inferred and not drop_inferred:
        merged["start_time"] = drop.get("start_time")
        merged["end_time"] = drop.get("end_time")
        time_source = "drop"

    raw = dict(raw_json_of(keep))
    sources = raw.get("merged_sources")
    if not isinstance(sources, list):
        sources = []
    drop_raw = raw_json_of(drop)
    sources.append(
        {
            "activity_id": drop.get("id"),
            "title": drop.get("title"),
            "source_ref": drop_raw.get("source_ref"),
            "source": drop_raw.get("source"),
            "source_group": drop_raw.get("source_group"),
            "source_message_ids": drop_raw.get("source_message_ids") or [],
            "evidence": drop_raw.get("evidence"),
            "time_inferred": drop_inferred or None,
            "merged_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
    )
    raw["merged_sources"] = sources
    if differences:
        # 不覆盖保留行的数值，只把差异留档，避免把「满3万返30」和「满2万返50」糊成一条
        raw["merged_field_differences"] = {**raw.get("merged_field_differences", {}), **differences}
    if time_source == "drop":
        raw["time_inferred_before_merge"] = keep_inferred
        raw.pop("time_inferred", None)
    merged["raw_json"] = raw
    # 保留行的标题/上下线状态不动，创建时间保持最早
    merged["id"] = keep.get("id")
    merged["title"] = keep.get("title")
    merged["status"] = keep.get("status")
    merged["created_at"] = keep.get("created_at") or drop.get("created_at")
    return merged


def _plain(value: Any) -> Any:
    """写进 raw_json 的值必须是 JSON 原生类型：MySQL 的 DECIMAL 是 Decimal。"""

    from decimal import Decimal

    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _number(value: Any) -> float:
    try:
        return round(float(value or 0), 2)
    except (TypeError, ValueError):
        return 0.0


def _comparable(value: Any, *, is_list: bool = False) -> Any:
    if is_list:
        return sorted({item.strip().upper() for item in _as_list(value)})
    return "" if value is None else str(value).strip()


def _print_pairs(pairs: list[dict[str, Any]]) -> None:
    if not pairs:
        print("没有发现疑似重复的活动。")
        return
    auto = sum(1 for item in pairs if item["auto"])
    print(f"共 {len(pairs)} 对疑似重复（可直接合并 {auto} 对）：\n")
    for item in pairs:
        tag = "自动" if item["auto"] else "待确认"
        keep = item["keep"]
        drop = item["drop"]
        print(f"[{tag}] 相似度 {item['similarity']}")
        print(f"  保留 keep #{keep['id']} {keep['title']}")
        print(f"      窗口 {keep['window']}  {keep['banks']}")
        print(f"  合并 drop #{drop['id']} {drop['title']}")
        print(f"      窗口 {drop['window']}  {drop['banks']}")
        if item["conflicts"]:
            print(f"      字段冲突：{', '.join(item['conflicts'])}")
        print(f"  命令：scripts/activity_dedupe_ops.py merge --keep {keep['id']} --drop {drop['id']} --commit")
        print()


def command_list(args: argparse.Namespace, repository) -> int:
    rows = repository.load_activity_rows()
    pairs = find_pairs(rows, min_similarity=args.min_similarity)
    if args.auto_only:
        pairs = [item for item in pairs if item["auto"]]
    if args.json:
        print(json.dumps(pairs, ensure_ascii=False, indent=2))
    else:
        _print_pairs(pairs)
    return 0


def command_merge(args: argparse.Namespace, repository) -> int:
    if args.keep == args.drop:
        print("--keep 和 --drop 不能是同一条", file=sys.stderr)
        return 2
    rows = {int(row["id"]): row for row in repository.load_activity_rows()}
    keep = rows.get(int(args.keep))
    drop = rows.get(int(args.drop))
    if keep is None or drop is None:
        print(f"找不到活动：keep={args.keep} drop={args.drop}", file=sys.stderr)
        return 2

    matched, conflicts = same_activity(keep, drop)
    similarity = title_similarity(keep.get("title"), drop.get("title"))
    print(f"保留 #{args.keep} {keep.get('title')}  窗口 {day_window(keep)}")
    print(f"合并 #{args.drop} {drop.get('title')}  窗口 {day_window(drop)}")
    print(f"字段兼容：{'是' if matched else '否'}（相似度 {similarity:.3f}）")
    if conflicts:
        print(f"字段冲突：{', '.join(conflicts)}")
    if not matched and not args.force:
        print("两行不是同一条活动（或字段冲突），确认无误请加 --force", file=sys.stderr)
        return 1

    merged = merge_rows(keep, drop)
    errors = validate_activity_row(merged, require_id=True)
    if errors:
        print(f"合并后的行不合法：{errors}", file=sys.stderr)
        return 1

    print("合并结果：")
    for name in LIST_FIELDS:
        before, after = _comparable(keep.get(name), is_list=True), _comparable(merged.get(name), is_list=True)
        if before != after:
            print(f"  {name}: {keep.get(name)} ∪ {drop.get(name)} → {merged.get(name)}")
    for name in SCALAR_FALLBACK_FIELDS:
        before, after = _comparable(keep.get(name)), _comparable(merged.get(name))
        if before != after:
            print(f"  {name}: {keep.get(name)} → {merged.get(name)}")
    for name in AMOUNT_FIELDS:
        if _number(keep.get(name)) != _number(drop.get(name)):
            print(f"  {name}: 保留 {keep.get(name)}（对方 {drop.get(name)} 只记差异）")
    print(f"  raw_json.merged_sources += #{args.drop}")

    if not args.commit:
        print("\n（dry-run）加 --commit 才会写库")
        return 0

    backup_dir = Path(args.backup_dir)
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = backup_dir / f"activity-merge-{stamp}.json"
    backup.write_text(
        json.dumps(
            {"keep": _jsonable(keep), "drop": _jsonable(drop), "merged": _jsonable(merged)},
            ensure_ascii=False,
            indent=2,
            # MySQL 的 DECIMAL 会以 Decimal 返回，嵌套在 raw_json 里也序列化不了
            default=str,
        )
        + "\n",
        encoding="utf-8",
    )

    repository.upsert_activity_row(merged)
    moved = repository.merge_push_dispatches(int(args.keep), int(args.drop))
    deleted = repository.delete_activity_row(int(args.drop))
    print(f"\n已合并：删除 #{args.drop}（{deleted}），挪动推送记录 {moved} 条")
    print(f"备份：{backup}")
    return 0


def _jsonable(row: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in row.items():
        if isinstance(value, datetime):
            result[key] = value.isoformat()
        elif isinstance(value, (str, int, float, bool)) or value is None:
            result[key] = value
        else:
            result[key] = str(value)
    return result


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    repository = build_repository(args.backend)
    if args.command == "list":
        return command_list(args, repository)
    if args.command == "merge":
        return command_merge(args, repository)
    raise SystemExit(f"unknown command {args.command}")


if __name__ == "__main__":
    raise SystemExit(main())
