"""进程内滑动窗口限流。

只用于挡住"按 id 遍历"这类探测请求，不追求精确计费：单进程、内存态，
多进程部署时各自计数（对探测场景已经足够，因为攻击者要撞很多次）。

`GET /api/activities/{id}` 这类"不可枚举"的读接口按 会话用户 / 来源 IP 计数。
"""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Callable

# 内存里最多保留多少个 key 的窗口，防止被随机 key 打爆
DEFAULT_MAX_KEYS = 20_000


class SlidingWindowRateLimiter:
    """按 key 统计最近 `window_seconds` 内的请求次数。

    `limit <= 0` 表示关闭限流（测试或本地调试时用）。
    """

    def __init__(
        self,
        limit: int,
        window_seconds: int,
        *,
        max_keys: int = DEFAULT_MAX_KEYS,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.limit = int(limit)
        self.window_seconds = max(1, int(window_seconds))
        self.max_keys = max(1, int(max_keys))
        self._clock = clock or time.monotonic
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def hit(self, key: str) -> tuple[bool, int]:
        """记一次访问。

        返回 `(是否放行, 建议的 Retry-After 秒数)`。
        """

        if self.limit <= 0:
            return True, 0

        now = self._clock()
        cutoff = now - self.window_seconds
        with self._lock:
            bucket = self._hits.get(key)
            if bucket is None:
                if len(self._hits) >= self.max_keys:
                    self._prune_locked(cutoff)
                bucket = deque()
                self._hits[key] = bucket
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.limit:
                retry_after = max(1, int(self.window_seconds - (now - bucket[0])) + 1)
                return False, retry_after
            bucket.append(now)
            return True, 0

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()

    def _prune_locked(self, cutoff: float) -> None:
        empty: list[str] = []
        for key, bucket in self._hits.items():
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if not bucket:
                empty.append(key)
        for key in empty:
            self._hits.pop(key, None)
        # 仍然超量就丢掉最旧的一批，宁可让少数计数失效也不能吃内存
        if len(self._hits) >= self.max_keys:
            for key in list(self._hits)[: max(1, self.max_keys // 4)]:
                self._hits.pop(key, None)
