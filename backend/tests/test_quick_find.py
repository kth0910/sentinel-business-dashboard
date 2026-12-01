# 원본 apps/server/test/search-export-access.test.ts("search follows property access", "Quick Find query syntax"),
# page-features.test.ts(보관 상태·검증 필터), secfix-tx.test.ts("Hide in search")의 검색 케이스를 옮긴 테스트와
# 추가 케이스(기본 응답 모양, 권한, 필터, 정렬, 데이터베이스 이름, 휴지통, 상한, SQL 수).
from app.records.archive import is_archived_record
from app.records.permissions import Lookup, effective_role
from app.records.seed import create_page
from app.records.store import get_record, now_ms
from app.records.verification import verification_status
from tests.db_fixtures import as_user, call, create_database, dbws, set_fields, text  # noqa: F401
from tests.members_fixtures import mws  # noqa: F401
from tests.search_fixtures import count_sql, make_page
from tests.test_apply_changes import apply, op, tx
from tests.test_search_query import payroll  # noqa: F401


async def qf(client, query, space_id, **body):
    res = await call(client, "searchWorkspace", {"query": query, "spaceId": space_id, **body})
    assert res.status_code == 200, res.text
    return res.json()


def titles(body):
    out = []
    for r in body["results"]:
        b = body["recordMap"]["block"][r["id"]]["value"]["value"]
        out.append("".join(x[0] for x in (b.get("properties") or {}).get("title") or []))
    return out


async def test_quick_find_basic(client, db, dbws):
    s = dbws["space"]
    p = await make_page(client, s, dbws["team_home"], "주간 회의록", "매출 보고서 초안")
    await as_user(client, "kim@example.com")
    body = await qf(client, "매출", s)
    assert body["total"] == 1
    r = body["results"][0]
    assert r["id"] == p["page"] and r["blockId"] == p["blocks"][0]
    assert r["highlight"] == {"text": "매출 보고서 초안"}
    assert r["titleMatch"] is False and r["isDatabase"] is False and r["isNavigable"] is True
    assert r["navigate"] == {"pageId": p["page"]}
    assert r["createdBy"] == dbws["u1"]
    assert "archived" not in r and "verification" not in r
    rm = body["recordMap"]
    assert p["page"] in rm["block"] and dbws["team_home"] in rm["block"]
    assert dbws["team"] in rm["team"]
    assert rm["lit_user"][dbws["u1"]]["value"]["role"] == "reader"
    body = await qf(client, "회의록", s)
    assert body["results"][0]["titleMatch"] is True and body["results"][0]["blockId"] == p["page"]


async def test_quick_find_permissions(client, db, dbws):
    s = dbws["space"]
    await make_page(client, s, dbws["private"], "비밀 계획")
    assert (await qf(client, "비밀 계획", s))["total"] == 1
    for email in ("kim@example.com", "lee@example.com"):
        await as_user(client, email)
        assert (await qf(client, "비밀 계획", s))["total"] == 0
    home = await get_record(db, "block", dbws["team_home"])
    home_title = "".join(x[0] for x in home["properties"]["title"])
    assert (await qf(client, home_title, s))["total"] >= 1
    await as_user(client, "park@example.com")
    assert (await qf(client, home_title, s))["total"] == 0
    await call(client, "signOut")
    client.cookies.clear()
    assert (await call(client, "searchWorkspace", {"query": "비밀", "spaceId": s})).status_code == 401


async def test_title_only(client, payroll):
    s = payroll["space"]
    assert (await qf(client, "apple", s, filters={"titleOnly": True}))["results"] == []
    assert titles(await qf(client, "Alpha", s, filters={"titleOnly": True})) == ["Alpha"]


async def test_query_syntax(client, payroll):
    s = payroll["space"]
    assert sorted(titles(await qf(client, "apple pie", s))) == ["Alpha", "Banana"]
    assert titles(await qf(client, '"apple pie"', s)) == ["Alpha"]
    assert titles(await qf(client, "“pie with apple”", s)) == ["Banana"]
    assert titles(await qf(client, '"apple pie" banana', s)) == []


async def test_snippets_never_carry_hidden_values(client, payroll):
    s = payroll["space"]
    await as_user(client, "kim@example.com")
    for q in ("Alpha", "apple"):
        for r in (await qf(client, q, s))["results"]:
            assert "secret" not in r["highlight"]["text"] and "hidden-code" not in r["highlight"]["text"]
    await as_user(client, "hong@example.com")
    body = await qf(client, "secret-salary", s)
    assert any("secret-salary-123" in r["highlight"]["text"] for r in body["results"])


async def test_rows_hidden_by_row_access(client, payroll):
    s = payroll["space"]
    await as_user(client, "lee@example.com")
    assert titles(await qf(client, "Alpha", s)) == []
    assert titles(await qf(client, "apple", s)) == ["Banana"]
    assert titles(await qf(client, "Banana", s)) == ["Banana"]
    assert titles(await qf(client, "other-salary", s)) == []


