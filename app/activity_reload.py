"""索引重载调度：库是真相，tantivy 只是派生视图。

## 为什么不是「写完立刻重建」

重载是整表重建 + 原子替换快照，1000 行约 4ms，所以定时轮询足够，
不必在写路径上挂钩子。写路径只改 MySQL，索引在下一轮追平。

## 多 worker 下的一致性

`uvicorn --workers N` 时每个进程各持一份内存索引，互相独立。本模块的做法是
**每个进程各跑一个 reloader**，各自轮询同一个指纹，因此：

* 一致性窗口 = ``interval``（默认 30s），不是强一致。
* 每个进程的首次轮询带 ``jitter``（按 pid 派生），避免 N 个进程同时重建。
* 想做到「改完立刻可见」只有两个办法：单 worker，或改成外置索引服务。
  这两条都不在本模块范围内，只在文档里说明。

## 指纹为什么不能只比 MAX(updated_at)

下线一条活动可能只改 ``status``，删除一条活动**根本不改 updated_at**。
两者都会让 ``MAX(updated_at)`` 不变而漏掉重载，所以指纹是
``(行数, 最大 updated_at, 按行内容聚合的哈希)`` 三元组。
"""

from __future__ import annotations

import asyncio
import logging
import os
import random
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Protocol

from .models import ensure_utc

logger = logging.getLogger(__name__)

#: 与 ``docs`` 里活动表的列顺序一致；新增列时同步改这里
FINGERPRINT_SQL = """
SELECT COUNT(*) AS n,
       COALESCE(UNIX_TIMESTAMP(MAX(updated_at)), 0) AS m,
       COALESCE(SUM(CRC32(CONCAT_WS('|', id, status, updated_at))), 0) AS h
FROM activity
"""

ROWS_SQL = """
SELECT id, group_id, title, status,
       merchants, countries, regions, issue_regions, merchant_regions,
       banks, networks, card_types, product_ids, min_level_weight,
       threshold_amount, discount_amount, discount_max, monthly_value,
       reward_form, frequency, max_times, audience, scenario, stack_group,
       risk_level, need_location_change, quota_status,
       start_time, end_time, raw_json
FROM activity
ORDER BY id
"""


def _as_epoch(value: Any) -> int:
    """把 MAX(updated_at) 统一成 epoch 秒。

    SQL 里已经用 ``UNIX_TIMESTAMP``，但不同驱动/旧实现可能回 datetime 或字符串，
    这里兜底一次，避免指纹计算把索引重载整个拖垮。
    """

    if value is None:
        return 0
    if isinstance(value, datetime):
        return int(ensure_utc(value).timestamp())
    text = str(value).strip()
    if not text:
        return 0
    try:
        # 数字 / Decimal("1795921154.000") 都先按 epoch 秒处理
        return int(float(text))
    except ValueError:
        pass
    try:
        return int(ensure_utc(datetime.fromisoformat(text)).timestamp())
    except ValueError:
        return 0


class ActivitySource(Protocol):
    """重载所需的最小数据源：一个指纹 + 一次全量读取。"""

    def fingerprint(self) -> tuple[int, int, int]: ...

    def load_rows(self) -> list[dict[str, Any]]: ...


@dataclass
class SqlActivitySource:
    """直接读活动的表。

    ``fetch_all(sql, params) -> list[dict]`` 是唯一的依赖，便于用任意 DB 客户端实现。
    """

    fetch_all: Callable[[str, tuple], list[dict[str, Any]]]

    def fingerprint(self) -> tuple[int, int, int]:
        rows = self.fetch_all(FINGERPRINT_SQL, ())
        if not rows:
            return (0, 0, 0)
        row = rows[0]
        return (int(row["n"]), _as_epoch(row["m"]), int(row["h"]))

    def load_rows(self) -> list[dict[str, Any]]:
        return self.fetch_all(ROWS_SQL, ())


@dataclass
class RowListSource:
    """内存数据源，用于测试和 memory back end。"""

    rows: list[dict[str, Any]]

    def fingerprint(self) -> tuple[int, int, int]:
        stamp = sum(int(r.get("id", 0)) for r in self.rows)
        return (len(self.rows), 0, stamp)

    def load_rows(self) -> list[dict[str, Any]]:
        return list(self.rows)


