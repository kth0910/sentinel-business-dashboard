"""사용자별 복사 예산: 원본 dbcopy.ts의 assertCopyBudget(hit 1시간 창)을 옮긴 것.

복제·CSV 가져오기·템플릿 적용으로 사용자가 만드는 블록 수를 지난 `COPY_WINDOW_MS`(1시간) 동안 `COPY_BUDGET`개로 제한한다.
메모리에만 두므로 서버를 다시 켜면 초기화되고, 서버 프로세스 하나(워커 1개)를 기준으로 한다.
쓰기 전에 만들 블록 수를 알고 호출한다: 거절이면 아무것도 저장하지 않는다. 쓰기가 나중에 실패해도 쓴 양은 되돌리지
않는다(원본 hit()와 같음).
"""
from collections import deque

from app.records.store import now_ms
from app.rpc.errors import PayloadTooLargeError

COPY_BUDGET = 50_000
COPY_WINDOW_MS = 3_600_000
OVER_BUDGET_MESSAGE = "잠시 뒤에 다시 시도해 주세요. 한 시간에 복사할 수 있는 양을 넘었습니다."

# 사용자 ID → (시각, 블록 수) 기록(오래된 것이 앞)
_spent: dict[str, deque[tuple[int, int]]] = {}


def spend_copy_budget(user_id: str, blocks: int) -> None:
    """지난 1시간 동안 쓴 양 + `blocks`가 예산을 넘으면 PayloadTooLargeError, 아니면 기록한다."""
    if blocks <= 0:
        return
    now = now_ms()
    log = _spent.setdefault(user_id, deque())
    while log and log[0][0] <= now - COPY_WINDOW_MS:
        log.popleft()
    if sum(n for _, n in log) + blocks > COPY_BUDGET:
        raise PayloadTooLargeError(OVER_BUDGET_MESSAGE)
    log.append((now, blocks))


def reset_copy_budget() -> None:
    """테스트용: 모든 사용자의 기록을 비운다."""
    _spent.clear()
