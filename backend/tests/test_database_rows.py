"""데이터베이스 행 복제와 CSV 가져오기(원본 dbstruct.ts duplicateDatabaseRows, database.ts importCsvToCollection·parseCsv)."""
import pytest

from app.databases import rows as rows_module
from app.databases.rows import CsvTooLarge, parse_csv
from app.databases.subitems import encode_relation
from app.records.store import get_record, new_id
from tests.db_fixtures import add_permissions, create_database, dbws, person, set_fields, text  # noqa: F401
from tests.members_fixtures import as_user, call, hooks, mws  # noqa: F401
from tests.test_apply_changes import apply, op, tx


async def _share(db, block_id, user_id, role="read_and_write"):
    await add_permissions(db, block_id, {"type": "user_permission", "user_id": user_id, "role": role})


def _title(rec):
    return "".join(part[0] for part in rec["properties"]["title"])


def _ids_of(value):
    return [x[1][0][1] for x in value if x[0] == "‣"]


async def _with_text_block(client, w, row_id):
    """행 본문에 텍스트 블록 하나를 붙이고 그 ID를 돌려준다."""
    bid = new_id()
    res = await apply(client, tx(
        op("block", bid, [], "set", {
            "id": bid, "type": "text", "properties": {"title": text("본문")}, "parent_id": row_id,
            "parent_table": "block", "alive": True, "space_id": w["space"],
        }, space_id=w["space"]),
        op("block", row_id, ["content"], "listAfter", {"id": bid}, space_id=w["space"]),
    ))
    assert res.status_code == 200, res.text
    return bid


async def test_duplicate_rows(client, db, dbws):
    w = dbws
    d = await create_database(client, w["space"], w["private"], rows=[{"title": "A"}, {"title": "B"}])
    r1, r2 = d["rows"]
    body = await _with_text_block(client, w, r1)
    await set_fields(db, "collection_view", d["view"], page_sort=[r1, r2])
    await _share(db, d["block"], w["u2"])
    await as_user(client, "kim@example.com")
    res = await call(client, "duplicateDatabaseRows", {"rowIds": [r1]})
    assert res.status_code == 200, res.text
    out = res.json()
    assert len(out["rowIds"]) == 1
    new = await get_record(db, "block", out["rowIds"][0])
    assert _title(new) == "A (1)"
    assert new["copied_from"] == r1 and new["parent_id"] == d["collection"]
    assert len(new["content"]) == 1 and new["content"][0] != body
    child = await get_record(db, "block", new["content"][0])
    assert child["copied_from"] == body and child["parent_id"] == new["id"]
    view = await get_record(db, "collection_view", d["view"])
    assert view["page_sort"] == [r1, new["id"], r2]
    assert new["id"] in out["recordMap"]["block"]


async def _subitem_db(client, db, w, titles=("A", "B")):
    d = await create_database(client, w["space"], w["private"], rows=[{"title": t} for t in titles])
    col = d["collection"]
    pointer = {"id": col, "table": "collection", "spaceId": w["space"]}
    schema = {
        "title": {"name": "이름", "type": "title"},
        "sub": {"name": "하위 항목", "type": "relation", "collection_pointer": pointer, "property": "par"},
        "par": {"name": "상위 항목", "type": "relation", "collection_pointer": pointer, "property": "sub"},
    }
    await set_fields(db, "collection", col, schema=schema, format={"subitem_property": "sub"})
    return d


async def _link(db, w, parent, child):
    p = await get_record(db, "block", parent)
    c = await get_record(db, "block", child)
    await set_fields(db, "block", parent, properties={**p["properties"], "sub": encode_relation([child], w["space"])})
    await set_fields(db, "block", child, properties={**c["properties"], "par": encode_relation([parent], w["space"])})


async def test_duplicate_rows_with_subitems(client, db, dbws):
    w = dbws
    d = await _subitem_db(client, db, w)
    r1, r2 = d["rows"]
    await _link(db, w, r1, r2)
    await _share(db, d["block"], w["u2"])
    await as_user(client, "kim@example.com")
    for ids in ([r1], [r1, r2]):
        res = await call(client, "duplicateDatabaseRows", {"rowIds": ids})
        assert res.status_code == 200, res.text
        out = res.json()
        assert len(out["rowIds"]) == 1
        n1 = await get_record(db, "block", out["rowIds"][0])
        assert _title(n1) == "A (1)"
        kids = _ids_of(n1["properties"]["sub"])
        assert len(kids) == 1 and kids[0] not in (r1, r2)
        n2 = await get_record(db, "block", kids[0])
        assert _title(n2) == "B"
        assert _ids_of(n2["properties"]["par"]) == [n1["id"]]
        assert set(out["recordMap"]["block"]) >= {n1["id"], n2["id"]}


