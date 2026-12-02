"""휴지통 자동 비우기(예약 작업 trash-retention)와 휴지통에 들어간 시각(deleted_time)을 서버가 찍는 것."""
import time
from datetime import datetime

from sqlalchemy import delete, func, insert, select

from app.automations.model import automation_runs
from app.files.refs import file_refs
from app.files.store import files
from app.history import trash_retention as tr
from app.history.store import page_snapshots, page_views
from app.notifications.scheduler import get_job, scheduled_jobs
from app.records.store import get_record, new_id, records
from app.search.index import search_index
from tests.comment_fixtures import add_thread
from tests.db_fixtures import create_database, set_fields, text
from tests.history_fixtures import (  # noqa: F401  (픽스처)
    MIN,
    add_page,
    add_text,
    clock,
    hws,
    set_title,
)
from tests.members_fixtures import call, mws  # noqa: F401
from tests.test_apply_changes import apply, op, tx

DAY = 86_400_000


async def _trash(db, block_id, at):
    await set_fields(db, "block", block_id, alive=False, deleted_time=at)


async def _alive(db, *ids):
    return [await get_record(db, "block", i) is not None for i in ids]


async def _count(db, table, col, ids):
    return (await db.execute(select(func.count()).select_from(table).where(col.in_(ids)))).scalar_one()


def _kst(y, m, d, h=12):
    return int(datetime(y, m, d, h, tzinfo=tr.KST).timestamp() * 1000)


async def test_auto_empty_rules(client, db, hws, clock):
    sp, p = hws["space"], hws["P"]
    now = clock.t
    old = await add_page(client, sp, p, "31일 된 문서")
    old_child = await add_page(client, sp, old, "함께 지운 하위")
    young = await add_page(client, sp, p, "29일 된 문서")
    restored = await add_page(client, sp, p, "복원한 문서")
    legacy = await add_page(client, sp, p, "시각 모르는 옛 문서")
    weird = await add_page(client, sp, p, "시각이 글자인 옛 문서")
    early = await add_page(client, sp, p, "화면이 찍은 옛 시각")
    alive_child = await add_page(client, sp, young, "살아 있는 하위")
    d = await create_database(client, sp, p, rows=[{"title": "따로 지운 행"}, {"title": "남는 행"}])
    row, kept_row = d["rows"]
    await _trash(db, row, now - 31 * DAY)  # 데이터베이스 행 페이지도 따로 휴지통에 들면 대상
    await _trash(db, old_child, now - 40 * DAY)  # 먼저 지운 하위: 부모가 휴지통에 있으니 부모와 함께
    await _trash(db, old, now - 31 * DAY)
    await _trash(db, young, now - 29 * DAY)
    await set_fields(db, "block", restored, alive=True, deleted_time=now - 60 * DAY)
    await set_fields(db, "block", legacy, alive=False, last_edited_time=1)
    await set_fields(db, "block", weird, alive=False, deleted_time="오래전", last_edited_time=1)
    await _trash(db, early, 0)
    # 기능이 켜진 날(LEGACY_FROM)보다 이르게 세지 않는다: 그 뒤 29일째에는 모두 남는다
    assert await tr.empty_trash(db, tr.LEGACY_FROM + 29 * DAY) == (0, False)
    assert await _alive(db, legacy, weird, early) == [True] * 3
    count, more = await tr.empty_trash(db, now)
    assert (count, more) == (5, False)  # old(하위 포함), legacy, weird, early, row
    assert await _alive(db, old, old_child, legacy, weird, early, row) == [False] * 6
    assert await _alive(db, young, alive_child, restored, p, d["block"], kept_row) == [True] * 6
    assert await tr.empty_trash(db, now) == (0, False)


