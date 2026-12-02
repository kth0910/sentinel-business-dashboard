"""오래된 페이지 기록 정리(원본에 없음 — 원본은 버전·활동을 지우지 않는다. 기록·휴지통 계획 결정).

매일 한 번(한국 시간 04:00, 예약 작업 `history-retention`):
- 버전: 7일이 지난 것은 페이지마다 하루(한국 시간)에 마지막 하나만, 100일이 지난 것은 모두 지운다. 페이지마다 최근
  1,000개를 넘는 것도 지운다. 다만 페이지의 가장 최근 버전과 누군가 이름을 붙인 버전은 남긴다.
- 활동·조회 기록: 365일이 지난 것.
- 페이지 레코드가 없어진(영구 삭제·워크스페이스 삭제) 페이지의 기록, 버전이 없어진 이름.

예약은 쓰기 경로(app.history.record)가 처음 기록을 남길 때 하나 만들고, 작업이 돌 때마다 다음 날 것을 다시 넣는다.
"""
import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import delete, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.history.store import page_activity, page_views
from app.notifications.scheduler import Job, get_job, register_job_handler, schedule_job

logger = logging.getLogger(__name__)

JOB = "history-retention"  # 작업 종류이자 키
RUN_HOUR = 4  # 한국 시간
KST = ZoneInfo("Asia/Seoul")
DAY_MS = 86_400_000
KST_OFFSET_MS = 9 * 3_600_000
DAILY_AFTER_DAYS = 7
DELETE_AFTER_DAYS = 100  # 사용자 결정(2026-12-02 밤): 버전 기록 보관 100일
MAX_PER_PAGE = 1000
LOG_DAYS = 365

_ensured: int | None = None  # 이 프로세스에서 예약이 저장된 것을 마지막으로 확인한 시각(하루마다 다시 본다)


def next_run(now: int) -> int:
    """`now` 뒤 첫 한국 시간 04:00(ms)."""
    t = datetime.fromtimestamp(now / 1000, KST)
    run = t.replace(hour=RUN_HOUR, minute=0, second=0, microsecond=0)
    if run <= t:
        run += timedelta(days=1)
    return int(run.timestamp() * 1000)


async def ensure_scheduled(db: AsyncSession, now: int) -> None:
    """정리 작업이 예약돼 있지 않으면 넣는다(부른 쪽 트랜잭션에 들어감). 저장된 것을 보면 하루 동안은 묻지 않는다
    (작업이 거듭 실패해 스케줄러가 버린 경우에도 다음 날 다시 예약된다)."""
    global _ensured
    if _ensured is not None and now - _ensured < DAY_MS:
        return
    if await get_job(db, JOB) is not None:
        _ensured = now
        return
    await schedule_job(db, JOB, JOB, next_run(now))


_PRUNE_SNAPSHOTS = text("""
WITH ranked AS (
  SELECT id, created_time,
         row_number() OVER (PARTITION BY page_id ORDER BY created_time DESC, id DESC) AS rn_page,
         row_number() OVER (PARTITION BY page_id, (created_time + :kst) / :day ORDER BY created_time DESC, id DESC) AS rn_day
  FROM page_snapshots
)
DELETE FROM page_snapshots s USING ranked r
WHERE s.id = r.id AND r.rn_page > 1
  AND NOT EXISTS (SELECT 1 FROM snapshot_bookmarks b WHERE b.snapshot_id = s.id)
  AND (r.created_time < :old OR (r.created_time < :daily AND r.rn_day > 1) OR r.rn_page > :max_per_page)
""")

_ORPHANS = [
    text("DELETE FROM page_snapshots s WHERE NOT EXISTS "
         "(SELECT 1 FROM records r WHERE r.tbl = 'block' AND r.id = s.page_id)"),
    text("DELETE FROM page_activity a WHERE NOT EXISTS "
         "(SELECT 1 FROM records r WHERE r.tbl = 'block' AND r.id = a.page_id)"),
    text("DELETE FROM page_views v WHERE NOT EXISTS "
         "(SELECT 1 FROM records r WHERE r.tbl = 'block' AND r.id = v.page_id)"),
    text("DELETE FROM snapshot_bookmarks b WHERE NOT EXISTS "
         "(SELECT 1 FROM page_snapshots s WHERE s.id = b.snapshot_id)"),
]


async def prune_history(db: AsyncSession, now: int) -> dict[str, int]:
    """정리 규칙을 한 번 적용한다. 지운 줄 수(종류별). 커밋하지 않는다."""
    out: dict[str, int] = {}
    res = await db.execute(_PRUNE_SNAPSHOTS, {
        "kst": KST_OFFSET_MS, "day": DAY_MS, "old": now - DELETE_AFTER_DAYS * DAY_MS,
        "daily": now - DAILY_AFTER_DAYS * DAY_MS, "max_per_page": MAX_PER_PAGE,
    })
    out["snapshots"] = res.rowcount or 0
    cutoff = now - LOG_DAYS * DAY_MS
    out["activity"] = (await db.execute(delete(page_activity).where(page_activity.c.last_time < cutoff))).rowcount or 0
    out["views"] = (await db.execute(delete(page_views).where(page_views.c.time < cutoff))).rowcount or 0
    orphans = 0
    for stmt in _ORPHANS:
        orphans += (await db.execute(stmt)).rowcount or 0
    out["orphans"] = orphans
    return out


async def run_job(db: AsyncSession, payload, job: Job) -> None:
    """예약 작업 처리기: 정리하고 다음 날 것을 예약한 뒤 커밋한다."""
    from app.history import record  # 시각을 바꿔 끼우는 테스트와 같은 시계

    now = record.now_ms()
    counts = await prune_history(db, now)
    await schedule_job(db, JOB, JOB, next_run(now))
    await db.commit()
    logger.info("페이지 기록 정리: %s", counts)


register_job_handler(JOB, run_job)
