from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.notifications.reminders import date_text, reminder_fire_time, reminder_log, reminders_in
from app.notifications.scheduler import get_job, list_jobs, run_due_jobs
from app.records.serverwrite import ServerWrite
from app.records.store import get_record, new_id
from tests.db_fixtures import add_permissions, create_database, dbws, set_fields, text  # noqa: F401
from tests.members_fixtures import as_user, call, hooks, mws  # noqa: F401
from tests.test_apply_changes import apply, op, tx
from tests.test_comment_notify import notes

SEOUL = "Asia/Seoul"


def kst(dt: datetime) -> tuple[str, str]:
    local = dt.astimezone(timezone(timedelta(hours=9)))
    return local.strftime("%Y-%m-%d"), local.strftime("%H:%M")


def remind(start_date, start_time=None, unit="minute", value=0, **extra) -> list:
    v = {"type": "date", "start_date": start_date, "reminder": {"unit": unit, "value": value}, **extra}
    if start_time:
        v["start_time"] = start_time
    return [["‣", [["d", v]]]]


def test_reminder_fire_time():
    assert reminder_fire_time({"start_date": "2026-12-10", "reminder": {"unit": "day", "value": 1}}, SEOUL) == 1796774400000
    assert reminder_fire_time({"start_date": "2026-12-10", "start_time": "14:30", "time_zone": "UTC",
                               "reminder": {"unit": "minute", "value": 15}}, SEOUL) == 1796912100000
    assert reminder_fire_time({"start_date": "2026-12-10", "reminder": {"unit": "week", "value": 1, "time": "08:00"}},
                              SEOUL) == 1796252400000
    assert reminder_fire_time({"start_date": "2026-12-10", "reminder": {"unit": "minute", "value": 0}}, SEOUL) == 1796828400000
    assert reminder_fire_time({"start_date": "12/10", "reminder": {"unit": "day", "value": 1}}, SEOUL) is None


def test_date_text():
    assert date_text({"start_date": "2026-12-10"}) == "2026년 12월 10일"
    assert date_text({"start_date": "2026-12-10", "start_time": "14:30"}) == "2026년 12월 10일 오후 2:30"
    assert date_text({"start_date": "2026-12-10", "start_time": "00:05"}) == "2026년 12월 10일 오전 12:05"


def test_reminders_in_keys():
    def block(rt):
        return {"id": "b", "properties": {"title": rt}}

    a = reminders_in(block(remind("2026-12-10", value=5)))
    assert len(a) == 1 and a[0].key == reminders_in(block(remind("2026-12-10", value=5)))[0].key
    assert a[0].key != reminders_in(block(remind("2026-12-10", value=6)))[0].key
    row = {"id": "r", "properties": {"due": [["‣", [["d", {"type": "date", "start_date": "2026-12-10"}]]]]}}
    assert len(reminders_in(row, {"due": {"unit": "day", "value": 0}})) == 1
    assert reminders_in(block(remind("2026-12-10", unit="month"))) == []


async def save_title(client, b, s, rt) -> int:
    return (await apply(client, tx(op("block", b, ["properties", "title"], "set", rt, space_id=s)))).status_code


@pytest.fixture
async def rb(db, dbws):
    b = new_id()
    async with ServerWrite(db) as w:
        await w.save("block", {"id": b, "type": "text", "space_id": dbws["space"], "alive": True,
                               "parent_id": dbws["team_home"], "parent_table": "block"})
    return {**dbws, "B": b}


def future(hours=24) -> tuple[str, str]:
    return kst(datetime.now(timezone.utc) + timedelta(hours=hours))


async def test_sync_schedules_and_cancels(client, db, rb):
    s, b = rb["space"], rb["B"]
    d, t = future()
    assert await save_title(client, b, s, [["회의 "], *remind(d, t)]) == 200
    [job] = await list_jobs(db, f"reminder:{b}:")
    assert job.payload["ownerId"] == rb["u1"]
    assert await save_title(client, b, s, [["회의"]]) == 200
    assert await list_jobs(db, f"reminder:{b}:") == []
    assert await save_title(client, b, s, [["회의 "], *remind(d, t)]) == 200
    assert (await apply(client, tx(op("block", b, ["alive"], "set", False, space_id=s)))).status_code == 200
    assert await list_jobs(db, f"reminder:{b}:") == []
    b2 = new_id()
    async with ServerWrite(db) as w:
        await w.save("block", {"id": b2, "type": "text", "space_id": s, "alive": True,
                               "parent_id": rb["team_home"], "parent_table": "block"})
    pd, pt = future(-1)
    assert await save_title(client, b2, s, remind(pd, pt)) == 200
    assert await list_jobs(db, f"reminder:{b2}:") == []


