import asyncio
import subprocess
import sys

import pytest
from sqlalchemy import create_engine, inspect
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.notifications import scheduler as sched
from app.notifications.scheduler import (
    Scheduler,
    cancel_jobs,
    get_job,
    list_jobs,
    register_job_handler,
    run_due_jobs,
    schedule_job,
)


@pytest.fixture
def sf(test_engine, db):  # db: 테이블을 비운 뒤 시작한다
    return async_sessionmaker(test_engine, expire_on_commit=False)


@pytest.fixture
def handlers():
    added: list[str] = []

    def register(kind, fn):
        added.append(kind)
        register_job_handler(kind, fn)

    yield register
    for k in added:
        sched._handlers.pop(k, None)


def test_migration_creates_scheduled_jobs(test_database_url_env):
    r = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], env=test_database_url_env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    engine = create_engine(test_database_url_env["DATABASE_URL"])
    try:
        assert inspect(engine).has_table("scheduled_jobs")
    finally:
        engine.dispose()
    r = subprocess.run([sys.executable, "-m", "alembic", "downgrade", "base"], env=test_database_url_env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


async def test_schedule_get_list_cancel(db):
    await schedule_job(db, "t", "a:1", 100, {"x": 1})
    await db.commit()
    job = await get_job(db, "a:1")
    assert (job.kind, job.run_at, job.payload, job.attempts) == ("t", 100, {"x": 1}, 0)
    await schedule_job(db, "t", "a:1", 200, {"x": 1})
    await db.commit()
    assert (await get_job(db, "a:1")).run_at == 200
    assert len(await list_jobs(db, "a:")) == 1
    await cancel_jobs(db, "a:")
    await db.commit()
    assert await get_job(db, "a:1") is None
    with pytest.raises(ValueError):
        await schedule_job(db, "t", "k" * 301, 1)


async def test_run_due_jobs(db, sf, handlers):
    got = []

    async def handler(session, payload, job):
        got.append(payload)

    handlers("t", handler)
    await schedule_job(db, "t", "a:1", 100, {"n": 1})
    await schedule_job(db, "t", "a:2", 300, {"n": 2})
    await schedule_job(db, "없는처리기", "b:1", 50, None)
    await db.commit()
    assert await run_due_jobs(sf, now=200) == 1
    assert got == [{"n": 1}]
    assert [j.key for j in await list_jobs(db, "a:")] == ["a:2"]
    assert await get_job(db, "b:1") is not None


async def test_jobs_survive_and_retry(db, sf, handlers):
    async def fail(session, payload, job):
        raise RuntimeError("실패")

    handlers("bad", fail)
    await schedule_job(db, "bad", "f:1", 0)
    await db.commit()
    now = 1_000
    await run_due_jobs(sf, now=now)
    job = await get_job(db, "f:1")
    assert job.attempts == 1 and job.run_at == now + 60_000
    for _ in range(4):
        await run_due_jobs(sf, now=(await get_job(db, "f:1")).run_at)
    assert await get_job(db, "f:1") is None

    async def resched(session, payload, job):
        await schedule_job(session, "bad2", "f:2", 999)
        await session.commit()
        raise RuntimeError("다시 예약 뒤 실패")

    handlers("bad2", resched)
    await schedule_job(db, "bad2", "f:2", 0)
    await db.commit()
    await run_due_jobs(sf, now=now)
    job = await get_job(db, "f:2")
    assert job.run_at == 999 and job.attempts == 0


async def test_scheduler_loop(db, sf, handlers, monkeypatch):
    ran = asyncio.Event()

    async def handler(session, payload, job):
        ran.set()

    handlers("loop", handler)
    await schedule_job(db, "loop", "l:1", 0)
    await db.commit()
    monkeypatch.setattr(sched, "POLL_SECONDS", 0.01)
    s = Scheduler(sf)
    s.start()
    await asyncio.wait_for(ran.wait(), 5)
    await s.stop()
