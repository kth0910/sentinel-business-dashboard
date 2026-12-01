"""로그인 실패 횟수 제한(메모리, 워커 하나 기준).

아이디별·IP별로 최근 실패 시각을 기억해, 한도를 넘으면 사내 서버나 비밀번호 확인 전에 거절한다.
워커를 여러 개 띄우면 워커마다 따로 센다(지금은 워커 하나로 운영).
"""

import time
from collections import deque
from collections.abc import Callable

from app.rpc.errors import RateLimitedError

RATE_LIMITED_MESSAGE = "로그인 시도가 너무 많습니다. 잠시 뒤에 다시 시도해 주세요."

_MAX_KEYS = 10_000  # 이보다 많이 쌓이면 지난 기록을 한 번 정리한다


class LoginThrottle:
    def __init__(
        self,
        max_per_id: int = 5,
        max_per_ip: int = 20,
        window_seconds: float = 15 * 60,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.max_per_id = max_per_id
        self.max_per_ip = max_per_ip
        self.window = window_seconds
        self._clock = clock
        self._by_id: dict[str, deque[float]] = {}
        self._by_ip: dict[str, deque[float]] = {}

    def _recent(self, table: dict[str, deque[float]], key: str) -> int:
        times = table.get(key)
        if not times:
            return 0
        cutoff = self._clock() - self.window
        while times and times[0] <= cutoff:
            times.popleft()
        if not times:
            del table[key]
            return 0
        return len(times)

    def check(self, login_key: str, ip: str) -> None:
        """한도를 넘었으면 RateLimitedError. 확인 전에 부른다."""
        if self._recent(self._by_id, login_key) >= self.max_per_id or (
            ip and self._recent(self._by_ip, ip) >= self.max_per_ip
        ):
            raise RateLimitedError(RATE_LIMITED_MESSAGE)

    def record_failure(self, login_key: str, ip: str) -> None:
        now = self._clock()
        for table, key in ((self._by_id, login_key), (self._by_ip, ip)):
            if not key:
                continue
            if len(table) >= _MAX_KEYS:
                self._prune(table)
            table.setdefault(key, deque()).append(now)

    def record_success(self, login_key: str) -> None:
        self._by_id.pop(login_key, None)

    def _prune(self, table: dict[str, deque[float]]) -> None:
        for key in list(table):
            self._recent(table, key)
        while len(table) >= _MAX_KEYS:  # 그래도 많으면 가장 먼저 들어온 기록부터 버린다(메모리 상한)
            del table[next(iter(table))]
