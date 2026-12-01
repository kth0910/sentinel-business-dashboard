"""예약 작업 실행기: 원본 apps/server/src/scheduler.ts를 옮긴 것.

작업은 `scheduled_jobs` 테이블에 저장하므로 서버를 다시 켜도 남고, 첫 확인에서 밀린 작업을 실행한다.
원본은 다음 작업 시각에 맞춘 타이머지만 여기서는 서버 프로세스 안의 폴링 태스크 하나가 15초마다 확인한다
(uvicorn 워커 1개 전제). 처리기가 실패하면 시도 횟수²분 뒤 다시 하고, 5번 실패하면 버린다.
"""
import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import BigInteger, Column, Index, Integer, String, Table, delete, select
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db import Base
from app.records.store import now_ms

logger = logging.getLogger(__name__)

scheduled_jobs = Table(
    "scheduled_jobs",
    Base.metadata,
    Column("key", String, primary_key=True),
    Column("kind", String, nullable=False),
    Column("run_at", BigInteger, nullable=False),
    Column("payload", JSONB, nullable=False),
    Column("attempts", Integer, nullable=False, server_default="0"),
    Column("created_time", BigInteger, nullable=False),
    Index("ix_scheduled_jobs_run_at", "run_at"),
)

MAX_KEY = 300
MAX_ATTEMPTS = 5
POLL_SECONDS = 15


@dataclass
class Job:
    key: str
    kind: str
    run_at: int
    payload: Any
    attempts: int
    created_time: int


JobHandler = Callable[[AsyncSession, Any, Job], Awaitable[Any]]
_handlers: dict[str, JobHandler] = {}
_run_lock = asyncio.Lock()


def register_job_handler(kind: str, fn: JobHandler) -> None:
    _handlers[kind] = fn


def _job(row) -> Job:
    return Job(row.key, row.kind, row.run_at, row.payload, row.attempts, row.created_time)


async def schedule_job(db: AsyncSession, kind: str, key: str, run_at: int, payload: Any = None) -> None:
    """키로 덮어쓴다(시도 횟수 0). 커밋하지 않는다(부른 쪽 트랜잭션에 들어간다)."""
    if not key or len(key) > MAX_KEY:
        raise ValueError("작업 키는 1~300자여야 합니다.")
    values = {"key": key, "kind": kind, "run_at": int(run_at), "payload": payload, "attempts": 0, "created_time": now_ms()}
    stmt = insert(scheduled_jobs).values(**values)
    await db.execute(stmt.on_conflict_do_update(index_elements=["key"], set_={
        k: stmt.excluded[k] for k in ("kind", "run_at", "payload", "attempts", "created_time")}))


async def cancel_job(db: AsyncSession, key: str) -> None:
    await db.execute(delete(scheduled_jobs).where(scheduled_jobs.c.key == key))


def _escape_like(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


async def cancel_jobs(db: AsyncSession, prefix: str) -> None:
    await db.execute(delete(scheduled_jobs).where(scheduled_jobs.c.key.like(_escape_like(prefix) + "%", escape="\\")))


async def get_job(db: AsyncSession, key: str) -> Job | None:
    row = (await db.execute(select(scheduled_jobs).where(scheduled_jobs.c.key == key))).first()
    return _job(row) if row else None


async def list_jobs(db: AsyncSession, prefix: str, limit: int = 500) -> list[Job]:
    q = select(scheduled_jobs).where(scheduled_jobs.c.key.like(_escape_like(prefix) + "%", escape="\\")) \
        .order_by(scheduled_jobs.c.run_at).limit(limit)
    return [_job(r) for r in (await db.execute(q)).all()]


async def run_due_jobs(session_factory: async_sessionmaker, now: int | None = None, limit: int = 200) -> int:
    """때가 된 작업을 run_at 순으로 실행하고 실행한 수를 돌려준다. 한 번에 한 묶음만 돈다."""
    async with _run_lock:
        now = now if now is not None else now_ms()
        async with session_factory() as db:
            due = [_job(r) for r in (await db.execute(
                select(scheduled_jobs).where(scheduled_jobs.c.run_at <= now).order_by(scheduled_jobs.c.run_at).limit(limit)
            )).all()]
        ran = 0
        for job in due:
            fn = _handlers.get(job.kind)
            if fn is None:
                continue  # 처리기가 없는 작업은 남겨 둔다(그 기능을 켜면 실행된다)
            async with session_factory() as db:
                taken = await db.execute(delete(scheduled_jobs).where(
                    scheduled_jobs.c.key == job.key, scheduled_jobs.c.run_at == job.run_at))
                await db.commit()
                if taken.rowcount == 0:
                    continue  # 그사이 다시 예약됐다
                ran += 1
                try:
                    await fn(db, job.payload, job)
                except Exception:
                    await db.rollback()
                    logger.exception("예약 작업 실패(key=%s, kind=%s, 시도 %d)", job.key, job.kind, job.attempts + 1)
                    attempts = job.attempts + 1
                    if attempts < MAX_ATTEMPTS and await get_job(db, job.key) is None:
                        await db.execute(insert(scheduled_jobs).values(
                            key=job.key, kind=job.kind, run_at=now + attempts * attempts * 60_000, payload=job.payload,
                            attempts=attempts, created_time=job.created_time,
                        ).on_conflict_do_nothing())
                        await db.commit()
        return ran


class Scheduler:
    """POLL_SECONDS마다 run_due_jobs를 부르는 태스크 하나."""

    def __init__(self, session_factory: async_sessionmaker):
        self.session_factory = session_factory
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop())

    async def _loop(self) -> None:
        while True:
            try:
                await run_due_jobs(self.session_factory)
            except Exception:
                logger.exception("예약 작업 실행기 오류")
            await asyncio.sleep(POLL_SECONDS)

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
