"""新 ``activity`` 表的唯一写入入口：线报/抽取结果 -> 校验 -> upsert。

设计约束（见 docs/activity-dimension-model.md §5.4、§6.6）：

* 不合格行**不丢弃**，写进 ``activity_rejected``（带 payload 与全部错误原因），
  「活动填了却没上线」必须能查到原因；
* 校验与规范化全部交给 ``app/activity_row.py``，这里不重复实现；
* 写库只改 MySQL，索引由 ``app/activity_reload.py`` 轮询指纹追平，写路径不碰索引。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping

from .activity_row import RejectedRow, split_valid_rows
from .repository import ActivityRepository


@dataclass(slots=True)
class ImportResult:
    imported: int = 0
    rejected: list[RejectedRow] = field(default_factory=list)
    dry_run: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "imported": self.imported,
            "rejected": len(self.rejected),
            "dry_run": self.dry_run,
        }


def import_activity_rows(
    repository: ActivityRepository,
    rows: Iterable[Mapping[str, Any]],
    *,
    dry_run: bool = False,
) -> ImportResult:
    """按契约写入新表。``dry_run`` 只校验不落库，方便填充前先看一眼错误。"""

    valid, rejected = split_valid_rows(rows)
    result = ImportResult(rejected=rejected, dry_run=dry_run)
    for row in valid:
        if not dry_run:
            repository.upsert_activity_row(row)
        result.imported += 1
    for item in rejected:
        if dry_run:
            continue
        payload = dict(item.payload)
        source_id = payload.get("id")
        repository.insert_activity_rejected(
            payload=payload,
            errors=list(item.errors),
            source_id=str(source_id) if source_id not in (None, "") else None,
        )
    return result


def load_rows_from_file(path: str | Path) -> list[dict[str, Any]]:
    """读取 JSON 数组或 JSONL（每行一条活动）。两种格式都常见，省得调用方转换。"""

    text = Path(path).read_text(encoding="utf-8").strip()
    if not text:
        return []
    if text.startswith("["):
        payload = json.loads(text)
        if not isinstance(payload, list):
            raise ValueError("JSON 文件必须是活动数组")
        return [dict(item) for item in payload]
    rows: list[dict[str, Any]] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            rows.append(dict(json.loads(line)))
        except json.JSONDecodeError as error:
            raise ValueError(f"第 {line_no} 行不是合法 JSON：{error}") from error
    return rows
