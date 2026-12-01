"""블록·데이터베이스 복제(원본 dbcopy.ts TreeCopier·onBeforePersist, handlers.ts duplicateBlock, move.ts duplicateDatabase)."""
from app.databases import copy as copy_module
from app.databases.subitems import encode_relation
from app.records.seed import space_view_of
from app.records.store import children_of, current_lsn, get_record, new_id, now_ms
from tests.db_fixtures import add_permissions, create_database, dbws, set_fields, text  # noqa: F401
from tests.members_fixtures import as_user, call, hooks, mws  # noqa: F401
from tests.test_apply_changes import apply, op, title_of, tx


async def _page(client, space_id, parent_id, title="P", *, blocks=0, under=None):
    """`parent_id` 블록 아래(content 끝)에 하위 페이지와 본문 텍스트 블록 `blocks`개를 만든다. (페이지 ID, [본문 ID…])"""
    pid = new_id()
    kids = [new_id() for _ in range(blocks)]
    ops = [
        op("block", pid, [], "set", {
            "id": pid, "type": "page", "properties": {"title": text(title)}, "parent_id": parent_id,
            "parent_table": "block", "alive": True, "space_id": space_id,
        }, space_id=space_id),
        op("block", parent_id, ["content"], "listAfter", {"id": pid, **({"after": under} if under else {})}, space_id=space_id),
    ]
    for i, k in enumerate(kids):
        ops.append(op("block", k, [], "set", {
            "id": k, "type": "text", "properties": {"title": text(f"본문 {i}")}, "parent_id": pid,
            "parent_table": "block", "alive": True, "space_id": space_id,
        }, space_id=space_id))
        ops.append(op("block", pid, ["content"], "listAfter", {"id": k}, space_id=space_id))
    res = await apply(client, tx(*ops))
    assert res.status_code == 200, res.text
    return pid, kids


async def _rows_under(db, collection_id):
    return [b for b in await children_of(db, "block", collection_id) if b.get("parent_table") == "collection" and b.get("alive")]


def _rel_ids(value):
    return [x[1][0][1] for x in value or [] if x[0] == "‣"]


async def test_duplicate_page(client, db, dbws):
    w = dbws
    p, kids = await _page(client, w["space"], w["team_home"], "P", blocks=2)
    await set_fields(db, "block", p, discussions=[new_id()])
    await add_permissions(db, p, {"type": "user_permission", "user_id": w["u2"], "role": "reader"})
    res = await call(client, "duplicateBlock", {"blockId": p})
    assert res.status_code == 200, res.text
    nid = res.json()["blockId"]
    assert nid != p
    new = await get_record(db, "block", nid)
    assert title_of(new) == "P (1)"
    assert new["copied_from"] == p and new["parent_id"] == w["team_home"]
    home = (await get_record(db, "block", w["team_home"]))["content"]
    assert home[home.index(p) + 1] == nid
    assert len(new["content"]) == 2 and not set(new["content"]) & set(kids)
    for cid, src in zip(new["content"], kids):
        c = await get_record(db, "block", cid)
        assert c["parent_id"] == nid and c["copied_from"] == src
    assert "discussions" not in new and "permissions" not in new


async def test_duplicate_private_page(client, db, dbws):
    w = dbws
    res = await call(client, "duplicateBlock", {"blockId": w["private"]})
    assert res.status_code == 200, res.text
    nid = res.json()["blockId"]
    new = await get_record(db, "block", nid)
    assert new["parent_table"] == "space"
    assert new["permissions"] == (await get_record(db, "block", w["private"]))["permissions"]
    sv = await space_view_of(db, w["u1"], w["space"])
    pages = sv["private_pages"]
    assert pages[pages.index(w["private"]) + 1] == nid
    space = await get_record(db, "space", w["space"])
    assert nid not in (space.get("pages") or [])


