from sqlalchemy.ext.asyncio import async_sessionmaker

import app.realtime.access
from app.records.permissions import Lookup, record_role
from app.records.seed import save
from tests.db_fixtures import add_permissions, create_database, dbws, person, set_fields, text  # noqa: F401
from tests.members_fixtures import as_user, call, hooks, mws  # noqa: F401

SCHEMA = {
    "title": {"name": "이름", "type": "title"},
    "pay": {"name": "급여", "type": "number", "property_permissions": {"default_access": "none"}},
    "note": {"name": "메모", "type": "text", "property_permissions": {"default_access": "schema_only"}},
    "open": {"name": "공개", "type": "text"},
    "own": {"name": "담당", "type": "person"},
}


def _props(u):
    return {"pay": text("100"), "note": text("n"), "open": text("o"), "own": person(u)}


async def _db(client, db, ws, share_u2="reader"):
    d = await create_database(
        client, ws["space"], ws["private"], schema=SCHEMA,
        rows=[{"title": "r1", "props": _props(ws["u2"])}, {"title": "r2", "props": _props(ws["u3"])}],
    )
    d["r1"], d["r2"] = d["rows"]
    if share_u2:
        await add_permissions(db, d["block"], {"type": "user_permission", "user_id": ws["u2"], "role": share_u2})
    return d


async def _load(client, page_id):
    return (await call(client, "loadPage", {"pageId": page_id})).json()["recordMap"]


def _row_keys(rm, rid):
    return set(rm["block"][rid]["value"]["value"]["properties"])


async def test_load_page_hides_no_access_values(client, db, dbws):
    d = await _db(client, db, dbws)
    await as_user(client, "kim@example.com")
    rm = await _load(client, d["block"])
    for rid in d["rows"]:
        assert _row_keys(rm, rid) == {"title", "open", "own"}
    schema = rm["collection"][d["collection"]]["value"]["value"]["schema"]
    assert "pay" not in schema and "note" in schema
    await as_user(client, "hong@example.com")
    rm = await _load(client, d["block"])
    for rid in d["rows"]:
        assert _row_keys(rm, rid) == {"title", "pay", "note", "open", "own"}
    assert "pay" in rm["collection"][d["collection"]]["value"]["value"]["schema"]


async def test_property_override_for_person(client, db, dbws):
    d = await _db(client, db, dbws)
    schema = {**SCHEMA, "pay": {**SCHEMA["pay"], "property_permissions": {
        "default_access": "none", "overrides": [{"type": "user_permission", "user_id": dbws["u2"], "role": "reader"}]}}}
    await set_fields(db, "collection", d["collection"], schema=schema)
    await as_user(client, "kim@example.com")
    rm = await _load(client, d["block"])
    for rid in d["rows"]:
        assert "pay" in _row_keys(rm, rid)


async def test_dynamic_override_per_row(client, db, dbws):
    d = await _db(client, db, dbws)
    rule = {"type": "collection_property_permission", "property_info": {"property_id": "own", "type": "person"}, "role": "reader"}
    schema = {**SCHEMA, "pay": {**SCHEMA["pay"], "property_permissions": {"default_access": "schema_only", "overrides": [rule]}}}
    await set_fields(db, "collection", d["collection"], schema=schema)
    await as_user(client, "kim@example.com")
    rm = await _load(client, d["block"])
    assert "pay" in _row_keys(rm, d["r1"])
    assert "pay" not in _row_keys(rm, d["r2"])


async def test_orphan_values_dropped(client, db, dbws):
    d = await _db(client, db, dbws)
    from app.records.store import get_record

    rec = await get_record(db, "block", d["r1"])
    await set_fields(db, "block", d["r1"], properties={**rec["properties"], "ghost": text("g")})
    rm = await _load(client, d["block"])
    assert "ghost" not in _row_keys(rm, d["r1"])
    # 규칙 있는 속성이 없는 데이터베이스(가리기 없는 경로)
    plain = await create_database(client, dbws["space"], dbws["private"],
                                  rows=[{"title": "p", "props": {}}])
    prow = await get_record(db, "block", plain["rows"][0])
    await set_fields(db, "block", plain["rows"][0], properties={**prow["properties"], "ghost": text("g")})
    rm = await _load(client, plain["block"])
    assert _row_keys(rm, plain["rows"][0]) == {"title"}


async def test_realtime_view_redacts(client, db, dbws, monkeypatch, test_engine):
    monkeypatch.setattr(app.realtime.access, "SessionLocal", async_sessionmaker(test_engine, expire_on_commit=False))
    d = await _db(client, db, dbws)
    from app.records.store import get_record

    row = await get_record(db, "block", d["r1"])
    col = await get_record(db, "collection", d["collection"])
    acc = app.realtime.access.DbAccess()
    out = await acc.view("block", row, dbws["u2"])
    assert "pay" not in out["properties"] and "open" in out["properties"]
    assert "pay" in row["properties"]  # 받은 객체는 바뀌지 않는다
    out = await acc.view("collection", col, dbws["u2"])
    assert "pay" not in out["schema"] and "pay" in col["schema"]
    assert await acc.view("block", row, dbws["u1"]) is row
    assert await acc.view("collection", col, dbws["u1"]) is col


async def test_property_thread_hidden(client, db, dbws):
    d = await _db(client, db, dbws)
    sp = dbws["space"]
    for did, cid, pid in (("d-pay", "c-pay", "pay"), ("d-open", "c-open", "open")):
        await save(db, "discussion", {"id": did, "parent_id": d["r1"], "parent_table": "block", "alive": True,
                                      "space_id": sp, "property_id": pid, "comments": [cid]})
        await save(db, "comment", {"id": cid, "parent_id": did, "parent_table": "discussion", "alive": True,
                                   "space_id": sp, "text": text("c")})
    await db.commit()
    await set_fields(db, "block", d["r1"], discussions=["d-pay", "d-open"])
    await as_user(client, "kim@example.com")
    rm = await _load(client, d["r1"])
    assert "d-pay" not in rm.get("discussion", {}) and "c-pay" not in rm.get("comment", {})
    assert "d-open" in rm["discussion"] and "c-open" in rm["comment"]
    lk = Lookup(db)
    assert await record_role(lk, "discussion", await lk.get("discussion", "d-pay"), dbws["u2"]) == "none"
    assert await record_role(lk, "comment", await lk.get("comment", "c-pay"), dbws["u2"]) == "none"
    assert await record_role(lk, "discussion", await lk.get("discussion", "d-open"), dbws["u2"]) != "none"
    await as_user(client, "hong@example.com")
    rm = await _load(client, d["r1"])
    assert "d-pay" in rm["discussion"] and "c-pay" in rm["comment"]
