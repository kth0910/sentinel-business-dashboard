"""데이터베이스 쓰기 규칙 1: 잠금, 내용 편집 가능, 만들기 권한, 페이지 단위 규칙 변경(원본 dbaccess.ts)."""
from app.records.store import get_record, new_id
from tests.db_fixtures import add_permissions, create_database, dbws, person, set_fields, text  # noqa: F401
from tests.members_fixtures import as_user, hooks, mws  # noqa: F401
from tests.test_apply_changes import apply, op, tx

SCHEMA = {"title": {"name": "이름", "type": "title"}, "own": {"name": "담당", "type": "person"}}


async def _db(client, w, rows=2):
    return await create_database(
        client, w["space"], w["private"], schema=SCHEMA,
        rows=[{"title": f"r{i}", "props": {"own": person(w["u3"])}} for i in range(rows)],
    )


def _row(w, d, rid=None, title="새 행"):
    rid = rid or new_id()
    return rid, op("block", rid, [], "set", {
        "id": rid, "type": "page", "properties": {"title": text(title)}, "parent_id": d["collection"],
        "parent_table": "collection", "alive": True, "space_id": w["space"],
    }, space_id=w["space"])


def _sort(w, d, ids):
    return op("collection_view", d["view"], ["page_sort"], "set", ids, space_id=w["space"])


async def _apply(client, *ops):
    return await apply(client, tx(*ops))


async def test_locked_database_blocks_structure(client, db, dbws):
    w = dbws
    d = await _db(client, w)
    sp = w["space"]
    await set_fields(db, "collection_view", d["view"], page_sort=list(d["rows"]))
    res = await _apply(
        client,
        op("block", d["block"], ["format", "block_locked"], "set", True, space_id=sp),
        op("block", d["block"], ["format", "block_locked_by"], "set", w["u1"], space_id=sp),
    )
    assert res.status_code == 200, res.text
    assert (await get_record(db, "block", d["block"]))["format"]["block_locked"] is True

    # 구조 변경은 막힌다
    res = await _apply(client, op("collection_view", d["view"], ["format", "filter"], "set", {"op": "and"}, space_id=sp))
    assert res.status_code == 403, res.text
    res = await _apply(client, op("collection", d["collection"], ["schema", "np"], "set", {"name": "새", "type": "text"}, space_id=sp))
    assert res.status_code == 403, res.text
    vid = new_id()
    res = await _apply(
        client,
        op("collection_view", vid, [], "set", {
            "id": vid, "type": "table", "name": "새 보기", "format": {}, "parent_id": d["block"],
            "parent_table": "block", "alive": True, "space_id": sp, "page_sort": [],
        }, space_id=sp),
        op("block", d["block"], ["view_ids"], "listAfter", {"id": vid}, space_id=sp),
    )
    assert res.status_code == 403, res.text
    res = await _apply(client, op("block", d["block"], ["alive"], "set", False, space_id=sp))
    assert res.status_code == 403, res.text

    # 행 만들기·제목 수정은 된다
    rid, create = _row(w, d)
    res = await _apply(client, create)
    assert res.status_code == 200, res.text
    res = await _apply(client, op("block", rid, ["properties", "title"], "set", text("바꿈"), space_id=sp))
    assert res.status_code == 200, res.text
    # 새 행을 끝에 붙인 page_sort
    rid2, create2 = _row(w, d)
    res = await _apply(client, create2, _sort(w, d, [*d["rows"], rid2]))
    assert res.status_code == 200, res.text
    # 페이지 단위 규칙은 잠금과 상관없다
    rules = [{"id": "x", "property": "own", "role": "reader"}]
    res = await _apply(client, op("collection", d["collection"], [], "update", {"permission_rules": rules}, space_id=sp))
    assert res.status_code == 200, res.text

    # 잠금 해제 뒤에는 보기 수정이 된다
    res = await _apply(client, op("block", d["block"], ["format", "block_locked"], "set", False, space_id=sp))
    assert res.status_code == 200, res.text
    res = await _apply(client, op("collection_view", d["view"], ["format", "filter"], "set", {"op": "and"}, space_id=sp))
    assert res.status_code == 200, res.text