async def test_rejected_call_schedules_nothing(client, db, rb):
    s, b = rb["space"], rb["B"]
    d, t = future()
    await as_user(client, "kim@example.com")
    res = await apply(client, tx(
        op("block", b, ["properties", "title"], "set", remind(d, t), space_id=s),
        op("block", rb["private"], ["properties", "title"], "set", text("남의 것"), space_id=s),
    ))
    assert res.status_code == 403
    assert await list_jobs(db, f"reminder:{b}:") == []


async def test_row_default_reminder(client, db, dbws):
    s = dbws["space"]
    d, _ = future(72)
    schema = {"title": {"name": "이름", "type": "title"},
              "due": {"name": "마감", "type": "date", "default_reminder": {"unit": "day", "value": 1}}}
    db_ = await create_database(client, s, dbws["team_home"], schema=schema, rows=[{"title": "행"}])
    row = db_["rows"][0]
    date_value = [["‣", [["d", {"type": "date", "start_date": d}]]]]
    assert (await apply(client, tx(op("block", row, ["properties", "due"], "set", date_value, space_id=s)))).status_code == 200
    assert len(await list_jobs(db, f"reminder:{row}:")) == 1
    no_default = {**schema, "due": {"name": "마감", "type": "date"}}
    res = await apply(client, tx(op("collection", db_["collection"], ["schema"], "set", no_default, space_id=s)))
    assert res.status_code == 200
    assert await list_jobs(db, f"reminder:{row}:") == []


async def fire_all(test_engine, db, prefix) -> None:
    sf = async_sessionmaker(test_engine, expire_on_commit=False)
    for job in await list_jobs(db, prefix):
        await run_due_jobs(sf, now=job.run_at)


async def test_fire_reminder(client, db, rb, test_engine, hooks):
    s, b = rb["space"], rb["B"]
    d, t = future()
    assert await save_title(client, b, s, [["회의 "], *remind(d, t)]) == 200
    [job] = await list_jobs(db, f"reminder:{b}:")
    await fire_all(test_engine, db, f"reminder:{b}:")
    [n] = await notes(db, rb["u1"])
    assert n["type"] == "reminder" and n["activity"]["kind"] == "reminder"
    assert n["activity"]["text"].startswith("회의 ") and n["activity"]["date_text"] == date_text({"start_date": d, "start_time": t})
    logged = (await db.execute(select(reminder_log.c.key).where(reminder_log.c.key == job.key))).scalars().all()
    assert logged == [job.key]
    # 같은 리마인더를 다시 저장해도 다시 예약하지 않는다
    assert await save_title(client, b, s, [["회의! "], *remind(d, t)]) == 200
    assert await get_job(db, job.key) is None


async def test_reminder_recipients(client, db, rb, test_engine):
    s, b, u2 = rb["space"], rb["B"], rb["u2"]
    d, t = future()
    assert await save_title(client, b, s, [["‣", [["u", u2]]], *remind(d, t)]) == 200
    await fire_all(test_engine, db, f"reminder:{b}:")
    assert len(await notes(db, u2)) == 1 and await notes(db, rb["u1"]) == []
    hidden = new_id()
    async with ServerWrite(db) as w:
        await w.save("block", {"id": hidden, "type": "text", "space_id": s, "alive": True,
                               "parent_id": rb["private"], "parent_table": "block"})
    assert await save_title(client, hidden, s, [["‣", [["u", u2]]], *remind(d, t, value=1)]) == 200
    await fire_all(test_engine, db, f"reminder:{hidden}:")
    assert len(await notes(db, u2)) == 1 and await notes(db, rb["u1"]) == []
    schema = {"title": {"name": "이름", "type": "title"}, "due": {"name": "마감", "type": "date"}}
    db_ = await create_database(client, s, rb["team_home"], schema=schema, rows=[{"title": "행"}])
    row = db_["rows"][0]
    res = await apply(client, tx(op("block", row, ["properties", "due"], "set", remind(d, t), space_id=s)))
    assert res.status_code == 200
    await fire_all(test_engine, db, f"reminder:{row}:")
    [n] = await notes(db, rb["u1"])
    assert n["activity"]["property_name"] == "마감" and "text" not in n["activity"]