async def test_auto_empty_cleans_side_tables(client, db, hws, clock):
    """사람이 누르는 영구 삭제와 같은 정리: 하위 레코드, 검색 색인, 파일 참조, 자동화 실행 기록, 방문·알림 받기, 기록 표."""
    from tests.test_automations import SCHEMA, edit_rule

    sp, p = hws["space"], hws["P"]
    a = await add_page(client, sp, p, "지울 문서")
    t = await add_text(client, sp, a, "본문 줄")
    d = await create_database(client, sp, a, schema=SCHEMA, rows=[{"title": "행"}])
    did, cid = await add_thread(client, t, sp, text("댓글"))
    fid = new_id()
    await db.execute(insert(files).values(
        id=fid, space_id=sp, user_id=hws["u1"], name="a.png", mime="image/png", size=1, sha256="0" * 64, created_time=1))
    await db.commit()
    img = new_id()
    res = await apply(client, tx(
        op("block", img, [], "set", {"id": img, "type": "image", "properties": {"source": [[f"/files/{fid}/a.png"]]},
                                     "parent_id": a, "parent_table": "block", "alive": True, "space_id": sp}, space_id=sp),
        op("block", a, ["content"], "listAfter", {"id": img}, space_id=sp),
    ))
    assert res.status_code == 200, res.text
    res = await call(client, "saveAutomation", {"collectionId": d["collection"], "automation": edit_rule("note", "끝")})
    assert res.status_code == 200, res.text
    aid = res.json()["automationId"]
    await db.execute(insert(automation_runs).values(id=new_id(), automation_id=aid, time=1, status="success"))
    await db.commit()
    assert (await call(client, "markPageVisited", {"block": {"id": a}})).status_code == 200
    assert (await call(client, "setPageNotifySettings", {"pageId": a, "level": "all_comments"})).status_code == 200
    clock.tick(2 * MIN)
    await set_title(client, sp, t, "본문 고침")
    await call(client, "recordPageView", {"pageId": a})
    assert await _count(db, page_snapshots, page_snapshots.c.page_id, [a]) > 0
    left = select(func.count()).select_from(records).where(
        (records.c.tbl == "page_visit") & (records.c.parent_id == a)
        | (records.c.tbl == "follow") & (records.c.data["navigable_block_id"].astext == a))
    assert (await db.execute(left)).scalar_one() == 2
    assert await _count(db, file_refs, file_refs.c.record_id, [img]) == 1
    await _trash(db, a, clock.t - 31 * DAY)
    gone = [a, t, img, d["block"], d["rows"][0], d["collection"], d["view"], did, cid, aid]
    assert await _count(db, records, records.c.id, gone) == len(gone)
    assert (await tr.empty_trash(db, clock.t))[0] == 1
    assert await _count(db, records, records.c.id, gone) == 0
    assert await _count(db, search_index, search_index.c.block_id, [a, t]) == 0
    assert await _count(db, file_refs, file_refs.c.record_id, [img]) == 0
    assert await _count(db, automation_runs, automation_runs.c.automation_id, [aid]) == 0
    assert await _count(db, page_snapshots, page_snapshots.c.page_id, [a]) == 0
    assert await _count(db, page_views, page_views.c.page_id, [a]) == 0
    assert (await db.execute(left)).scalar_one() == 0
    assert await get_record(db, "block", p) is not None


async def test_auto_empty_follows_real_children_only(client, db, hws, clock):
    sp, p = hws["space"], hws["P"]
    a = await add_page(client, sp, p, "가")
    b = await add_page(client, sp, hws["team_home"], "남의 페이지")
    await set_fields(db, "block", a, content=[b])  # content에만 적힌(부모가 다른) 블록은 하위가 아니다
    await _trash(db, a, clock.t - 31 * DAY)
    await tr.empty_trash(db, clock.t)
    assert await _alive(db, a, b) == [False, True]


async def test_auto_empty_batches_and_continues(client, db, hws, clock, monkeypatch):
    sp, p = hws["space"], hws["P"]
    pages = [await add_page(client, sp, p, f"문서 {i}") for i in range(5)]
    for i, x in enumerate(pages):
        await _trash(db, x, clock.t - 40 * DAY + i)
    monkeypatch.setattr(tr, "BATCH_PAGES", 2)
    skip: set[str] = set()
    assert await tr.empty_trash_batch(db, clock.t, skip) == (2, True)
    assert await _alive(db, *pages) == [False, False, True, True, True]  # 오래된 것부터
    # 레코드 상한: 첫 페이지는 상한을 넘어도 하나는 지운다
    monkeypatch.setattr(tr, "BATCH_RECORDS", 1)
    assert await tr.empty_trash_batch(db, clock.t, skip) == (1, True)
    # 한 번 실행의 묶음 수 상한을 넘으면 남았다고 알리고, 작업은 1분 뒤에 이어서 하도록 예약한다
    monkeypatch.setattr(tr, "MAX_BATCHES", 1)
    await tr.run_job(db, None, None)
    job = await get_job(db, tr.JOB)
    assert job.run_at == clock.t + tr.CONTINUE_MS
    assert await _alive(db, *pages) == [False, False, False, False, True]
    await tr.run_job(db, None, None)
    assert await _alive(db, *pages) == [False] * 5
    assert (await get_job(db, tr.JOB)).run_at == tr.next_run(clock.t)


async def test_auto_empty_skips_too_big(client, db, hws, clock, monkeypatch):
    from app.history import trash

    sp, p = hws["space"], hws["P"]
    big = await add_page(client, sp, p, "큰 문서")
    for i in range(3):
        await add_text(client, sp, big, f"줄 {i}")
    small = await add_page(client, sp, p, "작은 문서")
    await _trash(db, big, clock.t - 40 * DAY)
    await _trash(db, small, clock.t - 35 * DAY)
    monkeypatch.setattr(trash, "MAX_SUBTREE", 2)
    assert await tr.empty_trash(db, clock.t) == (1, False)
    assert await _alive(db, big, small) == [True, False]