async def test_content_editor_rows_only(client, db, dbws):
    w = dbws
    d = await _db(client, w)
    sp = w["space"]
    await set_fields(db, "collection_view", d["view"], page_sort=list(d["rows"]))
    await add_permissions(db, d["block"], {"type": "user_permission", "user_id": w["u2"], "role": "content_only_editor"})
    await as_user(client, "kim@example.com")
    rid, create = _row(w, d)
    res = await _apply(client, create)
    assert res.status_code == 200, res.text
    res = await _apply(client, op("block", d["rows"][0], ["properties", "title"], "set", text("수정"), space_id=sp))
    assert res.status_code == 200, res.text
    res = await _apply(client, _sort(w, d, list(reversed(d["rows"]))))
    assert res.status_code == 200, res.text
    res = await _apply(client, op("collection_view", d["view"], ["format", "filter"], "set", {"op": "and"}, space_id=sp))
    assert res.status_code == 403, res.text
    res = await _apply(client, op("collection", d["collection"], ["schema", "np"], "set", {"name": "새", "type": "text"}, space_id=sp))
    assert res.status_code == 403, res.text
    res = await _apply(client, op("block", d["block"], ["properties", "title"], "set", text("제목"), space_id=sp))
    assert res.status_code == 403, res.text


async def test_can_create_appends_only(client, db, dbws):
    w = dbws
    d = await _db(client, w)
    sp = w["space"]
    await set_fields(db, "collection_view", d["view"], page_sort=list(d["rows"]))
    await add_permissions(db, d["block"], {
        "type": "user_permission", "user_id": w["u3"], "role": "reader", "can_create_pages_in_collection": True,
    })
    await as_user(client, "lee@example.com")
    rid, create = _row(w, d)
    res = await _apply(client, create, _sort(w, d, [*d["rows"], rid]))
    assert res.status_code == 200, res.text
    assert rid in (await get_record(db, "collection_view", d["view"]))["page_sort"]
    # 기존 행 순서 바꾸기(새 행을 함께 넣어도), 기존 행 수정은 안 된다
    before = (await get_record(db, "collection_view", d["view"]))["page_sort"]
    res = await _apply(client, _sort(w, d, list(reversed(before))))
    assert res.status_code == 403, res.text
    rid2, create2 = _row(w, d)
    res = await _apply(client, create2, _sort(w, d, [rid2, *reversed(before)]))
    assert res.status_code == 403, res.text
    res = await _apply(client, op("block", d["rows"][1], ["properties", "title"], "set", text("수정"), space_id=sp))
    assert res.status_code == 403, res.text


async def test_page_rules_need_full_access(client, db, dbws):
    w = dbws
    d = await _db(client, w)
    sp = w["space"]
    await add_permissions(db, d["block"], {"type": "user_permission", "user_id": w["u2"], "role": "read_and_write"})
    rules = [{"id": "x", "property": "own", "role": "reader"}]
    await as_user(client, "kim@example.com")
    res = await _apply(client, op("collection", d["collection"], ["permission_rules"], "set", rules, space_id=sp))
    assert res.status_code == 403, res.text
    res = await _apply(client, op("block", d["rows"][0], ["properties", "title"], "set", text("수정"), space_id=sp))
    assert res.status_code == 200, res.text
    await as_user(client, "hong@example.com")
    res = await _apply(client, op("collection", d["collection"], ["permission_rules"], "set", rules, space_id=sp))
    assert res.status_code == 200, res.text


async def test_reader_cannot_add_rows(client, db, dbws):
    w = dbws
    d = await _db(client, w)
    await add_permissions(db, d["block"], {"type": "user_permission", "user_id": w["u2"], "role": "reader"})
    await as_user(client, "kim@example.com")
    _, create = _row(w, d)
    res = await _apply(client, create)
    assert res.status_code == 403, res.text
