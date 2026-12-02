"""휴지통 자동 비우기: 원본 apps/server/src/retention.ts의 runRetention(휴지통 부분).

매일 한 번(한국 시간 03:00, 예약 작업 `trash-retention`) 휴지통에 들어간 지 30일이 지난 페이지를 영구 삭제한다.
- 대상은 휴지통 목록에 보이는 맨 위 페이지(`page`, `collection_view_page`, `alive: false`, 부모 블록이 휴지통에 든 것은
  부모와 함께 지워지므로 건너뜀). 지우는 범위와 곁 표 정리는 사람이 누르는 영구 삭제와 같은 경로(app.history.trash의
  `_subtree`·`purge`: 하위 레코드, 검색 색인·백링크, 파일 참조, 자동화와 실행 기록, 방문 기록·알림 받기, 페이지 기록).
- 휴지통에 들어간 시각은 블록의 `deleted_time`(app.records.apply가 서버 시각으로 찍는다). 이 기능이 켜지기 전에 휴지통에
  든 것(화면이 보낸 값이거나 값이 없음)이 예고 없이 한꺼번에 지워지지 않게, 시각은 LEGACY_FROM보다 이르게 보지 않는다
  (값이 숫자가 아니면 `last_edited_time`).
- 후보는 잠금 없이 고르고, 레코드 쓰기 잠금을 잡은 짧은 트랜잭션에서 다시 확인한 뒤 페이지 BATCH_PAGES개 또는 레코드
  BATCH_RECORDS개까지 지우고 커밋한다. 한 번 실행에서 MAX_BATCHES번까지 돌고, 더 남으면 다음 날이 아니라 CONTINUE_MS
  뒤에 이어서 한다. 지우지 못한 페이지(너무 큼·실패)는 그 실행과 이어지는 실행에서 건너뛴다(다음 날 다시 본다).
- 원본의 `retained_pages`(영구 삭제 전 사본을 30일 더 두고 엔터프라이즈 소유자만 복원)는 만들지 않는다(계획 결정).

예약은 쓰기 경로(app.history.record)가 처음 기록을 남길 때 하나 만들고, 작업이 돌 때마다 다음 것을 다시 넣는다.
"""
import logging
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Numeric, and_, case, exists, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.history.trash import _subtree, purge
from app.notifications.scheduler import Job, get_job, register_job_handler, schedule_job
from app.records.apply import WRITE_LOCK_KEY
from app.records.pages import PAGE_TYPES
from app.records.store import get_record, records

logger = logging.getLogger(__name__)

JOB = "trash-retention"  # 작업 종류이자 키
RUN_HOUR = 3  # 한국 시간(기록 정리 04:00보다 먼저)
KST = ZoneInfo("Asia/Seoul")
DAY_MS = 86_400_000
TRASH_DAYS = 30  # 화면 @nc/shared/retention.ts의 DEFAULT_RETENTION_DAYS와 같은 값
LEGACY_FROM = int(datetime(2026, 12, 3, tzinfo=KST).timestamp() * 1000)  # 휴지통 시각을 이보다 이르게 보지 않는다
BATCH_PAGES = 20
BATCH_RECORDS = 5000
MAX_BATCHES = 25
CONTINUE_MS = 60_000
MAX_SKIP = 1000  # 이어지는 실행에 넘기는 건너뛸 페이지 수

_ensured: int | None = None  # 이 프로세스에서 예약이 저장된 것을 마지막으로 확인한 시각(하루마다 다시 본다)


def next_run(now: int) -> int:
    """`now` 뒤 첫 한국 시간 03:00(ms)."""
    t = datetime.fromtimestamp(now / 1000, KST)
    run = t.replace(hour=RUN_HOUR, minute=0, second=0, microsecond=0)
    if run <= t:
        run += timedelta(days=1)
    return int(run.timestamp() * 1000)


async def ensure_scheduled(db: AsyncSession, now: int) -> None:
    """자동 비우기가 예약돼 있지 않으면 넣는다(부른 쪽 트랜잭션에 들어감). 저장된 것을 보면 하루 동안은 묻지 않는다."""
    global _ensured
    if _ensured is not None and now - _ensured < DAY_MS:
        return
    if await get_job(db, JOB) is not None:
        _ensured = now
        return
    await schedule_job(db, JOB, JOB, next_run(now))


def _trashed_time_sql():
    """휴지통에 들어간 시각(SQL 식): max(숫자 `deleted_time` 또는 `last_edited_time`, LEGACY_FROM)."""
    dt = records.c.data["deleted_time"]
    num = case((func.jsonb_typeof(dt) == "number", dt.astext.cast(Numeric)), else_=None)
    return func.greatest(func.coalesce(num, records.c.last_edited_time, 0), LEGACY_FROM)


def trashed_time(b: dict[str, Any]) -> float:
    """`_trashed_time_sql`과 같은 규칙(레코드 값으로)."""
    dt = b.get("deleted_time")
    if not isinstance(dt, (int, float)) or isinstance(dt, bool):
        dt = b.get("last_edited_time")
        if not isinstance(dt, (int, float)) or isinstance(dt, bool):
            dt = 0
    return max(dt, LEGACY_FROM)