async def test_duplicate_subitem_joins_parent_list(client, db, dbws):
    w = dbws
    d = await _subitem_db(client, db, w, ("A", "B", "C"))
    r1, r2, r3 = d["rows"]
    await _link(db, w, r1, r2)
    await _share(db, d["block"], w["u2"])
    await as_user(client, "kim@example.com")
    res = await call(client, "duplicateDatabaseRows", {"rowIds": [r2]})
    assert res.status_code == 200, res.text
    new = res.json()["rowIds"][0]
    parent = await get_record(db, "block", r1)
    assert _ids_of(parent["properties"]["sub"]) == [r2, new]


async def test_duplicate_siblings_share_parent_list(client, db, dbws):
    """같은 부모 아래 하위 항목 둘을 한 번에 복제해도 부모의 목록에 복사본이 모두 든다(원본은 하나를 잃는다)."""
    w = dbws
    d = await _subitem_db(client, db, w, ("A", "B", "C"))
    r1, r2, r3 = d["rows"]
    await _link(db, w, r1, r2)
    p = await get_record(db, "block", r1)
    c = await get_record(db, "block", r3)
    await set_fields(db, "block", r1, properties={**p["properties"], "sub": encode_relation([r2, r3], w["space"])})
    await set_fields(db, "block", r3, properties={**c["properties"], "par": encode_relation([r1], w["space"])})
    await _share(db, d["block"], w["u2"])
    await as_user(client, "kim@example.com")
    res = await call(client, "duplicateDatabaseRows", {"rowIds": [r2, r3]})
    assert res.status_code == 200, res.text
    n2, n3 = res.json()["rowIds"]
    assert _ids_of((await get_record(db, "block", r1))["properties"]["sub"]) == [r2, n2, r3, n3]


async def test_duplicate_rows_leaves_hidden_values(client, db, dbws):
    w = dbws
    schema = {
        "title": {"name": "이름", "type": "title"},
        "pay": {"name": "급여", "type": "number", "property_permissions": {"default_access": "none"}},
    }
    d = await create_database(client, w["space"], w["private"], schema=schema, rows=[{"title": "A", "props": {"pay": text("5")}}])
    await _share(db, d["block"], w["u2"])
    await as_user(client, "kim@example.com")
    res = await call(client, "duplicateDatabaseRows", {"rowIds": d["rows"]})
    assert res.status_code == 200, res.text
    assert "pay" not in (await get_record(db, "block", res.json()["rowIds"][0]))["properties"]
    await as_user(client, "hong@example.com")
    res = await call(client, "duplicateDatabaseRows", {"rowIds": d["rows"]})
    assert res.status_code == 200, res.text
    assert (await get_record(db, "block", res.json()["rowIds"][0]))["properties"]["pay"] == text("5")


async def test_duplicate_rows_rules(client, db, dbws):
    w = dbws
    d = await create_database(client, w["space"], w["private"], rows=[{"title": "A"}])
    other = await create_database(client, w["space"], w["private"], rows=[{"title": "X"}])
    await _share(db, d["block"], w["u2"])
    await _share(db, other["block"], w["u2"])
    await as_user(client, "kim@example.com")
    res = await call(client, "duplicateDatabaseRows", {"rowIds": []})
    assert res.status_code == 400 and "복제할 행을 고르세요." in res.text
    res = await call(client, "duplicateDatabaseRows", {"rowIds": [1, None]})
    assert res.status_code == 400
    res = await call(client, "duplicateDatabaseRows", {"rowIds": [d["rows"][0], other["rows"][0]]})
    assert res.status_code == 200
    assert len(res.json()["rowIds"]) == 1
    res = await call(client, "duplicateDatabaseRows", {"rowIds": ["없는-ID"]})
    assert res.status_code == 404 and "행을 찾을 수 없습니다." in res.text
    res = await call(client, "duplicateDatabaseRows", {"rowIds": [d["block"]]})
    assert res.status_code == 404
    await as_user(client, "hong@example.com")
    await set_fields(db, "block", d["block"], permissions=[{"type": "user_permission", "user_id": w["u2"], "role": "reader"}])
    await as_user(client, "kim@example.com")
    res = await call(client, "duplicateDatabaseRows", {"rowIds": d["rows"]})
    assert res.status_code == 403 and "이 작업을 할 권한이 없습니다." in res.text


def test_parse_csv():
    assert parse_csv('a,"b,c"\r\n"x ""y""",z\n\n') == [["a", "b,c"], ['x "y"', "z"]]


