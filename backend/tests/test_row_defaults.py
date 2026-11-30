"""서버가 정하는 행 값: 고유 ID 번호, 만든 사람 기본값, 지운 제한 속성 값 정리(원본 rowdefaults.ts)."""
import subprocess
import sys

import sqlalchemy as sa

from app.databases.rowdefaults import id_number, row_by_unique_id
from app.records.store import get_record, new_id
from tests.db_fixtures import add_permissions, create_database, dbws, person, text  # noqa: F401
from tests.members_fixtures import as_user, hooks, mws  # noqa: F401
from tests.test_apply_changes import apply, op, tx

SCHEMA = {
    "title": {"name": "이름", "type": "title"},
    "uid": {"name": "ID", "type": "auto_increment_id", "prefix": "TASK"},
}


async def test_migration_creates_counters(test_database_url_env):
    def run(*args):
        r = subprocess.run([sys.executable, "-m", "alembic", *args], env=test_database_url_env, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr

    run("upgrade", "head")
    engine = sa.create_engine(test_database_url_env["DATABASE_URL"])
    try:
        assert "auto_increment_counters" in sa.inspect(engine).get_table_names()
    finally:
        engine.dispose()
    run("downgrade", "base")


def test_id_number():
    assert id_number([["12"]]) == 12
    assert id_number([["TASK-12"]]) == 12
    assert id_number([["0"]]) is None
    assert id_number([["#3"]]) == 3  # 앞의 숫자 아닌 글자는 무시
    assert id_number([["1.5"]]) is None
    assert id_number([[""]]) is None
    assert id_number(None) is None
    assert id_number("12") is None
    assert id_number([["1" * 15]]) == int("1" * 15)
    assert id_number([["1" * 16]]) is None
    assert id_number([["9" * 5000]]) is None


def _row(w, d, props=None, *, rid=None, created=1, template=False):
    rid = rid or new_id()
    rec = {
        "id": rid, "type": "page", "properties": {"title": text("새 행"), **(props or {})}, "parent_id": d["collection"],
        "parent_table": "collection", "alive": True, "space_id": w["space"], "created_time": created,
    }
    if template:
        rec["is_template"] = True
    return rid, op("block", rid, [], "set", rec, space_id=w["space"])


async def _uid(db, rid):
    return ((await get_record(db, "block", rid)) or {}).get("properties", {}).get("uid")


async def _setup(client, w, schema=None, rows=()):
    return await create_database(client, w["space"], w["private"], schema=schema or SCHEMA, rows=rows)


async def test_new_rows_get_increasing_ids(client, db, dbws):
    w = dbws
    d = await _setup(client, w)
    r2, o2 = _row(w, d, {"uid": [["99"]]}, created=2)
    r1, o1 = _row(w, d, {"uid": [["99"]]}, created=1)
    res = await apply(client, tx(o2, o1))
    assert res.status_code == 200, res.text
    assert await _uid(db, r1) == [["1"]]
    assert await _uid(db, r2) == [["2"]]
    blocks = res.json()["recordMap"]["block"]
    assert blocks[r1]["value"]["value"]["properties"]["uid"] == [["1"]]
    assert blocks[r2]["value"]["value"]["properties"]["uid"] == [["2"]]
    r3, o3 = _row(w, d)
    assert (await apply(client, tx(o3))).status_code == 200
    assert await _uid(db, r3) == [["3"]]


async def test_ids_never_reused(client, db, dbws):
    w = dbws
    d = await _setup(client, w)
    rows = [_row(w, d, created=i + 1) for i in range(3)]
    assert (await apply(client, tx(*[o for _, o in rows]))).status_code == 200
    third = rows[2][0]
    assert await _uid(db, third) == [["3"]]
    res = await apply(client, tx(op("block", third, ["alive"], "set", False, space_id=w["space"])))
    assert res.status_code == 200, res.text
    r4, o4 = _row(w, d)
    assert (await apply(client, tx(o4))).status_code == 200
    assert await _uid(db, r4) == [["4"]]


async def test_existing_id_kept(client, db, dbws):
    w = dbws
    d = await _setup(client, w)
    r1, o1 = _row(w, d)
    assert (await apply(client, tx(o1))).status_code == 200
    res = await apply(client, tx(op("block", r1, ["properties", "uid"], "set", [["50"]], space_id=w["space"])))
    assert res.status_code == 200, res.text
    assert await _uid(db, r1) == [["1"]]


async def test_id_property_added_later(client, db, dbws):
    w = dbws
    d = await _setup(client, w, schema={"title": {"name": "이름", "type": "title"}})
    r1, o1 = _row(w, d, created=1)
    r2, o2 = _row(w, d, created=2)
    assert (await apply(client, tx(o1, o2))).status_code == 200
    assert await _uid(db, r1) is None
    res = await apply(client, tx(op("collection", d["collection"], ["schema", "uid"], "set",
                                    {"name": "ID", "type": "auto_increment_id"}, space_id=w["space"])))
    assert res.status_code == 200, res.text
    res = await apply(client, tx(op("block", r1, ["properties", "uid"], "set", [["7"]], space_id=w["space"])))
    assert res.status_code == 200, res.text
    assert await _uid(db, r1) == [["7"]]
    r3, o3 = _row(w, d)
    assert (await apply(client, tx(o3))).status_code == 200
    assert await _uid(db, r3) == [["8"]]


async def test_template_rows_have_no_id(client, db, dbws):
    w = dbws
    d = await _setup(client, w)
    rt, ot = _row(w, d, {"uid": [["5"]]}, template=True)
    assert (await apply(client, tx(ot))).status_code == 200
    assert "uid" not in (await get_record(db, "block", rt))["properties"]
    r1, o1 = _row(w, d)
    assert (await apply(client, tx(o1))).status_code == 200
    assert await _uid(db, r1) == [["1"]]


async def test_person_default_created_by(client, db, dbws):
    w = dbws
    schema = {"title": {"name": "이름", "type": "title"}, "asg": {"name": "담당", "type": "person", "default": "created_by"}}
    d = await _setup(client, w, schema=schema)
    await add_permissions(db, d["block"], {"type": "user_permission", "user_id": w["u2"], "role": "read_and_write"})
    await as_user(client, "kim@example.com")
    r1, o1 = _row(w, d)
    res = await apply(client, tx(o1))
    assert res.status_code == 200, res.text
    assert (await get_record(db, "block", r1))["properties"]["asg"] == [["‣", [["u", w["u2"]]]]]
    r2, o2 = _row(w, d, {"asg": person(w["u3"])})
    assert (await apply(client, tx(o2))).status_code == 200
    assert (await get_record(db, "block", r2))["properties"]["asg"] == [["‣", [["u", w["u3"]]]]]


async def test_removed_restricted_property_values_purged(client, db, dbws, hooks):
    w, sp = dbws, dbws["space"]
    schema = {
        "title": {"name": "이름", "type": "title"},
        "pay": {"name": "급여", "type": "number", "property_permissions": {"default_access": "reader"}},
        "open": {"name": "공개", "type": "text"},
    }
    d = await _setup(client, w, schema=schema, rows=[
        {"title": "a", "props": {"pay": text("1"), "open": text("o")}},
        {"title": "b", "props": {"pay": text("2"), "open": text("o")}},
    ])
    # 규칙 없는 속성을 지우면 값은 행에 남는다
    no_open = {k: v for k, v in schema.items() if k != "open"}
    res = await apply(client, tx(op("collection", d["collection"], ["schema"], "set", no_open, space_id=sp)))
    assert res.status_code == 200, res.text
    for rid in d["rows"]:
        assert (await get_record(db, "block", rid))["properties"].get("open") == text("o")
    hooks.clear()
    res = await apply(client, tx(op("collection", d["collection"], ["schema"], "set", {"title": schema["title"]}, space_id=sp)))
    assert res.status_code == 200, res.text
    for rid in d["rows"]:
        assert "pay" not in (await get_record(db, "block", rid))["properties"]
    broadcast = {c.record["id"] for changes, _ in hooks for c in changes}
    assert set(d["rows"]) <= broadcast


async def test_row_by_unique_id(client, db, dbws):
    w = dbws
    d = await _setup(client, w)
    rows = [_row(w, d, created=i + 1) for i in range(2)]
    assert (await apply(client, tx(*[o for _, o in rows]))).status_code == 200
    found = await row_by_unique_id(db, d["collection"], "uid", 2)
    assert found is not None and found["id"] == rows[1][0]
    assert await row_by_unique_id(db, d["collection"], "uid", 9) is None


async def test_huge_stored_ids_are_ignored(client, db, dbws):
    from tests.db_fixtures import set_fields
    w = dbws
    d = await _setup(client, w)
    r1, o1 = _row(w, d, created=1)
    r2, o2 = _row(w, d, created=2)
    assert (await apply(client, tx(o1, o2))).status_code == 200
    for rid, v in ((r1, [["9" * 20]]), (r2, [["9" * 5000]])):
        rec = await get_record(db, "block", rid)
        await set_fields(db, "block", rid, properties={**rec["properties"], "uid": v})
    r3, o3 = _row(w, d)
    res = await apply(client, tx(o3))
    assert res.status_code == 200, res.text
    assert await _uid(db, r3) == [["3"]]


async def test_cleared_id_is_restored(client, db, dbws):
    w = dbws
    d = await _setup(client, w)
    r1, o1 = _row(w, d)
    assert (await apply(client, tx(o1))).status_code == 200
    res = await apply(client, tx(op("block", r1, ["properties", "uid"], "set", None, space_id=w["space"])))
    assert res.status_code == 200, res.text
    assert await _uid(db, r1) == [["1"]]