async def _database_page(client, db, w):
    """팀 홈 아래 데이터베이스 페이지: 행 둘(A → B 관계 rel), 템플릿 하나, page_sort [B, A], 바깥 데이터베이스 E와 양방향 관계 ext."""
    e = await create_database(client, w["space"], w["team_home"], rows=[{"title": "E1"}])
    d = await create_database(client, w["space"], w["team_home"], full_page=True,
                              rows=[{"title": "A"}, {"title": "B"}, {"title": "T", "template": True}])
    col, ecol = d["collection"], e["collection"]
    a, b, tpl = d["rows"]
    await set_fields(db, "collection", col, name=[["업무"]], template_pages=[tpl], schema={
        "title": {"name": "이름", "type": "title"},
        "rel": {"name": "관계", "type": "relation", "collection_id": col, "version": "v2"},
        "ext": {"name": "바깥", "type": "relation", "collection_id": ecol, "property": "back", "version": "v2"},
    })
    e_schema = {
        "title": {"name": "이름", "type": "title"},
        "back": {"name": "업무", "type": "relation", "collection_id": col, "property": "ext", "version": "v2"},
    }
    await set_fields(db, "collection", ecol, schema=e_schema)
    ra = await get_record(db, "block", a)
    await set_fields(db, "block", a, properties={**ra["properties"], "rel": encode_relation([b], w["space"]),
                                                 "ext": encode_relation([e["rows"][0]], w["space"])})
    await set_fields(db, "collection_view", d["view"], page_sort=[b, a])
    return d, e, e_schema


async def test_duplicate_database_page(client, db, dbws):
    w = dbws
    d, e, e_schema = await _database_page(client, db, w)
    a, b, tpl = d["rows"]
    res = await call(client, "duplicateBlock", {"blockId": d["block"]})
    assert res.status_code == 200, res.text
    nid = res.json()["blockId"]
    new = await get_record(db, "block", nid)
    assert new["type"] == "collection_view_page"
    ncol_id = new["collection_id"]
    assert ncol_id != d["collection"]
    ncol = await get_record(db, "collection", ncol_id)
    assert ncol["parent_id"] == nid and ncol["copied_from"] == d["collection"]
    assert len(new["view_ids"]) == 1 and new["view_ids"][0] != d["view"]
    nview = await get_record(db, "collection_view", new["view_ids"][0])
    assert nview["parent_id"] == nid
    assert nview["format"]["collection_pointer"]["id"] == ncol_id
    rows = await _rows_under(db, ncol_id)
    plain = {title_of(r): r for r in rows if not r.get("is_template")}
    assert set(plain) == {"A", "B"}
    na, nb = plain["A"], plain["B"]
    assert {na["id"], nb["id"]}.isdisjoint({a, b})
    assert _rel_ids(na["properties"]["rel"]) == [nb["id"]]
    assert _rel_ids(na["properties"]["ext"]) == [e["rows"][0]]
    assert nview["page_sort"] == [nb["id"], na["id"]]
    templates = [r for r in rows if r.get("is_template")]
    assert len(templates) == 1 and templates[0]["id"] != tpl
    assert ncol["template_pages"] == [templates[0]["id"]]
    assert "property" not in ncol["schema"]["ext"]
    assert ncol["schema"]["ext"]["collection_id"] == e["collection"]
    assert ncol["schema"]["rel"]["collection_id"] == ncol_id
    assert (await get_record(db, "collection", e["collection"]))["schema"] == e_schema
    # 원본은 그대로
    assert len([r for r in await _rows_under(db, d["collection"]) if not r.get("is_template")]) == 2


async def test_duplicate_keeps_linked_view_order(client, db, dbws):
    """바깥 데이터베이스를 가리키는 연결 보기의 직접 정렬은 복사본에서도 그대로(복사된 데이터 소스의 보기만 거른다)."""
    w = dbws
    src = await create_database(client, w["space"], w["team_home"], rows=[{"title": "A"}, {"title": "B"}])
    a, b = src["rows"]
    holder, _ = await _page(client, w["space"], w["team_home"], "연결")
    lb, lv = new_id(), new_id()
    pointer = {"id": src["collection"], "table": "collection", "spaceId": w["space"]}
    res = await apply(client, tx(
        op("block", lb, [], "set", {
            "id": lb, "type": "collection_view", "properties": {}, "format": {"collection_pointer": pointer},
            "collection_id": src["collection"], "view_ids": [lv], "parent_id": holder, "parent_table": "block",
            "alive": True, "space_id": w["space"],
        }, space_id=w["space"]),
        op("collection_view", lv, [], "set", {
            "id": lv, "type": "table", "name": "연결", "format": {"collection_pointer": pointer}, "page_sort": [b, a],
            "parent_id": lb, "parent_table": "block", "alive": True, "space_id": w["space"],
        }, space_id=w["space"]),
        op("block", holder, ["content"], "listAfter", {"id": lb}, space_id=w["space"]),
    ))
    assert res.status_code == 200, res.text
    res = await call(client, "duplicateBlock", {"blockId": holder})
    assert res.status_code == 200, res.text
    new = await get_record(db, "block", res.json()["blockId"])
    nlinked = await get_record(db, "block", new["content"][0])
    assert nlinked["copied_from"] == lb and nlinked["collection_id"] == src["collection"]
    nview = await get_record(db, "collection_view", nlinked["view_ids"][0])
    assert nview["id"] != lv and nview["page_sort"] == [b, a]