class ActivityReloader:
    """按指纹轮询并把变更推给引擎。"""

    def __init__(
        self,
        engine: Any,
        source: ActivitySource,
        interval_seconds: int = 30,
        jitter_seconds: int | None = None,
        max_backoff_seconds: int = 300,
    ) -> None:
        self.engine = engine
        self.source = source
        self.interval = max(1, interval_seconds)
        self.jitter = self.interval // 6 if jitter_seconds is None else max(0, jitter_seconds)
        self.max_backoff = max(self.interval, max_backoff_seconds)
        self._last_fingerprint: tuple[int, int, int] | None = None
        self._failures = 0
        self._last_error: str | None = None
        self._last_checked_at: float = 0.0

    # -- 运行统计 ---------------------------------------------------------

    def stats(self) -> dict[str, Any]:
        return {
            "fingerprint": self._last_fingerprint,
            "failures": self._failures,
            "last_error": self._last_error,
            "last_checked_at": int(self._last_checked_at) or None,
            "interval_seconds": self.interval,
            "engine": self.engine.stats(),
        }

    # -- 单轮 ------------------------------------------------------------

    def run_once(self, force: bool = False) -> bool:
        """检查一次。返回是否真的重建了索引。异常不外抛，记日志并退避。"""
        self._last_checked_at = time.time()
        try:
            fingerprint = self.source.fingerprint()
        except Exception as exc:  # noqa: BLE001 - 轮询任务不能因一次失败而停摆
            self._record_failure(exc)
            return False

        if not force and fingerprint == self._last_fingerprint:
            return False

        try:
            rows = self.source.load_rows()
        except Exception as exc:  # noqa: BLE001
            self._record_failure(exc)
            return False

        try:
            written = self.engine.reload_from_db_rows(rows)
        except Exception as exc:  # noqa: BLE001
            self._record_failure(exc)
            return False

        self._last_fingerprint = fingerprint
        self._failures = 0
        self._last_error = None
        logger.info("activity.reload.ok rows=%d fingerprint=%s", written, fingerprint)
        return True

    def _record_failure(self, exc: Exception) -> None:
        self._failures += 1
        self._last_error = f"{type(exc).__name__}: {exc}"
        logger.warning("activity.reload.failed failures=%d detail=%s", self._failures, self._last_error)

    @property
    def sleep_seconds(self) -> float:
        """失败时指数退避；成功时按固定间隔 + 一点抖动分散多进程。"""
        if self._failures:
            backoff = min(self.interval * (2**self._failures), self.max_backoff)
            return float(backoff)
        if self.jitter <= 0:
            return float(self.interval)
        return float(self.interval + random.uniform(0, self.jitter))

    # -- 常驻 ------------------------------------------------------------

    async def run_forever(self) -> None:
        """启动即拉一次（冷启动必须建索引），之后按间隔轮询。"""
        if self.jitter > 0:
            # 按 pid 派生的固定抖动：N 个 worker 不会同时重建
            await asyncio.sleep((os.getpid() % max(self.jitter, 1)))
        self.run_once(force=True)
        while True:
            await asyncio.sleep(self.sleep_seconds)
            self.run_once()


def build_reloader_from_env(engine: Any, fetch_all: Callable[..., list[dict[str, Any]]] | None) -> ActivityReloader | None:
    """按环境变量装配。未开启或没有数据源时返回 None，调用方跳过即可。"""
    if os.getenv("ACTIVITY_INDEX_ENABLED", "0").strip().lower() not in {"1", "true", "yes"}:
        return None
    if fetch_all is None:
        logger.warning("activity.reload.disabled reason=no_source")
        return None
    interval = int(os.getenv("ACTIVITY_RELOAD_INTERVAL_SECONDS", "30"))
    jitter_env = os.getenv("ACTIVITY_RELOAD_JITTER_SECONDS")
    jitter = int(jitter_env) if jitter_env is not None else None
    return ActivityReloader(
        engine=engine,
        source=SqlActivitySource(fetch_all=fetch_all),
        interval_seconds=interval,
        jitter_seconds=jitter,
    )