async def _candidates(db: AsyncSession, cutoff: int, skip: set[str], limit: int) -> list[str]:
    parent = records.alias("parent")
    dead_parent = exists().where(
        parent.c.tbl == "block", parent.c.id == records.c.parent_id, parent.c.alive.is_(False))
    t = _trashed_time_sql()
    q = select(records.c.id).where(
        records.c.tbl == "block", records.c.alive.is_(False), records.c.data["type"].astext.in_(PAGE_TYPES),
        t < cutoff, ~and_(records.c.parent_table == "block", dead_parent),
    ).order_by(t, records.c.id).limit(limit)
    if skip:
        q = q.where(records.c.id.notin_(list(skip)))
    return list((await db.execute(q)).scalars())


async def _still_due(db: AsyncSession, b: dict | None, cutoff: int) -> bool:
    """잠금 안에서 다시 본다: 아직 휴지통에 든 페이지이고, 30일이 지났고, 부모 블록이 휴지통에 들지 않았는가."""
    if not b or b.get("alive") is not False or b.get("type") not in PAGE_TYPES or trashed_time(b) >= cutoff:
        return False
    if b.get("parent_table") == "block":
        parent = await get_record(db, "block", b.get("parent_id"))
        if parent and parent.get("alive") is False:
            return False
    return True


async def empty_trash_batch(db: AsyncSession, now: int, skip: set[str]) -> tuple[int, bool]:
    """30일 지난 휴지통 페이지를 한 묶음 영구 삭제하고 커밋한다. (지운 페이지 수, 더 남았는지).
    지우지 못하거나 더는 대상이 아닌 페이지 ID는 `skip`에 더한다(이번 실행에서 다시 고르지 않게)."""
    cutoff = now - TRASH_DAYS * DAY_MS
    try:
        # 잠금 없이: 후보 고르기(블록 전체를 훑는다)와 너무 큰 페이지 걸러내기
        ids = await _candidates(db, cutoff, skip, BATCH_PAGES + 1)
        more = len(ids) > BATCH_PAGES  # 이번 묶음 뒤에도 후보가 있다
        batch: list[str] = []
        for bid in ids[:BATCH_PAGES]:
            b = await get_record(db, "block", bid)
            if b and await _subtree(db, b) is None:
                skip.add(bid)
                logger.warning("휴지통 자동 비우기: 페이지가 너무 커서 건너뜀(id=%s)", bid)
            else:
                batch.append(bid)
        # 쓰기 잠금 안에서: 다시 확인하고 지운다
        await db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": WRITE_LOCK_KEY})
        done: set[tuple[str, str]] = set()
        pages = 0
        for i, bid in enumerate(batch):
            if ("block", bid) in done:
                continue  # 앞에서 지운 페이지의 하위였다(데이터베이스 행 등)
            b = await get_record(db, "block", bid)
            if not await _still_due(db, b, cutoff):
                skip.add(bid)  # 그사이 복원됐거나 부모와 함께 휴지통에 들었다
                continue
            items = await _subtree(db, b)
            if items is None:
                skip.add(bid)
                continue
            items = [x for x in items if x not in done]
            if pages and len(done) + len(items) > BATCH_RECORDS:
                more = True  # 이 페이지부터 다음 묶음에서
                break
            try:
                async with db.begin_nested():
                    await purge(db, items, [rid for table, rid in items if table == "block"])
            except Exception:
                skip.add(bid)
                logger.exception("휴지통 자동 비우기: 페이지를 지우지 못해 건너뜀(id=%s)", bid)
                continue
            done.update(items)
            pages += 1
            if len(done) >= BATCH_RECORDS:
                more = more or i + 1 < len(batch)
                break
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    return pages, more


async def empty_trash(db: AsyncSession, now: int, skip: set[str] | None = None) -> tuple[int, bool]:
    """묶음을 MAX_BATCHES번까지 돈다. (지운 페이지 수, 아직 남았는지). `skip`은 고르지 않을 페이지 ID(더해진다)."""
    skip = skip if skip is not None else set()
    total = 0
    for _ in range(MAX_BATCHES):
        n, more = await empty_trash_batch(db, now, skip)
        total += n
        if not more:
            return total, False
    return total, True


async def run_job(db: AsyncSession, payload, job: Job) -> None:
    """예약 작업 처리기: 비우고, 남았으면 곧바로(CONTINUE_MS 뒤, 건너뛸 페이지를 넘겨서), 아니면 다음 날 것을 예약한다."""
    from app.history import record  # 시각을 바꿔 끼우는 테스트와 같은 시계

    now = record.now_ms()
    prev = payload.get("skip") if isinstance(payload, dict) else None
    skip = {x for x in prev if isinstance(x, str)} if isinstance(prev, list) else set()
    count, more = await empty_trash(db, now, skip)
    if more:
        await schedule_job(db, JOB, JOB, now + CONTINUE_MS, {"skip": sorted(skip)[:MAX_SKIP]})
    else:
        await schedule_job(db, JOB, JOB, next_run(now))
    await db.commit()
    if count or more or skip:
        logger.info("휴지통 자동 비우기: 페이지 %d개 영구 삭제, 건너뜀 %d개%s", count, len(skip), "(남은 것은 이어서)" if more else "")


register_job_handler(JOB, run_job)