async def test_duplicate_template_into_collection(client, db, dbws):
    w = dbws
    d = await create_database(client, w["space"], w["private"], rows=[{"title": "T", "template": True}])
    tpl = d["rows"][0]
    res = await call(client, "duplicateBlock", {"blockId": tpl, "parentId": d["collection"], "parentTable": "collection"})
    assert res.status_code == 200, res.text
    new = await get_record(db, "block", res.json()["blockId"])
    assert new["parent_table"] == "collection" and new["parent_id"] == d["collection"]
    assert new["is_template"] is True
    assert new["copied_from"] == tpl


async def test_duplicate_database_rpc(client, db, dbws):
    w = dbws
    d, _, _ = await _database_page(client, db, w)
    res = await call(client, "duplicateDatabase", {"blockId": d["block"], "withContent": False})
    assert res.status_code == 200, res.text
    out = res.json()
    nid = out["blockId"]
    assert nid in out["recordMap"]["block"]
    new = await get_record(db, "block", nid)
    ncol = await get_record(db, "collection", new["collection_id"])
    assert ncol["name"] == [["업무 (1)"]]
    rows = await _rows_under(db, ncol["id"])
    assert [r for r in rows if not r.get("is_template")] == []
    assert len([r for r in rows if r.get("is_template")]) == 1
    home = (await get_record(db, "block", w["team_home"]))["content"]
    assert home[home.index(d["block"]) + 1] == nid

    res = await call(client, "duplicateDatabase", {"blockId": d["block"]})
    assert res.status_code == 200, res.text
    new = await get_record(db, "block", res.json()["blockId"])
    rows = await _rows_under(db, new["collection_id"])
    assert len([r for r in rows if not r.get("is_template")]) == 2

    text_block, _ = await _page(client, w["space"], w["team_home"], "글")
    await set_fields(db, "block", text_block, type="text")
    res = await call(client, "duplicateDatabase", {"blockId": text_block})
    assert res.status_code == 400 and "데이터베이스가 아닙니다." in res.text

    hidden = await create_database(client, w["space"], w["private"])
    readonly, _ = await _page(client, w["space"], w["private"], "읽기 전용")
    await add_permissions(db, readonly, {"type": "user_permission", "user_id": w["u2"], "role": "reader"})
    inner = await create_database(client, w["space"], readonly)
    await as_user(client, "kim@example.com")
    res = await call(client, "duplicateDatabase", {"blockId": hidden["block"]})
    assert res.status_code == 404 and "데이터베이스를 찾을 수 없습니다." in res.text
    res = await call(client, "duplicateDatabase", {"blockId": inner["block"]})
    assert res.status_code == 403 and "여기에는 페이지를 추가할 수 없습니다." in res.text
    res = await call(client, "duplicateBlock", {"blockId": hidden["block"]})
    assert res.status_code == 404 and "페이지를 찾을 수 없습니다." in res.text


async def test_copy_leaves_hidden_values_and_rows(client, db, dbws):
    w = dbws
    schema = {
        "title": {"name": "이름", "type": "title"},
        "pay": {"name": "급여", "type": "number", "property_permissions": {"default_access": "none"}},
    }
    holder, _ = await _page(client, w["space"], w["private"], "보관")
    d = await create_database(client, w["space"], holder, schema=schema, rows=[
        {"title": "A", "props": {"pay": text("5")}}, {"title": "막힘", "props": {"pay": text("9")}},
    ])
    await add_permissions(db, holder, {"type": "user_permission", "user_id": w["u2"], "role": "read_and_write"})
    await set_fields(db, "block", d["rows"][1], permissions_unlinked=True,
                     permissions=[{"type": "user_permission", "user_id": w["u1"], "role": "editor"}])
    await as_user(client, "kim@example.com")
    res = await call(client, "duplicateBlock", {"blockId": holder, "parentId": w["team_home"], "parentTable": "block"})
    assert res.status_code == 200, res.text
    new = await get_record(db, "block", res.json()["blockId"])
    db_copy = await get_record(db, "block", new["content"][0])
    ncol = await get_record(db, "collection", db_copy["collection_id"])
    assert ncol["copied_from"] == d["collection"]
    assert "pay" not in ncol["schema"]
    rows = await _rows_under(db, ncol["id"])
    assert [title_of(r) for r in rows] == ["A"]
    assert "pay" not in rows[0]["properties"]


