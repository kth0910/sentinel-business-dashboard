# 원본 apps/server/test/search-export-access.test.ts "search follows property access"의 searchText 케이스를 옮긴 테스트와
# 추가 케이스(여러 단어·정렬·한국어 부분 일치·와일드카드·페이지 찾기 묶음 읽기).
import pytest

from app.records.pages import page_id_of
from app.records.permissions import Lookup
from app.records.store import get_record, new_id
from app.search.query import page_ids_of, search_text
from tests.db_fixtures import add_permissions, create_database, dbws, person, set_fields, text  # noqa: F401
from tests.members_fixtures import mws  # noqa: F401
from tests.search_fixtures import count_sql, make_page
from tests.test_apply_changes import apply, op, tx

PAYROLL_SCHEMA = {
    "title": {"name": "이름", "type": "title"},
    "notes": {"name": "메모", "type": "text"},
    "sal": {"name": "급여", "type": "text", "property_permissions": {"default_access": "none"}},
    "code": {"name": "코드", "type": "text", "property_permissions": {"default_access": "schema_only"}},
    "own": {"name": "담당", "type": "person"},
}


@pytest.fixture
async def payroll(client, db, dbws):
    d = await create_database(client, dbws["space"], dbws["private"], schema=PAYROLL_SCHEMA, full_page=True, rows=[
        {"title": "Alpha", "props": {"notes": text("apple pie"), "sal": text("secret-salary-123"), "code": text("hidden-code-456")}},
        {"title": "Banana", "props": {"notes": text("pie with apple"), "sal": text("other-salary-789"), "own": person(dbws["u3"])}},
    ])
    await add_permissions(
        db, d["block"],
        {"type": "user_permission", "user_id": dbws["u2"], "role": "read_and_write"},
        {"type": "user_permission", "user_id": dbws["u3"], "role": "none", "can_create_pages_in_collection": True},
    )
    await set_fields(db, "collection", d["collection"], permission_rules=[{"id": "r-own", "property": "own", "role": "reader"}])
    d["r1"], d["r2"] = d["rows"]
    return {**dbws, **d}


async def _search(db, space, query, limit=50, **kw):
    return await search_text(Lookup(db), space, query, limit, **kw)


async def test_hidden_values_never_match(db, payroll):
    s = payroll["space"]
    assert len(await _search(db, s, "secret-salary", user_id=payroll["u1"])) > 0
    assert await _search(db, s, "secret-salary", user_id=payroll["u2"]) == []
    assert await _search(db, s, "secret-salary", user_id=None) == []
    assert await _search(db, s, "secret-salary") == []
    assert len(await _search(db, s, "apple pie")) > 0


async def test_hidden_value_cannot_complete_query(db, payroll):
    s = payroll["space"]
    hits = await _search(db, s, "apple secret-salary", user_id=payroll["u1"])
    assert hits and {h.page_id for h in hits} == {payroll["r1"]}
    assert await _search(db, s, "apple secret-salary", user_id=payroll["u2"]) == []


async def test_deleted_or_unsearched_property(db, payroll):
    s, cid = payroll["space"], payroll["collection"]
    col = await get_record(db, "collection", cid)
    schema = col["schema"]
    await set_fields(db, "collection", cid, schema={**schema, "notes": {**schema["notes"], "type": "select"}})
    assert await _search(db, s, "apple pie", user_id=payroll["u1"]) == []
    await set_fields(db, "collection", cid, schema=schema)
    assert len(await _search(db, s, "apple pie", user_id=payroll["u1"])) > 0
    await set_fields(db, "collection", cid, schema={k: v for k, v in schema.items() if k != "notes"})
    assert await _search(db, s, "apple pie", user_id=payroll["u1"]) == []


async def test_multi_term_across_blocks(client, db, dbws):
    s, home = dbws["space"], dbws["team_home"]
    a = await make_page(client, s, home, "A", "사과", "바나나")
    await make_page(client, s, home, "B", "사과")
    hits = await _search(db, s, "사과 바나나", user_id=dbws["u1"])
    assert {h.page_id for h in hits} == {a["page"]}
    c = await make_page(client, s, home, "C", "사과와 바나나")
    hits = await _search(db, s, "사과 바나나", user_id=dbws["u1"])
    assert hits[0].block_id == c["blocks"][0]


async def test_titles_first_and_short_first(client, db, dbws):
    s = dbws["space"]
    p = await make_page(client, s, dbws["team_home"], "매출", "이번 달 매출 보고서 초안", "매출 보고")
    hits = await _search(db, s, "매출")
    assert [(h.kind, h.block_id) for h in hits] == [
        ("page", p["page"]), ("block", p["blocks"][1]), ("block", p["blocks"][0]),
    ]