async def test_database_name_hits(client, db, dbws):
    s, home = dbws["space"], dbws["team_home"]
    full = await create_database(client, s, home, full_page=True)
    inline = await create_database(client, s, home)
    await set_fields(db, "collection", full["collection"], name=[["프로젝트 관리"]])
    await set_fields(db, "collection", inline["collection"], name=[["프로젝트 일정"]])
    await as_user(client, "kim@example.com")
    body = await qf(client, "프로젝트", s, source="quick_find")
    by_id = {r["id"]: r for r in body["results"]}
    assert {full["block"], inline["block"]} <= set(by_id)
    for bid in (full["block"], inline["block"]):
        assert by_id[bid]["isDatabase"] is True and by_id[bid]["titleMatch"] is True and by_id[bid]["score"] == -1
    assert by_id[inline["block"]]["navigate"] == {"pageId": home, "blockId": inline["block"]}
    body = await qf(client, "프로젝트", s)
    assert inline["block"] not in {r["id"] for r in body["results"]}
    await set_fields(db, "collection", full["collection"], alive=False)
    body = await qf(client, "프로젝트 관리", s, source="quick_find")
    assert full["block"] not in {r["id"] for r in body["results"]}


async def test_filters(client, db, dbws):
    s, home = dbws["space"], dbws["team_home"]
    ga = (await make_page(client, s, home, "가 보고"))["page"]
    new_team_page = (await make_page(client, s, home, "새 팀"))["page"]
    res = await call(client, "createTeamFromPage", {"pageId": new_team_page})
    assert res.status_code == 200, res.text
    new_team = res.json()["teamId"]
    ra = (await make_page(client, s, new_team_page, "라 보고"))["page"]
    await as_user(client, "kim@example.com")
    na = (await make_page(client, s, home, "나 보고"))["page"]
    da = (await make_page(client, s, na, "다 보고"))["page"]
    await as_user(client, "hong@example.com")

    async def ids(**filters):
        return {r["id"] for r in (await qf(client, "보고", s, filters=filters))["results"]}

    assert await ids(createdBy=[dbws["u2"]]) == {na, da}
    assert await ids(ancestorIds=[na]) == {na, da}
    assert await ids(teamIds=[new_team]) == {ra}
    await set_fields(db, "block", ga, created_time=1000, last_edited_time=1000)
    assert ga not in await ids(lastEditedTime={"start": now_ms() - 3_600_000})
    assert await ids(createdTime={"end": 1001}) == {ga}


async def test_browse_with_filters_only(client, db, dbws):
    s = dbws["space"]
    await make_page(client, s, dbws["team_home"], "하나")
    body = await qf(client, "", s, filters={"createdBy": [dbws["u1"]]})
    assert body["results"] and all(r["titleMatch"] is True and r["createdBy"] == dbws["u1"] for r in body["results"])
    times = [r["lastEditedTime"] for r in body["results"]]
    assert times == sorted(times, reverse=True)
    body = await qf(client, "", s)
    assert body["results"] == [] and body["total"] == 0


async def test_sort(client, db, dbws):
    s = dbws["space"]
    ps = [(await make_page(client, s, dbws["team_home"], f"정렬시험 {i}"))["page"] for i in range(3)]
    for pid, created, edited in zip(ps, (3, 1, 2), (1, 3, 2)):
        await set_fields(db, "block", pid, created_time=created, last_edited_time=edited)
    body = await qf(client, "정렬시험", s, sort={"field": "created", "direction": "asc"})
    assert [r["id"] for r in body["results"]] == [ps[1], ps[2], ps[0]]
    body = await qf(client, "정렬시험", s, sort={"field": "lastEdited"})
    assert [r["id"] for r in body["results"]] == [ps[1], ps[2], ps[0]]
    body = await qf(client, "정렬시험", s, sort={"field": "created"})
    assert [r["id"] for r in body["results"]] == [ps[0], ps[2], ps[1]]


async def test_archived_content_status(client, db, dbws):
    s = dbws["space"]
    hb = (await make_page(client, s, dbws["team_home"], "Zebra handbook"))["page"]
    ap = (await make_page(client, s, hb, "Zebra appendix"))["page"]

    async def ids(status=None):
        body = await qf(client, "Zebra", s, **({"filters": {"contentStatus": status}} if status else {}))
        return {r["id"] for r in body["results"]}, body["results"]

    assert (await ids())[0] == {hb, ap}
    await set_fields(db, "block", hb, archived_time=now_ms(), archived_by=dbws["u1"])
    assert (await ids())[0] == set() and (await ids("all"))[0] == set()
    for status in ("all_with_archived", "archived_only"):
        got, results = await ids(status)
        assert got == {hb, ap} and all(r["archived"] is True for r in results)
    yak = (await make_page(client, s, dbws["team_home"], "Yak note"))["page"]
    await set_fields(db, "team", dbws["team"], archived_by=dbws["u1"])
    assert (await qf(client, "Yak", s))["results"] == []
    body = await qf(client, "Yak", s, filters={"contentStatus": "archived_only"})
    assert [r["id"] for r in body["results"]] == [yak] and body["results"][0]["archived"] is True