async def test_import_csv(client, db, hooks, dbws):
    w = dbws
    schema = {
        "title": {"name": "이름", "type": "title"},
        "done": {"name": "done", "type": "checkbox"},
        "tags": {"name": "Tags", "type": "multi_select"},
    }
    d = await create_database(client, w["space"], w["private"], schema=schema)
    await _share(db, d["block"], w["u2"])
    await as_user(client, "kim@example.com")
    hooks.clear()
    csv = '이름,Done,tags,메모,\n하나,yes," a , b ",첫,\n둘,no,,,끝\n'
    res = await call(client, "importCsvToCollection", {"collectionId": d["collection"], "csv": csv})
    assert res.status_code == 200, res.text
    assert res.json() == {"rows": 2}
    loaded = (await call(client, "loadCollectionRows", {"collectionId": d["collection"]})).json()["recordMap"]["block"]
    rows = sorted((r["value"]["value"] for r in loaded.values() if r["value"]["value"].get("parent_table") == "collection"),
                  key=lambda r: r["created_time"])
    assert [_title(r) for r in rows] == ["하나", "둘"]
    assert [r["properties"]["done"] for r in rows] == [[["Yes"]], [["No"]]]
    assert rows[0]["properties"]["tags"] == [["a,b"]] and "tags" not in rows[1]["properties"]
    col = await get_record(db, "collection", d["collection"])
    new = {p["name"]: pid for pid, p in col["schema"].items() if pid not in schema}
    assert set(new) == {"메모", "열 5"}
    assert all(col["schema"][pid]["type"] == "text" and len(pid) == 4 for pid in new.values())
    assert rows[0]["properties"][new["메모"]] == [["첫"]] and new["메모"] not in rows[1]["properties"]
    assert rows[1]["properties"][new["열 5"]] == [["끝"]] and new["열 5"] not in rows[0]["properties"]
    assert hooks and all(origin is None for _, origin in hooks)


async def test_import_csv_edge_cases(client, db, dbws):
    d = await create_database(client, dbws["space"], dbws["private"])
    res = await call(client, "importCsvToCollection", {"collectionId": d["collection"], "csv": "  \n\n"})
    assert res.json() == {"rows": 0}
    res = await call(client, "importCsvToCollection", {"collectionId": d["collection"], "csv": "x\n"})
    assert res.json() == {"rows": 0}  # 머리글만


async def test_import_csv_too_large(client, db, dbws):
    d = await create_database(client, dbws["space"], dbws["private"])
    big = "title\n" + "a\n" * 10_001
    res = await call(client, "importCsvToCollection", {"collectionId": d["collection"], "csv": big})
    assert res.status_code == 413 and "CSV가 너무 큽니다." in res.text
    res = await call(client, "importCsvToCollection", {"collectionId": d["collection"], "csv": ",".join(["c"] * 201) + "\nx\n"})
    assert res.status_code == 413
    assert len(parse_csv("title\n" + "a\n" * 10_000)) == 10_001  # 한도 안(머리글 포함 10,001줄)은 통과하는 크기
    res = await call(client, "loadCollectionRows", {"collectionId": d["collection"]})
    assert res.json()["total"] == 0


async def test_import_csv_needs_edit(client, db, dbws):
    w = dbws
    d = await create_database(client, w["space"], w["private"])
    await _share(db, d["block"], w["u2"], "reader")
    await as_user(client, "kim@example.com")
    res = await call(client, "importCsvToCollection", {"collectionId": d["collection"], "csv": "t\nx\n"})
    assert res.status_code == 403 and "이 데이터베이스를 편집할 권한이 없습니다." in res.text




def test_parse_csv_stops_early():
    assert parse_csv("a\nb\n\nc\n", 3, 5) == [["a"], ["b"], ["c"]]
    with pytest.raises(CsvTooLarge):
        parse_csv("a\nb\nc\nd\n", 3, 5)
    with pytest.raises(CsvTooLarge):
        parse_csv(",".join("x" * 201) + "\n", 3, 200)
    assert len(parse_csv(",".join("x" * 200) + "\n1\n", 3, 200)[0]) == 200
    # 머리글 아래 줄의 넘치는 열은 담지 않는다
    assert len(parse_csv("a\nx" + "," * 500 + "\n", 3, 200)[1]) == 200
    # 한도를 넘는 순간 멈춘다: 긴 본문이어도 줄 수 한도 + 1줄까지만 본다
    calls = []

    class Probe(str):
        def __getitem__(self, i):
            calls.append(i)
            return super().__getitem__(i)

    with pytest.raises(CsvTooLarge):
        parse_csv(Probe("a\n" * 1_000_000), 10, 200)
    assert max(calls) < 100


