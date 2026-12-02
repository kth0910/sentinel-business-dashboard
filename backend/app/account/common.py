"""계정 RPC가 함께 쓰는 도우미: 로그인한 계정 읽기, 409 오류, 사람별 시도 횟수 제한(메모리)."""
import time
from collections import deque
from collections.abc import Callable

from app.auth.models import User
from app.rpc.errors import RateLimitedError, RpcError, UnauthorizedError
from app.rpc.registry import RpcContext

LOGIN_REQUIRED = "로그인이 필요합니다."


class ConflictError(RpcError):
    """확인한 내용과 서버 상태가 다르다(원본 ApiError 409)."""

    status = 409
    name = "ConflictError"


def require_user(ctx: RpcContext) -> str:
    if not ctx.user_id:
        raise UnauthorizedError(LOGIN_REQUIRED)
    return ctx.user_id


async def login_user(ctx: RpcContext) -> User:
    user = await ctx.db.get(User, ctx.user_id) if ctx.user_id else None
    if user is None:
        raise UnauthorizedError(LOGIN_REQUIRED)
    return user


class PerUserLimit:
    """사람마다 `window`초 안에 `limit`번까지(원본 ratelimit.ts `hit`). 워커 하나 기준 메모리 표."""

    def __init__(self, limit: int, window: float, clock: Callable[[], float] = time.monotonic, max_keys: int = 10_000):
        self.limit = limit
        self.window = window
        self._clock = clock
        self._max_keys = max_keys
        self._hits: dict[str, deque[float]] = {}

    def hit(self, key: str, message: str) -> None:
        """한 번 센다. 한도를 넘었으면 429."""
        now = self._clock()
        times = self._hits.get(key)
        if times is None:
            if len(self._hits) >= self._max_keys:
                del self._hits[next(iter(self._hits))]
            times = self._hits[key] = deque()
        while times and times[0] <= now - self.window:
            times.popleft()
        if len(times) >= self.limit:
            raise RateLimitedError(message)
        times.append(now)

    def reset(self) -> None:
        self._hits.clear()