async def test_verified(client, db, dbws):
    s = dbws["space"]
    guide = (await make_page(client, s, dbws["team_home"], "Onboarding guide"))["page"]
    notes = (await make_page(client, s, dbws["team_home"], "Onboarding notes"))["page"]
    v = {"state": "verified", "user": dbws["u1"], "verified_time": 1, "expiry_time": None}
    await set_fields(db, "block", guide, format={"page_verification": v})
    body = await qf(client, "Onboarding", s)
    assert body["results"][0]["id"] == guide and body["results"][0]["verification"] == "verified"
    assert "verification" not in next(r for r in body["results"] if r["id"] == notes)
    body = await qf(client, "Onboarding", s, filters={"contentStatus": "verified_only"})
    assert [r["id"] for r in body["results"]] == [guide]
    await set_fields(db, "block", guide, format={"page_verification": {**v, "expiry_time": 1}})
    body = await qf(client, "Onboarding", s)
    assert next(r for r in body["results"] if r["id"] == guide)["verification"] == "expired"
    assert (await qf(client, "Onboarding", s, filters={"contentStatus": "verified_only"}))["results"] == []


async def test_hidden_from_search(client, db, dbws):
    s = dbws["space"]
    page = await create_page(
        db, space_id=s, user_id=dbws["u1"], parent_id=s, parent_table="space", title="Zebrafish strategy",
        permissions=[
            {"type": "user_permission", "user_id": dbws["u1"], "role": "editor"},
            {"type": "space_permission", "role": "reader", "unlisted": True},
        ],
    )
    space = await get_record(db, "space", s)
    await set_fields(db, "space", s, pages=[*(space.get("pages") or []), page["id"]])
    assert await effective_role(Lookup(db), page["id"], dbws["u2"]) == "reader"
    assert [r["id"] for r in (await qf(client, "Zebrafish", s))["results"]] == [page["id"]]
    await as_user(client, "kim@example.com")
    assert (await qf(client, "Zebrafish", s))["results"] == []
    assert (await call(client, "markPageVisited", {"block": {"id": page["id"]}})).status_code == 200
    assert [r["id"] for r in (await qf(client, "Zebrafish", s))["results"]] == [page["id"]]


async def test_trashed_pages(client, db, dbws):
    s = dbws["space"]
    pid = (await make_page(client, s, dbws["team_home"], "휴지통 문서", "복구할 내용"))["page"]
    res = await apply(client, tx(op("block", pid, [], "update", {"alive": False}, space_id=s)))
    assert res.status_code == 200, res.text
    assert (await qf(client, "휴지통", s))["results"] == []
    assert (await qf(client, "복구할", s))["results"] == []


async def test_limits(client, db, dbws):
    s = dbws["space"]
    for i in range(3):
        await make_page(client, s, dbws["team_home"], f"한도시험 {i}")
    body = await qf(client, "한도시험", s, limit=2)
    assert len(body["results"]) == 2 and body["total"] == 3
    assert len((await qf(client, "한도시험", s, limit=0))["results"]) == 3
    assert len((await qf(client, "한도시험", s, limit=9999))["results"]) == 3
    await qf(client, "가" * 600, s)


async def test_quick_find_reads_do_not_grow_with_results(client, db, dbws, test_engine):
    s = dbws["space"]

    async def add(n):
        ops = []
        for _ in range(n):
            from app.records.store import new_id

            pid = new_id()
            ops += [
                op("block", pid, [], "set", {"id": pid, "type": "page", "properties": {"title": [["사과"]]}, "parent_id": dbws["team_home"],
                                             "parent_table": "block", "alive": True, "space_id": s}, space_id=s),
                op("block", dbws["team_home"], ["content"], "listAfter", {"id": pid}, space_id=s),
            ]
        res = await apply(client, tx(*ops))
        assert res.status_code == 200, res.text

    await add(40)
    await as_user(client, "kim@example.com")
    with count_sql(test_engine.sync_engine) as n40:
        assert (await qf(client, "사과", s, limit=100))["total"] == 40
    await as_user(client, "hong@example.com")
    await add(40)
    await as_user(client, "kim@example.com")
    with count_sql(test_engine.sync_engine) as n80:
        assert (await qf(client, "사과", s, limit=100))["total"] == 80
    assert n80.value - n40.value <= 3, (n40.value, n80.value)


def test_archive_and_verification_helpers():
    assert is_archived_record({"archived_time": 5}) is True
    assert is_archived_record({"archived_time": 0}) is False
    col = {"schema": {"v": {"type": "verification"}}}
    row = {"parent_table": "collection", "properties": {"v": [["‣", [["vr", {"state": "verified", "expiry_time": 10}]]]]}}
    assert verification_status(row, col, now=5) == "verified"
    assert verification_status(row, col, now=10) == "expired"
    assert verification_status({"parent_table": "collection", "properties": {}}, col, now=5) == "none"