async def _client_duplicate(client, w, src, mode, schema=None):
    nb, nc, nv = new_id(), new_id(), new_id()
    pointer = {"id": nc, "table": "collection", "spaceId": w["space"]}
    res = await apply(client, tx(
        op("block", nb, [], "set", {
            "id": nb, "type": "collection_view", "properties": {}, "parent_id": w["private"], "parent_table": "block",
            "alive": True, "space_id": w["space"], "collection_id": nc, "view_ids": [nv], "copied_from": src["block"],
            "format": {"collection_pointer": pointer},
        }, space_id=w["space"]),
        op("collection", nc, [], "set", {
            "id": nc, "name": [["업무"]], "schema": schema or {"title": {"name": "이름", "type": "title"}}, "parent_id": nb,
            "parent_table": "block", "alive": True, "space_id": w["space"], "template_pages": [],
            "copied_from": src["collection"], "nc_copy": mode,
        }, space_id=w["space"]),
        op("collection_view", nv, [], "set", {
            "id": nv, "type": "table", "name": "표", "format": {"collection_pointer": pointer}, "parent_id": nb,
            "parent_table": "block", "alive": True, "space_id": w["space"], "page_sort": [src["rows"][1], src["rows"][0]],
        }, space_id=w["space"]),
        op("block", w["private"], ["content"], "listAfter", {"id": nb, "after": src["block"]}, space_id=w["space"]),
    ))
    return res, nc, nv


async def test_client_duplicate_fills_rows(client, db, dbws):
    w = dbws
    src = await create_database(client, w["space"], w["private"],
                                rows=[{"title": "A"}, {"title": "B"}, {"title": "T", "template": True}])
    await set_fields(db, "collection", src["collection"], template_pages=[src["rows"][2]])
    res, nc, nv = await _client_duplicate(client, w, src, "with_content")
    assert res.status_code == 200, res.text
    col = await get_record(db, "collection", nc)
    assert "nc_copy" not in col
    rows = await _rows_under(db, nc)
    plain = {title_of(r): r["id"] for r in rows if not r.get("is_template")}
    assert set(plain) == {"A", "B"} and not set(plain.values()) & set(src["rows"])
    tpls = [r["id"] for r in rows if r.get("is_template")]
    assert len(tpls) == 1 and col["template_pages"] == tpls
    assert (await get_record(db, "collection_view", nv))["page_sort"] == [plain["B"], plain["A"]]
    # 레코드 맵에도 nc_copy가 없다
    assert "nc_copy" not in res.json()["recordMap"]["collection"][nc]["value"]["value"]

    res, nc, nv = await _client_duplicate(client, w, src, "without_content")
    assert res.status_code == 200, res.text
    rows = await _rows_under(db, nc)
    assert [r for r in rows if not r.get("is_template")] == []
    assert len(rows) == 1
    assert (await get_record(db, "collection", nc))["template_pages"] == [rows[0]["id"]]
    assert (await get_record(db, "collection_view", nv))["page_sort"] == []


async def test_client_duplicate_too_large(client, db, dbws, monkeypatch):
    w = dbws
    src = await create_database(client, w["space"], w["private"], rows=[{"title": "A"}, {"title": "B"}])
    monkeypatch.setattr(copy_module, "MAX_COPY_BLOCKS", 1)
    before = await current_lsn(db)
    res, nc, _ = await _client_duplicate(client, w, src, "with_content")
    assert res.status_code == 413 and "너무 커서 복제할 수 없습니다." in res.text
    assert await current_lsn(db) == before
    assert await get_record(db, "collection", nc) is None


