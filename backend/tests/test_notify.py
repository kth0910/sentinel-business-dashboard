import subprocess
import sys

from sqlalchemy import text as sql

from app.notifications.notify import (
    make_notification,
    my_notifications,
    notifications_by_activity,
    push_notification,
    readable,
    unread_count,
    update_notification,
)
from app.records.pages import page_id_of
from app.records.permissions import Lookup
from app.records.serverwrite import ServerWrite
from app.records.store import get_record, new_id
from tests.db_fixtures import set_fields
from tests.members_fixtures import add_now, hooks, mws  # noqa: F401


async def push(db, **fields) -> dict:
    async with ServerWrite(db) as w:
        return await push_notification(w, **fields)


def test_make_notification_shape():
    n = make_notification(user_id="u", space_id="s", type="mention", activity={"text": "x", "message": None}, now=5)
    assert set(n) == {"id", "user_id", "space_id", "type", "read", "archived", "created_time", "activity"}
    assert n["activity"] == {"text": "x"}
    assert n["read"] is False and n["created_time"] == 5


async def test_push_and_update(db, mws, hooks):
    n = await push(db, user_id=mws["u2"], space_id=mws["space"], type="mention", activity={"text": "hi"})
    saved = await get_record(db, "notification", n["id"])
    assert saved["version"] == 1
    assert len(hooks) == 1
    changes, origin = hooks[0]
    assert origin is None and [ch.record["id"] for ch in changes] == [n["id"]]
    async with ServerWrite(db) as w:
        await update_notification(w, n["id"], {"activity": {"status": "approved"}})
    saved = await get_record(db, "notification", n["id"])
    assert saved["activity"] == {"text": "hi", "status": "approved"}
    assert saved["version"] == 2
    async with ServerWrite(db) as w:
        assert await update_notification(w, "없음", {"read": True}) is None


async def test_my_notifications_and_unread(db, mws):
    await add_now(db, mws["space"], mws["u2"], "editor")
    await db.commit()
    s, u2 = mws["space"], mws["u2"]
    a = await push(db, user_id=u2, space_id=s, type="mention", now=1)
    b = await push(db, user_id=u2, space_id=s, type="mention", now=2, )
    await set_fields(db, "notification", b["id"], read=True)
    c = await push(db, user_id=u2, space_id=s, type="mention", now=3)
    await set_fields(db, "notification", c["id"], archived=True)
    d = await push(db, user_id=u2, space_id="S2", type="team_invite", now=4)
    lookup = Lookup(db)
    assert [n["id"] for n in await my_notifications(lookup, u2, s)] == [d["id"], c["id"], b["id"], a["id"]]
    assert await unread_count(lookup, u2, s) == 2
    assert await my_notifications(Lookup(db), mws["u1"], s) == []


async def test_notifications_by_activity(db, mws):
    s = mws["space"]
    a = await push(db, user_id=mws["u1"], space_id=s, type="x", activity={"request_id": "r1"})
    b = await push(db, user_id=mws["u3"], space_id=s, type="x", activity={"request_id": "r1"})
    await push(db, user_id=mws["u1"], space_id=s, type="x", activity={"request_id": "r2"})
    got = await notifications_by_activity(db, "request_id", "r1")
    assert sorted(n["id"] for n in got) == sorted([a["id"], b["id"]])


async def test_readable(db, mws):
    await add_now(db, mws["space"], mws["u2"], "editor")  # lit_user 레코드가 생긴다
    await db.commit()
    space = await get_record(db, "space", mws["space"])
    await set_fields(db, "space", mws["space"], settings={**(space.get("settings") or {}), "groups": [{"id": "g1", "name": "영업"}]})
    page = new_id()
    async with ServerWrite(db) as w:
        await w.save("block", {"id": page, "type": "page", "space_id": mws["space"], "alive": True,
                               "parent_id": mws["team_home"], "parent_table": "block"})
    rt = [
        ["‣", [["u", mws["u2"]]]], [" "], ["‣", [["u", "없는사람"]]], [" "],
        ["‣", [["g", "g1", mws["space"]]]], [" "], ["‣", [["g", "g9", mws["space"]]]], [" "], ["‣", [["p", page]]],
    ]
    lookup = Lookup(db)
    assert await readable(lookup, rt) == "@김철수 @알 수 없는 사용자 @영업 @삭제된 그룹 제목 없음"
    assert await readable(lookup, rt, 3) == "@김철"


async def test_page_id_of(db, mws):
    home = mws["team_home"]
    t1, t2, row, t3 = new_id(), new_id(), new_id(), new_id()
    async with ServerWrite(db) as w:
        for id, parent, ptable, typ in (
            (t1, home, "block", "text"), (t2, t1, "block", "text"),
            (row, "col", "collection", "page"), (t3, row, "block", "text"),
        ):
            await w.save("block", {"id": id, "type": typ, "space_id": mws["space"], "alive": True,
                                   "parent_id": parent, "parent_table": ptable})
    lookup = Lookup(db)
    assert await page_id_of(lookup, await lookup.block(t1)) == home
    assert await page_id_of(lookup, await lookup.block(t2)) == home
    assert await page_id_of(lookup, await lookup.block(t3)) == row
    assert await page_id_of(lookup, await lookup.block(home)) == home


def test_migration_creates_notification_indexes(test_database_url_env):
    from sqlalchemy import create_engine

    r = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], env=test_database_url_env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    url = test_database_url_env["DATABASE_URL"]
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            names = set(conn.execute(sql("SELECT indexname FROM pg_indexes WHERE tablename = 'records'")).scalars())
    finally:
        engine.dispose()
    assert {"ix_records_notification_user", "ix_records_follow_page"} <= names
    r = subprocess.run([sys.executable, "-m", "alembic", "downgrade", "base"], env=test_database_url_env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
