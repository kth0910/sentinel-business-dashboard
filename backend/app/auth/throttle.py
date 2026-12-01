"""로그인 시도 횟수 제한(메모리, 워커 하나 기준).

아이디별·IP별로 최근 시도 시각을 기억한다. 시도는 확인(사내 서버·비밀번호) **전에** 미리 실패로 적어 두고
(동시에 여러 요청을 보내도 한도를 넘지 못하게), 성공하면 지운다. 한도를 넘으면 확인 전에 거절한다.
워커를 여러 개 띄우면 워커마다 따로 센다(지금은 워커 하나로 운영).
"""

import hashlib
import itertools
import time
from collections import deque
from collections.abc import Callable

from app.rpc.errors import RateLimitedError

RATE_LIMITED_MESSAGE = "로그인 시도가 너무 많습니다. 잠시 뒤에 다시 시도해 주세요."

_MAX_KEYS = 10_000  # 표 하나에 기억하는 키 수 상한(메모리 상한)
_PRUNE_BATCH = 64  # 가득 찼을 때 한 번에 살펴보는 오래된 키 수(전체를 훑지 않는다)


def _key(value: str) -> bytes:
    # 입력 길이와 상관없이 16바이트로 기억한다.
    return hashlib.blake2b(value.encode("utf-8", "surrogatepass"), digest_size=16).digest()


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
        self._by_id: dict[bytes, deque[float]] = {}
        self._by_ip: dict[bytes, deque[float]] = {}

    def _recent(self, table: dict[bytes, deque[float]], key: bytes) -> int:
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

    def _add(self, table: dict[bytes, deque[float]], key: bytes, now: float) -> None:
        if key not in table and len(table) >= _MAX_KEYS:
            # 가장 오래 전에 들어온 키 몇 개만 정리하고, 그래도 가득이면 가장 오래된 키를 버린다.
            for old in list(itertools.islice(table, _PRUNE_BATCH)):
                self._recent(table, old)
            while len(table) >= _MAX_KEYS:
                del table[next(iter(table))]
        table.setdefault(key, deque()).append(now)

    @staticmethod
    def _drop(table: dict[bytes, deque[float]], key: bytes, at: float) -> None:
        times = table.get(key)
        if times is None:
            return
        try:
            times.remove(at)
        except ValueError:
            return
        if not times:
            del table[key]

    def reserve(self, login_key: str, ip: str) -> float:
        """한도 안이면 이번 시도를 미리 실패로 적고 그 시각을 돌려준다. 한도를 넘었으면 RateLimitedError.

        사이에 await가 없어 동시 요청이 같은 빈자리를 두 번 쓰지 못한다.
        """
        id_key, ip_key = _key(login_key), _key(ip) if ip else None
        if self._recent(self._by_id, id_key) >= self.max_per_id or (
            ip_key is not None and self._recent(self._by_ip, ip_key) >= self.max_per_ip
        ):
            raise RateLimitedError(RATE_LIMITED_MESSAGE)
        now = self._clock()
        self._add(self._by_id, id_key, now)
        if ip_key is not None:
            self._add(self._by_ip, ip_key, now)
        return now

    def succeeded(self, login_key: str, ip: str, at: float) -> None:
        """성공: 그 아이디의 기록을 모두 지우고, IP에서는 이번 시도만 지운다."""
        self._by_id.pop(_key(login_key), None)
        if ip:
            self._drop(self._by_ip, _key(ip), at)

    def release_id(self, login_key: str, at: float) -> None:
        """확인하지 못한 시도(사내 서버 장애·시간 초과 등): 아이디 한도에서는 빼고 IP 한도에는 남긴다."""
        self._drop(self._by_id, _key(login_key), at)
