"""사용자별 복사 예산, 하위 항목 검사의 묶음 읽기, 찾기 후보 상한."""
import pytest
from sqlalchemy import event

from app.databases import budget, reads
from app.databases.subitems import encode_relation
from app.records.seed import save
from app.records.store import children_of, get_record, new_id
from tests.db_fixtures import create_database, dbws, add_permissions, set_fields, text  # noqa: F401
from tests.members_fixtures import as_user, call, hooks, mws  # noqa: F401
from tests.test_apply_changes import apply, op, tx


@pytest.fixture(autouse=True)
def _fresh_budget():
    budget.reset_copy_budget()
    yield
    budget.reset_copy_budget()


async def _rows_in(db, collection_id):
    return [r for r in await children_of(db, "block", collection_id) if r.get("alive") is not False]


async def test_copy_budget_refuses_after_limit(client, db, dbws, monkeypatch):
    w = dbws
    monkeypatch.setattr(budget, "COPY_BUDGET", 10)
    d = await create_database(client, w["space"], w["private"], rows=[{"title": "A"}])
    await add_permissions(db, d["block"], {"type": "user_permission", "user_id": w["u2"], "role": "read_and_write"})
    for _ in range(10):
        res = await call(client, "duplicateDatabaseRows", {"rowIds": [d["rows"][0]]})
        assert res.status_code == 200, res.text
    before = len(await _rows_in(db, d["collection"]))
    res = await call(client, "duplicateDatabaseRows", {"rowIds": [d["rows"][0]]})
    assert res.status_code == 413, res.text
    assert "한 시간" in res.json()["message"]
    assert len(await _rows_in(db, d["collection"])) == before
    # 다른 사용자는 영향이 없다
    await as_user(client, "kim@example.com")
    res = await call(client, "duplicateDatabaseRows", {"rowIds": [d["rows"][0]]})
    assert res.status_code == 200, res.text


async def test_copy_budget_refuses_csv_and_apply_changes_copy(client, db, dbws, monkeypatch):
    w = dbws
    monkeypatch.setattr(budget, "COPY_BUDGET", 3)
    d = await create_database(client, w["space"], w["private"], rows=[{"title": "A"}])
    res = await call(client, "importCsvToCollection", {"collectionId": d["collection"], "csv": "이름\n1\n2\n3\n4"})
    assert res.status_code == 413, res.text
    assert len(await _rows_in(db, d["collection"])) == 1
    res = await call(client, "importCsvToCollection", {"collectionId": d["collection"], "csv": "이름\n1\n2\n3"})
    assert res.status_code == 200, res.text
    # 예산이 다 찼으니 화면 복제(nc_copy)도 거절되고 아무것도 저장되지 않는다
    new_col, new_block = new_id(), new_id()
    sp = w["space"]
    res = await apply(client, tx(
        op("block", new_block, [], "set", {
            "id": new_block, "type": "collection_view", "properties": {}, "collection_id": new_col, "view_ids": [],
            "parent_id": w["private"], "parent_table": "block", "alive": True, "space_id": sp,
        }, space_id=sp),
        op("block", w["private"], ["content"], "listAfter", {"id": new_block}, space_id=sp),
        op("collection", new_col, [], "set", {
            "id": new_col, "name": [], "schema": {"title": {"name": "이름", "type": "title"}}, "parent_id": new_block,
            "parent_table": "block", "alive": True, "space_id": sp, "template_pages": [],
            "copied_from": d["collection"], "nc_copy": "with_content",
        }, space_id=sp),
    ))
    assert res.status_code == 413, res.text
    assert await get_record(db, "collection", new_col) is None
    assert await get_record(db, "block", new_block) is None


async def test_copy_budget_window(monkeypatch):
    monkeypatch.setattr(budget, "COPY_BUDGET", 10)
    now = [1_000_000]
    monkeypatch.setattr(budget, "now_ms", lambda: now[0])
    budget.spend_copy_budget("u", 10)
    with pytest.raises(budget.PayloadTooLargeError):
        budget.spend_copy_budget("u", 1)
    now[0] += budget.COPY_WINDOW_MS + 1
    budget.spend_copy_budget("u", 10)  # 창이 지나 다시 된다


async def test_subitem_check_batches_reads(client, db, dbws):
    w, sp = dbws, dbws["space"]

    async def build(width):
        """top 아래에 붙일 k 하위 트리(3단계, 단계마다 width개)를 만들고 (읽기 횟수)를 돌려준다."""
        d = await create_database(client, sp, w["private"], rows=[{"title": "top"}])
        cid = d["collection"]
        ptr = {"id": cid, "table": "collection", "spaceId": sp}
        schema = {
            "title": {"name": "이름", "type": "title"},
            "kids": {"name": "하위", "type": "relation", "collection_pointer": ptr, "property": "par"},
            "par": {"name": "상위", "type": "relation", "collection_pointer": ptr, "property": "kids"},
        }
        await set_fields(db, "collection", cid, schema=schema, format={"subitem_property": "kids"})
        base = {"type": "page", "parent_id": cid, "parent_table": "collection", "alive": True, "space_id": sp}
        k = new_id()
        level = [k]
        await save(db, "block", {**base, "id": k, "properties": {"title": text("k")}})
        all_rows = [k]
        for _ in range(3):
            nxt = []
            for parent in level:
                kids = [new_id() for _ in range(width)]
                rec = await get_record(db, "block", parent)
                rec["properties"]["kids"] = encode_relation(kids)
                await save(db, "block", rec)
                for kid in kids:
                    await save(db, "block", {**base, "id": kid, "properties": {"title": text("x"), "par": encode_relation([parent])}})
                nxt.extend(kids)
            level = nxt
            all_rows += nxt
        await db.commit()
        count = 0

        def counter(conn, cursor, statement, *a):
            nonlocal count
            if statement.lstrip().upper().startswith("SELECT") and "records" in statement:
                count += 1

        engine = db.bind.sync_engine
        event.listen(engine, "before_cursor_execute", counter)
        try:
            res = await apply(client, tx(op("block", d["rows"][0], ["properties", "kids"], "set", encode_relation([k]), space_id=sp)))
        finally:
            event.remove(engine, "before_cursor_execute", counter)
        assert res.status_code == 200, res.text
        return count, len(all_rows)

    small, n_small = await build(2)   # 15행
    large, n_large = await build(5)   # 156행
    assert n_large > 10 * n_small
    assert large <= small + 2, (small, large)


async def test_search_candidates_capped(client, db, dbws, monkeypatch):
    w = dbws
    for i in range(6):
        await create_database(client, w["space"], w["private"], rows=[])
    monkeypatch.setattr(reads, "MAX_SEARCH_CANDIDATES", 3)
    res = await call(client, "searchDataSources", {"spaceId": w["space"], "limit": 50})
    assert res.status_code == 200, res.text
    assert 0 < len(res.json()["results"]) <= 3