async def test_auto_empty_skips_failing_page(client, db, hws, clock, monkeypatch):
    """한 페이지를 지우다 실패해도 나머지는 지우고, 실패한 페이지는 이어지는 실행에 넘겨 다시 고르지 않는다."""
    sp, p = hws["space"], hws["P"]
    bad = await add_page(client, sp, p, "지우다 실패하는 문서")
    good = await add_page(client, sp, p, "지울 문서")
    later = await add_page(client, sp, p, "다음 묶음 문서")
    await _trash(db, bad, clock.t - 40 * DAY)
    await _trash(db, good, clock.t - 39 * DAY)
    await _trash(db, later, clock.t - 38 * DAY)
    real = tr.purge

    async def flaky(db_, items, page_ids):
        if bad in page_ids:
            raise RuntimeError("실패")
        await real(db_, items, page_ids)

    monkeypatch.setattr(tr, "purge", flaky)
    monkeypatch.setattr(tr, "BATCH_PAGES", 2)
    monkeypatch.setattr(tr, "MAX_BATCHES", 1)
    await tr.run_job(db, None, None)
    assert await _alive(db, bad, good, later) == [True, False, True]
    job = await get_job(db, tr.JOB)
    assert job.run_at == clock.t + tr.CONTINUE_MS and job.payload == {"skip": [bad]}
    await tr.run_job(db, job.payload, job)
    assert await _alive(db, bad, later) == [True, False]
    assert (await get_job(db, tr.JOB)).run_at == tr.next_run(clock.t)


def test_next_run():
    assert tr.next_run(_kst(2027, 1, 15, 2)) == _kst(2027, 1, 15, 3)
    assert tr.next_run(_kst(2027, 1, 15, 3)) == _kst(2027, 1, 16, 3)
    assert tr.next_run(_kst(2027, 1, 15, 23)) == _kst(2027, 1, 16, 3)


async def test_job_scheduled_and_reschedules(client, db, hws, clock, monkeypatch):
    monkeypatch.setattr(tr, "_ensured", None)
    await db.execute(delete(scheduled_jobs).where(scheduled_jobs.c.key == tr.JOB))
    await db.commit()
    await set_title(client, hws["space"], hws["T"], "바뀜")  # 첫 기록이 자동 비우기를 예약한다
    job = await get_job(db, tr.JOB)
    assert job is not None and job.kind == tr.JOB
    assert job.run_at == tr.next_run(clock.t)
    a = await add_page(client, hws["space"], hws["P"], "지울 문서")
    await _trash(db, a, clock.t - 31 * DAY)
    clock.tick(DAY)
    await tr.run_job(db, None, job)
    assert await get_record(db, "block", a) is None
    nxt = await get_job(db, tr.JOB)
    assert nxt.run_at == tr.next_run(clock.t) and nxt.run_at > job.run_at


async def _update(client, space_id, block_id, args):
    res = await apply(client, tx(op("block", block_id, [], "update", args, space_id=space_id)))
    assert res.status_code == 200, res.text


async def test_trash_time_is_server_time(client, db, hws, clock):
    sp, p = hws["space"], hws["P"]
    a = await add_page(client, sp, p, "휴지통에 넣을 문서")
    before = int(time.time() * 1000)
    # 화면이 옛 시각을 보내도 휴지통에 들어가는 순간의 서버 시각으로 저장한다
    await _update(client, sp, a, {"alive": False, "deleted_time": 1, "deleted_by_id": hws["u1"]})
    stamped = (await get_record(db, "block", a))["deleted_time"]
    assert stamped >= before
    # 이미 휴지통에 든 페이지의 시각은 바꿀 수 없다
    await _update(client, sp, a, {"deleted_time": 2})
    assert (await get_record(db, "block", a))["deleted_time"] == stamped
    # 복원하면서 지운 시각은 그대로 지워진다
    await _update(client, sp, a, {"alive": True, "deleted_time": None})
    assert (await get_record(db, "block", a)).get("deleted_time") is None
    # 다시 휴지통에 넣으면 새로 센다
    before = int(time.time() * 1000)
    await _update(client, sp, a, {"alive": False, "deleted_time": 3})
    assert (await get_record(db, "block", a))["deleted_time"] >= before
    # 페이지가 아닌 블록은 손대지 않는다
    t = await add_text(client, sp, p, "문단")
    await _update(client, sp, t, {"alive": False, "deleted_time": 7})
    assert (await get_record(db, "block", t))["deleted_time"] == 7
    # 휴지통에 든 블록을 페이지로 바꾸면 그때 휴지통에 들어간 것으로 본다
    before = int(time.time() * 1000)
    await _update(client, sp, t, {"type": "page"})
    assert (await get_record(db, "block", t))["deleted_time"] >= before


async def test_trash_then_auto_empty_end_to_end(client, db, hws, clock):
    """화면처럼 applyChanges로 휴지통에 넣은 페이지가 30일 뒤 지워진다(29일째에는 남는다)."""
    sp, p = hws["space"], hws["P"]
    a = await add_page(client, sp, p, "휴지통 문서")
    await _update(client, sp, a, {"alive": False, "deleted_time": 1, "deleted_by_id": hws["u1"]})
    at = (await get_record(db, "block", a))["deleted_time"]
    assert await tr.empty_trash(db, at + 29 * DAY) == (0, False)
    assert await _alive(db, a) == [True]
    assert await tr.empty_trash(db, at + 30 * DAY + 1) == (1, False)
    assert await _alive(db, a) == [False]
