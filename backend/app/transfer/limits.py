"""가져오기·내보내기의 무거운 일 자리와 요청 횟수 제한.

서버는 uvicorn 워커 하나라 해석·그리기·압축 같은 CPU 일을 이벤트 루프에서 하면 앱 전체가 멈춘다. 그런 일은
`run_heavy`로 스레드에서 하고, 동시에 `MAX_HEAVY`개까지만 돌린다(나머지는 `WAIT_SECONDS` 동안 자리를 기다리다
429). 스레드 안에서는 DB를 열지 않는다(비동기 세션은 스레드에 안전하지 않다).

`hit`은 원본 ratelimit.ts의 hit(메모리 슬라이딩 창). 서버를 다시 켜면 초기화된다.
"""
import asyncio
import time
from collections import deque
from collections.abc import Callable
from typing import Any, TypeVar

from app.rpc.errors import RateLimitedError

T = TypeVar("T")

MAX_HEAVY = 2
WAIT_SECONDS = 10.0
BUSY = "다른 가져오기·내보내기가 진행 중입니다. 잠시 뒤에 다시 시도해 주세요."

_slots: asyncio.Semaphore | None = None
_slots_loop: asyncio.AbstractEventLoop | None = None
_hits: dict[str, deque[float]] = {}


def _semaphore() -> asyncio.Semaphore:
    # 이벤트 루프마다 하나(테스트는 테스트마다 새 루프를 쓴다)
    global _slots, _slots_loop
    loop = asyncio.get_running_loop()
    if _slots is None or _slots_loop is not loop:
        _slots, _slots_loop = asyncio.Semaphore(MAX_HEAVY), loop
    return _slots


async def run_heavy(fn: Callable[..., T], *args: Any) -> T:
    """`fn(*args)`를 스레드에서 실행한다. 빈 자리를 `WAIT_SECONDS` 기다리다 없으면 RateLimitedError."""
    sem = _semaphore()
    try:
        await asyncio.wait_for(sem.acquire(), WAIT_SECONDS)
    except TimeoutError:
        raise RateLimitedError(BUSY) from None
    try:
        return await asyncio.to_thread(fn, *args)
    finally:
        sem.release()


def hit(key: str, limit: int, window_ms: int, count: int = 1) -> bool:
    """지난 `window_ms` 동안 `key`로 센 수 + `count`가 `limit` 이하면 기록하고 참, 넘으면 기록하지 않고 거짓."""
    now = time.monotonic() * 1000
    log = _hits.setdefault(key, deque())
    while log and log[0] <= now - window_ms:
        log.popleft()
    if len(log) + count > limit:
        return False
    log.extend([now] * count)
    return True


def reset_limits() -> None:
    """테스트용: 요청 횟수 기록을 비운다."""
    _hits.clear()
