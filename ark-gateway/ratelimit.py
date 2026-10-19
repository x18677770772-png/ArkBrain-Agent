"""每 token 每分钟固定窗口限流（超限 429）。

- key = sha256(Bearer token) 前 16 位（内存里不存 token 明文）
- 窗口 60s 固定窗；limit 可配 ARK_GATEWAY_RATE_LIMIT_PER_MIN（默认 60）
- M1 单进程内存态即可（单实例部署）；多实例/重启清零属预期（限流不是计费）
"""
import hashlib
import time


class RateLimiter:
    def __init__(self) -> None:
        # key → (窗口内计数, 窗口起点 monotonic 秒)
        self._windows: dict[str, tuple[int, float]] = {}

    def allow(self, token: str, limit: int, now: float | None = None) -> bool:
        """消耗一次配额；未超限返回 True。limit<=0 视为不限流。"""
        if limit <= 0:
            return True
        now = time.monotonic() if now is None else now
        key = hashlib.sha256(token.encode("utf-8")).hexdigest()[:16]
        count, start = self._windows.get(key, (0, now - 61.0))
        if now - start >= 60.0:
            count, start = 0, now
        if count >= limit:
            self._windows[key] = (count, start)
            return False
        self._windows[key] = (count + 1, start)
        return True