async def test_duplicate_too_large(client, db, dbws, monkeypatch):
    w = dbws
    p, _ = await _page(client, w["space"], w["team_home"], "큰 페이지", blocks=4)
    monkeypatch.setattr(copy_module, "MAX_COPY_BLOCKS", 3)
    before = await current_lsn(db)
    res = await call(client, "duplicateBlock", {"blockId": p})
    assert res.status_code == 413 and "너무 커서 복제할 수 없습니다." in res.text
    assert await current_lsn(db) == before


async def test_duplicate_broadcasts_without_origin(client, db, dbws, hooks):
    w = dbws
    p, _ = await _page(client, w["space"], w["team_home"], "P", blocks=1)
    hooks.clear()
    res = await call(client, "duplicateBlock", {"blockId": p}, headers={"x-lit-client-id": "tab-1"})
    assert res.status_code == 200, res.text
    assert hooks and all(origin is None for _, origin in hooks)
    nid = res.json()["blockId"]
    assert any(ch.record["id"] == nid for changes, _ in hooks for ch in changes)


async def test_copied_rows_get_new_unique_ids(client, db, dbws):
    """행 복사가 행 기본값보다 먼저라서 화면 복제로 복사된 행도 새 데이터 소스의 고유 ID 번호를 받는다."""
    w = dbws
    schema = {"title": {"name": "이름", "type": "title"}, "num": {"name": "번호", "type": "auto_increment_id"}}
    src = await create_database(client, w["space"], w["private"], schema=schema, rows=[{"title": "A"}, {"title": "B"}])
    for rid, n in zip(src["rows"], ("5", "6")):
        r = await get_record(db, "block", rid)
        await set_fields(db, "block", rid, properties={**r["properties"], "num": [[n]]})
    res, nc, _ = await _client_duplicate(client, w, src, "with_content", schema)
    assert res.status_code == 200, res.text
    rows = await _rows_under(db, nc)
    assert sorted(r["properties"]["num"][0][0] for r in rows) == ["1", "2"]


async def test_duplicate_row_out_of_database_leaves_hidden_values(client, db, dbws):
    """행을 데이터베이스 밖(페이지·팀 아래)으로 복제해도 볼 수 없는 속성의 값은 따라가지 않는다."""
    w = dbws
    schema = {
        "title": {"name": "이름", "type": "title"},
        "pay": {"name": "급여", "type": "number", "property_permissions": {"default_access": "none"}},
        "note": {"name": "메모", "type": "text"},
    }
    d = await create_database(client, w["space"], w["private"], schema=schema,
                              rows=[{"title": "A", "props": {"pay": text("5"), "note": text("보임")}}])
    await add_permissions(db, d["block"], {"type": "user_permission", "user_id": w["u2"], "role": "read_and_write"})
    await as_user(client, "kim@example.com")
    for body in ({"parentId": w["team_home"], "parentTable": "block"}, {"parentId": w["team"], "parentTable": "team"}):
        res = await call(client, "duplicateBlock", {"blockId": d["rows"][0], **body})
        assert res.status_code == 200, res.text
        new = await get_record(db, "block", res.json()["blockId"])
        assert new["parent_table"] == body["parentTable"]
        assert "pay" not in new["properties"]
        assert new["properties"]["note"] == text("보임")
    # 전체 권한자는 값을 그대로 가져간다
    await as_user(client, "hong@example.com")
    res = await call(client, "duplicateBlock", {"blockId": d["rows"][0], "parentId": w["team_home"], "parentTable": "block"})
    assert res.status_code == 200, res.text
    assert (await get_record(db, "block", res.json()["blockId"]))["properties"]["pay"] == text("5")


async def test_client_duplicate_limit_spans_marked_sources(client, db, dbws, monkeypatch):
    """한 호출에 복제 표시한 데이터 소스가 여럿이어도 복사 상한은 합계에 걸린다."""
    w = dbws
    src = await create_database(client, w["space"], w["private"], rows=[{"title": "A"}, {"title": "B"}])
    monkeypatch.setattr(copy_module, "MAX_COPY_BLOCKS", 3)
    ops = []
    for _ in range(2):
        nb, nc = new_id(), new_id()
        ops += [
            op("block", nb, [], "set", {
                "id": nb, "type": "collection_view", "properties": {}, "parent_id": w["private"], "parent_table": "block",
                "alive": True, "space_id": w["space"], "collection_id": nc, "view_ids": [],
            }, space_id=w["space"]),
            op("collection", nc, [], "set", {
                "id": nc, "name": [["업무"]], "schema": {"title": {"name": "이름", "type": "title"}}, "parent_id": nb,
                "parent_table": "block", "alive": True, "space_id": w["space"], "template_pages": [],
                "copied_from": src["collection"], "nc_copy": "with_content",
            }, space_id=w["space"]),
            op("block", w["private"], ["content"], "listAfter", {"id": nb}, space_id=w["space"]),
        ]
    before = await current_lsn(db)
    res = await apply(client, tx(*ops))
    assert res.status_code == 413 and "너무 커서 복제할 수 없습니다." in res.text
    assert await current_lsn(db) == before
    # 각각은 상한 안: 하나씩이면 된다
    res = await apply(client, tx(*ops[:3]))
    assert res.status_code == 200, res.text