async def test_korean_substring(client, db, dbws):
    s = dbws["space"]
    bid = (await make_page(client, s, dbws["team_home"], "P", "주간회의록을 올렸습니다"))["blocks"][0]
    for q in ("회의록", "회의", "록", "주간회의록을", "회의 록"):
        assert bid in {h.block_id for h in await _search(db, s, q)}, q
    assert await _search(db, s, "회의록 매출") == []


async def test_case_insensitive(client, db, dbws):
    s = dbws["space"]
    pid = (await make_page(client, s, dbws["team_home"], "Alpha"))["page"]
    for q in ("ALPHA", "alp"):
        assert pid in {h.block_id for h in await _search(db, s, q)}


async def test_like_wildcards_are_literal(client, db, dbws):
    s = dbws["space"]
    b = (await make_page(client, s, dbws["team_home"], "P", "할인 50%", "할인 500", "a_b", "axb"))["blocks"]
    assert {h.block_id for h in await _search(db, s, "50%")} == {b[0]}
    assert {h.block_id for h in await _search(db, s, "a_b")} == {b[2]}
    for q in ("\\", "'", '"'):
        await _search(db, s, q)


async def test_page_ids_of(client, db, payroll):
    s, home = payroll["space"], payroll["team_home"]
    page_text = (await make_page(client, s, home, "P", "본문"))["blocks"][0]
    t_home, nested, in_row = new_id(), new_id(), new_id()
    res = await apply(client, tx(
        op("block", t_home, [], "set", {"id": t_home, "type": "text", "parent_id": home, "parent_table": "block", "alive": True, "space_id": s}, space_id=s),
        op("block", home, ["content"], "listAfter", {"id": t_home}, space_id=s),
        op("block", nested, [], "set", {"id": nested, "type": "text", "parent_id": t_home, "parent_table": "block", "alive": True, "space_id": s}, space_id=s),
        op("block", t_home, ["content"], "listAfter", {"id": nested}, space_id=s),
        op("block", in_row, [], "set", {"id": in_row, "type": "text", "parent_id": payroll["r1"], "parent_table": "block", "alive": True, "space_id": s}, space_id=s),
        op("block", payroll["r1"], ["content"], "listAfter", {"id": in_row}, space_id=s),
    ))
    assert res.status_code == 200, res.text
    got = await page_ids_of(Lookup(db), [t_home, nested, payroll["r1"], in_row, home, "없는-ID", page_text])
    assert got == {
        t_home: home, nested: home, payroll["r1"]: payroll["r1"], in_row: payroll["r1"], home: home,
        page_text: (await get_record(db, "block", page_text))["parent_id"],
    }
    # 묶음 버전은 알림이 쓰는 한 블록 버전(pages.page_id_of)과 같은 답을 낸다
    lookup = Lookup(db)
    for bid, page in got.items():
        assert await page_id_of(lookup, await lookup.block(bid)) == page, bid


async def _nested_pages(client, s, home, n):
    """팀 홈 아래 페이지 n개, 각각 3단계 중첩 텍스트(맨 아래에 '사과'). 맨 아래 블록 ID들."""
    ops, leaves = [], []
    for _ in range(n):
        pid, a, b, c = new_id(), new_id(), new_id(), new_id()
        ops += [
            op("block", pid, [], "set", {"id": pid, "type": "page", "properties": {"title": [["P"]]}, "parent_id": home,
                                         "parent_table": "block", "alive": True, "space_id": s}, space_id=s),
            op("block", home, ["content"], "listAfter", {"id": pid}, space_id=s),
        ]
        for child, parent, title in ((a, pid, "1"), (b, a, "2"), (c, b, "사과")):
            ops += [
                op("block", child, [], "set", {"id": child, "type": "text", "properties": {"title": [[title]]}, "parent_id": parent,
                                               "parent_table": "block", "alive": True, "space_id": s}, space_id=s),
                op("block", parent, ["content"], "listAfter", {"id": child}, space_id=s),
            ]
        leaves.append(c)
    res = await apply(client, tx(*ops))
    assert res.status_code == 200, res.text
    return leaves


async def test_page_resolution_batched(client, db, dbws, test_engine):
    s, home = dbws["space"], dbws["team_home"]
    leaves = await _nested_pages(client, s, home, 40)
    with count_sql(test_engine.sync_engine) as n40:
        got = await page_ids_of(Lookup(db), leaves)
    assert len(set(got.values())) == 40
    leaves += await _nested_pages(client, s, home, 40)
    with count_sql(test_engine.sync_engine) as n80:
        got = await page_ids_of(Lookup(db), leaves)
    assert len(set(got.values())) == 80
    assert n40.value == n80.value <= 10
