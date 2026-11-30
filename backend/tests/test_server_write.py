import asyncio

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.records import apply as apply_module
from app.records.seed import save
from app.records.serverwrite import ServerWrite
from app.records.store import current_lsn, get_record, new_id, now_ms


@pytest.fixture
def hooked(monkeypatch):
    calls: list[tuple] = []

    async def capture(changes, origin):
        calls.append((list(changes), origin))

    monkeypatch.setattr(apply_module, "_commit_hooks", [capture])
    return calls


@pytest.fixture
async def space_id(db):
    sid = new_id()
    await save(db, "space", {"id": sid, "name": "영업팀", "permissions": [], "created_time": now_ms()})
    await db.commit()
    return sid


async def test_server_write_saves_with_version_and_runs_hooks(db, space_id, hooked):
    async with ServerWrite(db, "c1") as w:
        space = await w.get("space", space_id)
        await w.save("space", {**space, "name": "마케팅팀"})
    saved = await get_record(db, "space", space_id)
    assert saved["name"] == "마케팅팀" and saved["version"] == 2
    assert len(hooked) == 1
    changes, origin = hooked[0]
    assert origin == "c1"
    assert [(c.table, c.record["id"], c.space_id) for c in changes] == [("space", space_id, space_id)]


async def test_server_write_rolls_back_on_error(db, space_id, hooked):
    lsn = await current_lsn(db)
    with pytest.raises(RuntimeError):
        async with ServerWrite(db) as w:
            space = await w.get("space", space_id)
            await w.save("space", {**space, "name": "바뀜"})
            raise RuntimeError("실패")
    saved = await get_record(db, "space", space_id)
    assert saved["name"] == "영업팀" and saved["version"] == 1
    assert await current_lsn(db) == lsn
    assert hooked == []


async def test_server_writes_are_serialized(db, test_engine, space_id, hooked):
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    entered = asyncio.Event()

    async def writer_a():
        async with factory() as s:
            async with ServerWrite(s) as w:
                entered.set()
                await asyncio.sleep(0.2)
                space = await w.get("space", space_id)
                await w.save("space", {**space, "name": "A"})

    async def writer_b():
        await entered.wait()
        async with factory() as s:
            async with ServerWrite(s) as w:
                space = await w.get("space", space_id)
                assert space["version"] == 2  # A가 끝난 뒤의 값을 본다
                await w.save("space", {**space, "name": "B"})

    await asyncio.gather(writer_a(), writer_b())
    saved = await get_record(db, "space", space_id)
    assert saved["name"] == "B" and saved["version"] == 3


async def test_publish_broadcasts_without_saving(db, space_id, hooked):
    rec = {"id": new_id(), "name": "홍길동", "version": 4}
    async with ServerWrite(db) as w:
        w.publish("lit_user", rec)
    assert await get_record(db, "lit_user", rec["id"]) is None
    assert len(hooked) == 1
    (change,), _ = hooked[0]
    assert change.table == "lit_user" and change.record is rec and change.record["version"] == 4
    assert change.space_id is None


async def test_save_same_record_twice_keeps_last_only(db, space_id, hooked):
    async with ServerWrite(db) as w:
        space = await w.get("space", space_id)
        await w.save("space", {**space, "name": "1"})
        space = await w.get("space", space_id)
        await w.save("space", {**space, "name": "2"})
    (change,), _ = hooked[0]
    assert change.record["name"] == "2" and change.record["version"] == 3