async def test_copy_keeps_missing_schema_missing(client, db, dbws):
    """schema 키가 없는 데이터 소스의 복사본에 schema: None이 생기지 않는다."""
    w = dbws
    src = await create_database(client, w["space"], w["private"], rows=[{"title": "A"}, {"title": "B"}])
    nb, nc = new_id(), new_id()
    res = await apply(client, tx(
        op("block", nb, [], "set", {
            "id": nb, "type": "collection_view", "properties": {}, "parent_id": w["private"], "parent_table": "block",
            "alive": True, "space_id": w["space"], "collection_id": nc, "view_ids": [],
        }, space_id=w["space"]),
        op("collection", nc, [], "set", {
            "id": nc, "name": [["업무"]], "parent_id": nb, "parent_table": "block", "alive": True,
            "space_id": w["space"], "template_pages": [], "copied_from": src["collection"], "nc_copy": "without_content",
        }, space_id=w["space"]),
        op("block", w["private"], ["content"], "listAfter", {"id": nb}, space_id=w["space"]),
    ))
    assert res.status_code == 200, res.text
    assert "schema" not in await get_record(db, "collection", nc)


async def test_duplicated_database_numbers_rows_in_original_order(client, db, dbws):
    """복제한 데이터베이스의 고유 ID는 원본 행의 만든 순서(만든 시각, ID)대로 매긴다(저장 순서와 상관없이)."""
    w = dbws
    schema = {"title": {"name": "이름", "type": "title"}, "num": {"name": "번호", "type": "auto_increment_id"}}
    src = await create_database(client, w["space"], w["private"], schema=schema,
                                rows=[{"title": "A"}, {"title": "B"}, {"title": "C"}, {"title": "D"}])
    a, b, c, d_ = src["rows"]
    # 저장 순서(A, B, C, D)와 다른 만든 순서: B, D, C, A
    for rid, t in ((a, 4000), (b, 1000), (c, 3000), (d_, 2000)):
        await set_fields(db, "block", rid, created_time=t)
    res = await call(client, "duplicateDatabase", {"blockId": src["block"]})
    assert res.status_code == 200, res.text
    nc = next(r["id"] for r in await children_of(db, "collection", res.json()["blockId"]))
    rows = await _rows_under(db, nc)
    numbers = {r["copied_from"]: r["properties"]["num"][0][0] for r in rows}
    assert numbers == {b: "1", d_: "2", c: "3", a: "4"}
    # 복사본의 만든 시각도 원본 순서를 따른다
    by_time = sorted(rows, key=lambda r: r["created_time"])
    assert [r["copied_from"] for r in by_time] == [b, d_, c, a]


async def test_copied_rows_not_in_future(client, db, dbws):
    """복사한 행의 만든 시각은 미래가 아니고, 고유 ID는 원본 순서대로 매겨진다."""
    w = dbws
    schema = {"title": {"name": "이름", "type": "title"}, "num": {"name": "번호", "type": "auto_increment_id"}}
    src = await create_database(client, w["space"], w["private"], schema=schema,
                                rows=[{"title": "A"}, {"title": "B"}, {"title": "C"}, {"title": "D"}])
    res = await call(client, "duplicateDatabase", {"blockId": src["block"]})
    assert res.status_code == 200, res.text
    after = now_ms()
    nc = next(r["id"] for r in await children_of(db, "collection", res.json()["blockId"]))
    rows = await _rows_under(db, nc)
    assert len(rows) == 4
    assert all(r["created_time"] <= after for r in rows)
    numbers = {r["copied_from"]: r["properties"]["num"][0][0] for r in rows}
    assert [numbers[i] for i in src["rows"]] == ["1", "2", "3", "4"]
