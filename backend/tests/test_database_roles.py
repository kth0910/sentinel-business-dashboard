from app.records.permissions import Lookup, effective_role, record_role
from app.records.seed import save
from app.records.store import get_record
from tests.db_fixtures import add_permissions, create_database, dbws, person, set_fields, text  # noqa: F401
from tests.members_fixtures import as_user, call, hooks, mws  # noqa: F401

SCHEMA = {"title": {"name": "이름", "type": "title"}, "own": {"name": "담당", "type": "person"}}


async def _db(client, ws, **kw):
    """u1이 개인 페이지 아래에 만든 데이터베이스. 행 r1(담당 u3)·r2(담당 없음)."""
    d = await create_database(
        client, ws["space"], ws["private"], schema=SCHEMA,
        rows=[{"title": "r1", "props": {"own": person(ws["u3"])}}, {"title": "r2", "props": {"own": []}}], **kw,
    )
    d["r1"], d["r2"] = d["rows"]
    return d


async def _role(db, block_id, uid):
    return await effective_role(Lookup(db), block_id, uid)


async def _col_role(db, col_id, uid):
    lk = Lookup(db)
    return await record_role(lk, "collection", await lk.collection(col_id), uid)


async def test_content_editor_edits_rows(client, db, dbws):
    d = await _db(client, dbws)
    t = "text-in-r1"
    await save(db, "block", {"id": t, "type": "text", "alive": True, "space_id": dbws["space"],
                             "parent_id": d["r1"], "parent_table": "block", "properties": {"title": text("x")}})
    await db.commit()
    await add_permissions(db, d["block"], {"type": "user_permission", "user_id": dbws["u2"], "role": "content_only_editor"})
    assert await _role(db, d["block"], dbws["u2"]) == "content_only_editor"
    assert await _role(db, d["r1"], dbws["u2"]) == "read_and_write"
    assert await _role(db, t, dbws["u2"]) == "read_and_write"


async def test_page_rule_gives_row_access_only(client, db, dbws):
    d = await _db(client, dbws)
    await set_fields(db, "collection", d["collection"],
                     permission_rules=[{"id": "x", "property": "own", "role": "read_and_write"}])
    u3 = dbws["u3"]
    assert await _role(db, d["r1"], u3) == "read_and_write"
    assert await _role(db, d["r2"], u3) == "none"
    assert await _role(db, d["block"], u3) == "none"
    assert await _col_role(db, d["collection"], u3) == "reader"
    await set_fields(db, "collection", d["collection"], permission_rules=[])
    assert await _role(db, d["r1"], u3) == "none"
    assert await _col_role(db, d["collection"], u3) == "none"
    # 스키마에 없는 속성을 가리키는 규칙은 아무 권한도 주지 않는다
    await set_fields(db, "collection", d["collection"],
                     permission_rules=[{"id": "y", "property": "gone", "role": "read_and_write"}])
    assert await _role(db, d["r1"], u3) == "none"
    assert await _col_role(db, d["collection"], u3) == "none"


async def test_page_rule_role_is_widest(client, db, dbws):
    schema = {**SCHEMA, "cb": {"name": "만든 사람", "type": "created_by"}}
    d = await create_database(client, dbws["space"], dbws["private"], schema=schema,
                              rows=[{"title": "r1", "props": {"own": person(dbws["u3"])}}])
    await set_fields(db, "block", d["rows"][0], created_by_id=dbws["u3"])
    await set_fields(db, "collection", d["collection"], permission_rules=[
        {"id": "a", "property": "own", "role": "reader"}, {"id": "b", "property": "cb", "role": "comment_only"},
    ])
    assert await _role(db, d["rows"][0], dbws["u3"]) == "comment_only"


async def test_can_only_create_sees_database_not_rows(client, db, dbws):
    d = await _db(client, dbws)
    await add_permissions(db, d["block"], {
        "type": "user_permission", "user_id": dbws["u3"], "role": "none", "can_create_pages_in_collection": True,
    })
    assert await _role(db, d["block"], dbws["u3"]) == "reader"
    assert await _role(db, d["r1"], dbws["u3"]) == "none"


async def test_shared_row_makes_collection_readable(client, db, dbws):
    d = await _db(client, dbws)
    await add_permissions(db, d["r2"], {"type": "user_permission", "user_id": dbws["u3"], "role": "reader"})
    assert await _col_role(db, d["collection"], dbws["u3"]) == "reader"
    assert await _role(db, d["r1"], dbws["u3"]) == "none"
    assert await _role(db, d["r2"], dbws["u3"]) == "reader"


async def test_load_page_of_rule_row(client, db, dbws):
    d = await _db(client, dbws)
    await set_fields(db, "collection", d["collection"],
                     permission_rules=[{"id": "x", "property": "own", "role": "read_and_write"}])
    await as_user(client, "lee@example.com")
    rm = (await call(client, "loadPage", {"pageId": d["r1"]})).json()["recordMap"]
    assert d["r1"] in rm["block"]
    assert d["r2"] not in rm["block"] and d["block"] not in rm["block"]
    assert rm["collection"][d["collection"]]["value"]["role"] == "reader"
    rm = (await call(client, "loadPage", {"pageId": dbws["private"]})).json()["recordMap"]
    assert not rm.get("block")


async def test_page_rules_need_full_access(client, db, dbws):
    from tests.test_apply_changes import apply, op, tx

    d = await _db(client, dbws)
    await add_permissions(db, d["block"], {"type": "user_permission", "user_id": dbws["u2"], "role": "read_and_write"})
    rules = [{"id": "x", "property": "own", "role": "editor"}]
    await as_user(client, "kim@example.com")
    for o in (
        op("collection", d["collection"], ["permission_rules"], "set", rules, space_id=dbws["space"]),
        op("collection", d["collection"], [], "update", {"permission_rules": rules}, space_id=dbws["space"]),
    ):
        res = await apply(client, tx(o))
        assert res.status_code == 403, res.text
        assert not (await get_record(db, "collection", d["collection"])).get("permission_rules")
    # 다른 필드는 read_and_write도 바꿀 수 있다
    res = await apply(client, tx(op("collection", d["collection"], ["name"], "set", [["새 이름"]], space_id=dbws["space"])))
    assert res.status_code == 200, res.text
    await add_permissions(db, d["block"], {"type": "user_permission", "user_id": dbws["u2"], "role": "editor"})
    res = await apply(client, tx(op("collection", d["collection"], ["permission_rules"], "set", rules, space_id=dbws["space"])))
    assert res.status_code == 200, res.text
    assert (await get_record(db, "collection", d["collection"]))["permission_rules"] == rules


async def test_page_rule_role_capped_at_editor(client, db, dbws):
    d = await _db(client, dbws)
    await set_fields(db, "collection", d["collection"],
                     permission_rules=[{"id": "x", "property": "own", "role": "owner"}])
    assert await _role(db, d["r1"], dbws["u3"]) == "editor"
