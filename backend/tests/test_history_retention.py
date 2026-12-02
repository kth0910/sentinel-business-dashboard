"""오래된 페이지 기록 정리(예약 작업 history-retention)."""
from datetime import datetime

from sqlalchemy import delete, insert, select

from app.history import retention
from app.history.store import page_activity, page_snapshots, page_views, snapshot_bookmarks
from app.notifications.scheduler import get_job, scheduled_jobs
from app.records.store import new_id
from tests.history_fixtures import (  # noqa: F401  (픽스처)
    MIN,
    activities,
    add_page,
    clock,
    hws,
    set_title,
)
from tests.members_fixtures import mws  # noqa: F401

DAY = 86_400_000


async def _snap(db, page_id, at, sid=None):
    sid = sid or new_id()
    await db.execute(insert(page_snapshots).values(
        id=sid, page_id=page_id, space_id=None, created_time=at, author_ids=[], data={"blocks": []}))
    return sid


async def _snap_ids(db, page_id):
    q = select(page_snapshots.c.id).where(page_snapshots.c.page_id == page_id).order_by(page_snapshots.c.created_time)
    return list((await db.execute(q)).scalars())


def _kst(y, m, d, h=12):
    return int(datetime(y, m, d, h, tzinfo=retention.KST).timestamp() * 1000)


async def test_retention_rules(client, db, hws, clock):
    p = hws["P"]
    now = clock.t
    old_a = await _snap(db, p, now - 120 * DAY)
    old_b = await _snap(db, p, now - 101 * DAY)  # 100일이 지남 → 지운다
    old_kept = await _snap(db, p, now - 110 * DAY)  # 이름 붙인 버전
    await db.execute(insert(snapshot_bookmarks).values(snapshot_id=old_kept, user_id=hws["u1"], name="분기 말", created_time=1))
    day95 = now - 95 * DAY  # 90일은 지났지만 100일 안 → 그날 마지막 하나는 남는다
    day95_snaps = [await _snap(db, p, day95 + i * MIN) for i in range(2)]
    day = now - 30 * DAY
    same_day = [await _snap(db, p, day + i * MIN) for i in range(3)]  # 30일 전 같은 날 세 개 → 마지막 하나
    recent = [await _snap(db, p, now - DAY + i * MIN) for i in range(3)]  # 7일 안 → 모두
    # 버전이 하나뿐인 오래된 페이지는 그 하나를 남긴다
    c = await add_page(client, hws["space"], p, "하위")
    lone = await _snap(db, c, now - 400 * DAY)
    await db.commit()
    counts = await retention.prune_history(db, now)
    await db.commit()
    assert await _snap_ids(db, p) == [old_kept, day95_snaps[-1], same_day[-1], *recent]
    assert await _snap_ids(db, c) == [lone]
    assert counts["snapshots"] == 5
    assert old_a not in await _snap_ids(db, p) and old_b not in await _snap_ids(db, p)
    assert retention.DELETE_AFTER_DAYS == 100


async def test_retention_per_page_cap(client, db, hws, clock, monkeypatch):
    monkeypatch.setattr(retention, "MAX_PER_PAGE", 3)
    p = hws["P"]
    ids = [await _snap(db, p, clock.t - 10 * MIN + i * MIN) for i in range(5)]
    await db.execute(insert(snapshot_bookmarks).values(snapshot_id=ids[0], user_id=hws["u1"], name="처음", created_time=1))
    await db.commit()
    await retention.prune_history(db, clock.t)
    await db.commit()
    assert await _snap_ids(db, p) == [ids[0], *ids[2:]]


async def test_retention_logs_and_orphans(client, db, hws, clock):
    p = hws["P"]
    now = clock.t
    await db.execute(insert(page_activity).values(
        id=new_id(), space_id=None, page_id=p, block_id=p, user_id=hws["u1"], type="edited",
        created_time=now - 400 * DAY, last_time=now - 400 * DAY, data={}))
    keep_act = new_id()
    await db.execute(insert(page_activity).values(
        id=keep_act, space_id=None, page_id=p, block_id=p, user_id=hws["u1"], type="edited",
        created_time=now - 10 * DAY, last_time=now - 10 * DAY, data={}))
    await db.execute(insert(page_views).values(id=new_id(), page_id=p, space_id=None, user_id=hws["u1"], time=now - 400 * DAY))
    await db.execute(insert(page_views).values(id=new_id(), page_id=p, space_id=None, user_id=hws["u1"], time=now - DAY))
    gone_page = new_id()
    gone_snap = await _snap(db, gone_page, now - DAY)
    await db.execute(insert(snapshot_bookmarks).values(snapshot_id=gone_snap, user_id=hws["u1"], name="x", created_time=1))
    await db.execute(insert(page_views).values(id=new_id(), page_id=gone_page, space_id=None, user_id=hws["u1"], time=now))
    await db.commit()
    await retention.prune_history(db, now)
    await db.commit()
    assert [a.id for a in await activities(db, p)] == [keep_act]
    assert len((await db.execute(select(page_views).where(page_views.c.page_id == p))).all()) == 1
    assert await _snap_ids(db, gone_page) == []
    assert (await db.execute(select(snapshot_bookmarks).where(snapshot_bookmarks.c.snapshot_id == gone_snap))).first() is None
    assert (await db.execute(select(page_views).where(page_views.c.page_id == gone_page))).first() is None


def test_next_run():
    assert retention.next_run(_kst(2027, 1, 15, 3)) == _kst(2027, 1, 15, 4)
    assert retention.next_run(_kst(2027, 1, 15, 4)) == _kst(2027, 1, 16, 4)
    assert retention.next_run(_kst(2027, 1, 15, 23)) == _kst(2027, 1, 16, 4)


async def test_job_scheduled_and_reschedules(client, db, hws, clock, monkeypatch):
    monkeypatch.setattr(retention, "_ensured", None)
    await db.execute(delete(scheduled_jobs).where(scheduled_jobs.c.key == retention.JOB))
    await db.commit()
    await set_title(client, hws["space"], hws["T"], "바뀜")  # 첫 기록이 정리 작업을 예약한다
    job = await get_job(db, retention.JOB)
    assert job is not None and job.kind == retention.JOB
    assert job.run_at == retention.next_run(clock.t)
    old = await _snap(db, hws["P"], clock.t - 200 * DAY)
    await _snap(db, hws["P"], clock.t - 1)
    await db.commit()
    clock.tick(DAY)
    await retention.run_job(db, None, job)
    assert old not in await _snap_ids(db, hws["P"])
    nxt = await get_job(db, retention.JOB)
    assert nxt.run_at == retention.next_run(clock.t) and nxt.run_at > job.run_at