async def test_import_csv_too_large_saves_nothing(client, db, dbws):
    d = await create_database(client, dbws["space"], dbws["private"])
    wide = ",".join(f"c{i}" for i in range(201)) + "\nx\n"
    res = await call(client, "importCsvToCollection", {"collectionId": d["collection"], "csv": wide})
    assert res.status_code == 413
    col = await get_record(db, "collection", d["collection"])
    assert set(col["schema"]) == {"title"}


async def test_duplicate_rows_too_big(client, db, dbws, monkeypatch):
    w = dbws
    d = await create_database(client, w["space"], w["private"], rows=[{"title": "A"}])
    await _with_text_block(client, w, d["rows"][0])
    await _with_text_block(client, w, d["rows"][0])
    monkeypatch.setattr(rows_module, "MAX_COPY_BLOCKS", 1)
    res = await call(client, "duplicateDatabaseRows", {"rowIds": d["rows"]})
    assert res.status_code == 413 and "너무 커서 복제할 수 없습니다." in res.text
    loaded = (await call(client, "loadCollectionRows", {"collectionId": d["collection"]})).json()
    assert loaded["total"] == 1


async def test_duplicate_rows_body_follows_tree_copy_rules(client, db, dbws):
    """행 본문 복사는 블록 복제(TreeCopier)와 같은 규칙: 이 사람에게서 공유를 끊은 하위 페이지는 남기고, 볼 수 있는
    하위 페이지는 공유 끊김 표시 없이(새 행에서 상속) 빈 페이지로 복사한다. 보관·검증 상태는 따라가지 않는다."""
    w = dbws
    d = await create_database(client, w["space"], w["private"], rows=[{"title": "A"}])
    r1 = d["rows"][0]
    hidden = await _with_text_block(client, w, r1)
    shared = await _with_text_block(client, w, r1)
    plain = await _with_text_block(client, w, r1)
    owner = {"type": "user_permission", "user_id": w["u1"], "role": "editor"}
    await set_fields(db, "block", hidden, type="page", permissions_unlinked=True, permissions=[owner])
    await set_fields(db, "block", shared, type="page", permissions_unlinked=True, permissions=[
        owner, {"type": "user_permission", "user_id": w["u2"], "role": "read_and_write"}])
    await _with_text_block(client, w, shared)  # 하위 페이지의 본문은 복사하지 않는다
    await set_fields(db, "block", plain, archived_time=1, archived_by="x", format={"page_verification": {"state": "verified"}, "k": 1})
    await _share(db, d["block"], w["u2"])
    await as_user(client, "kim@example.com")
    res = await call(client, "duplicateDatabaseRows", {"rowIds": [r1]})
    assert res.status_code == 200, res.text
    new = await get_record(db, "block", res.json()["rowIds"][0])
    copies = [await get_record(db, "block", i) for i in new["content"]]
    assert [c["copied_from"] for c in copies] == [shared, plain]
    page_copy, text_copy = copies
    assert "permissions_unlinked" not in page_copy and "permissions" not in page_copy
    assert "content" not in page_copy  # 하위 페이지는 빈 페이지로
    assert "archived_time" not in text_copy and "archived_by" not in text_copy
    assert text_copy["format"] == {"k": 1}
    # 복제한 사람이 복사본 하위 페이지를 볼 수 있다
    loaded = (await call(client, "loadPage", {"pageId": page_copy["id"]})).json()
    assert page_copy["id"] in loaded["recordMap"]["block"]


async def test_duplicate_rows_keeps_concurrent_page_sort_edit(client, db, dbws, monkeypatch):
    """복제 중에 다른 사용자가 보기의 page_sort에 행을 끼워 넣어도 그 변경이 남고 복사본은 원본 바로 뒤에 놓인다."""
    w = dbws
    d = await create_database(client, w["space"], w["private"], rows=[{"title": "A"}, {"title": "B"}])
    r1, r2 = d["rows"]
    await set_fields(db, "collection_view", d["view"], page_sort=[r1, r2])
    await _share(db, d["block"], w["u2"])
    await as_user(client, "kim@example.com")
    real_apply = rows_module.apply_as_user
    other = new_id()

    async def interleaved(ctx, uid, space_id, ops):
        await set_fields(db, "collection_view", d["view"], page_sort=[r1, r2, other])
        return await real_apply(ctx, uid, space_id, ops)

    monkeypatch.setattr(rows_module, "apply_as_user", interleaved)
    res = await call(client, "duplicateDatabaseRows", {"rowIds": [r1]})
    assert res.status_code == 200, res.text
    new_id_ = res.json()["rowIds"][0]
    view = await get_record(db, "collection_view", d["view"])
    assert view["page_sort"] == [r1, new_id_, r2, other]
