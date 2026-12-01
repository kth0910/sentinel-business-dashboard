"""데이터베이스 읽기 RPC: 관계 행 읽기, 데이터 소스 검색, 내 작업, 고유 ID 찾기(원본 relations.ts·database.ts·dbstruct.ts)."""
import math

from app.databases.reads import due_ms
from app.records.store import get_record
from tests.db_fixtures import add_permissions, create_database, dbws, person, set_fields, text  # noqa: F401
from tests.members_fixtures import as_user, call, hooks, mws  # noqa: F401


async def _share(db, block_id, user_id, role="reader"):
    await add_permissions(db, block_id, {"type": "user_permission", "user_id": user_id, "role": role})


async def _plain_db(client, db, w, share=True, **kw):
    d = await create_database(
        client, w["space"], w["private"],
        rows=[{"title": "r1"}, {"title": "r2"}, {"title": "r3"}, {"title": "tpl", "template": True}], **kw,
    )
    if share:
        await _share(db, d["block"], w["u2"])
    return d


def _blocks(res):
    return res.json()["recordMap"].get("block", {})


async def test_load_collection_rows(client, db, dbws):
    d = await _plain_db(client, db, dbws)
    await as_user(client, "kim@example.com")
    res = await call(client, "loadCollectionRows", {"collectionId": d["collection"]})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["total"] == 3
    blocks = _blocks(res)
    assert set(blocks) == {*d["rows"][:3], d["block"]}
    assert d["rows"][3] not in blocks
    assert d["collection"] in body["recordMap"]["collection"]
    res = await call(client, "loadCollectionRows", {"collectionId": d["collection"], "limit": 1})
    assert res.json()["total"] == 3
    assert len([b for b in _blocks(res) if b != d["block"]]) == 1
    await as_user(client, "lee@example.com")
    assert (await call(client, "loadCollectionRows", {"collectionId": d["collection"]})).status_code == 404
    assert (await call(client, "loadCollectionRows", {"collectionId": "없는-ID"})).status_code == 404
    client.cookies.clear()
    assert (await call(client, "loadCollectionRows", {"collectionId": d["collection"]})).status_code == 401


async def test_load_collection_rows_redacts(client, db, dbws):
    schema = {
        "title": {"name": "이름", "type": "title"},
        "pay": {"name": "급여", "type": "number", "property_permissions": {"default_access": "none"}},
    }
    d = await create_database(client, dbws["space"], dbws["private"], schema=schema, rows=[{"title": "r1", "props": {"pay": text("5")}}])
    await _share(db, d["block"], dbws["u2"])
    await as_user(client, "kim@example.com")
    res = await call(client, "loadCollectionRows", {"collectionId": d["collection"]})
    assert res.status_code == 200
    props = _blocks(res)[d["rows"][0]]["value"]["value"]["properties"]
    assert "pay" not in props and "title" in props


async def test_load_collection_rows_rule_only(client, db, dbws):
    w = dbws
    schema = {"title": {"name": "이름", "type": "title"}, "own": {"name": "담당", "type": "person"}}
    d = await create_database(client, w["space"], w["private"], schema=schema, rows=[
        {"title": "r1", "props": {"own": person(w["u3"])}}, {"title": "r2", "props": {"own": person(w["u2"])}},
    ])
    await set_fields(db, "collection", d["collection"], permission_rules=[{"id": "1", "property": "own", "role": "reader"}])
    await as_user(client, "lee@example.com")
    res = await call(client, "loadCollectionRows", {"collectionId": d["collection"]})
    assert res.status_code == 200, res.text
    assert res.json()["total"] == 1
    rows = [b for b in _blocks(res) if b in d["rows"]]
    assert rows == [d["rows"][0]]
    assert d["block"] not in _blocks(res)


async def test_search_data_sources(client, db, dbws):
    w = dbws
    d = await _plain_db(client, db, w)
    p = await create_database(client, w["space"], w["team_home"])
    t = await create_database(client, w["space"], w["team_home"])
    await set_fields(db, "collection", p["collection"], name=text("프로젝트"))
    await set_fields(db, "collection", t["collection"], name=text("작업"))
    await as_user(client, "kim@example.com")
    res = await call(client, "searchDataSources", {"spaceId": w["space"], "query": "프로"})
    assert res.status_code == 200, res.text
    assert res.json()["results"] == [{"collectionId": p["collection"], "blockId": p["block"], "name": "프로젝트"}]
    rm = res.json()["recordMap"]
    assert p["collection"] in rm["collection"] and p["block"] in rm["block"] and p["view"] in rm["collection_view"]
    res = await call(client, "searchDataSources", {"spaceId": w["space"], "query": " 제목 "})
    assert res.json()["results"] == [{"collectionId": d["collection"], "blockId": d["block"], "name": "제목 없음"}]
    res = await call(client, "searchDataSources", {"spaceId": w["space"], "limit": 1})
    assert len(res.json()["results"]) == 1
    await as_user(client, "lee@example.com")
    res = await call(client, "searchDataSources", {"spaceId": w["space"], "query": "제목"})
    assert res.json()["results"] == []
    res = await call(client, "searchDataSources", {"spaceId": w["space"]})
    assert d["collection"] not in {r["collectionId"] for r in res.json()["results"]}
    await as_user(client, "park@example.com")
    res = await call(client, "searchDataSources", {"spaceId": w["space"], "query": "프로"})
    assert res.json() == {"results": [], "recordMap": {}}


def _due(start_date, start_time=None, tz=None):
    v = {"type": "datetime" if start_time else "date", "start_date": start_date}
    if start_time:
        v["start_time"] = start_time
    if tz:
        v["time_zone"] = tz
    return [["‣", [["d", v]]]]


def test_due_ms():
    seoul_midnight = (86400 - 9 * 3600) * 1000  # 1970-01-02 00:00 Asia/Seoul
    assert due_ms({}, None) == math.inf
    assert due_ms({"properties": {}}, "due") == math.inf
    assert due_ms({"properties": {"due": [["x"]]}}, "due") == math.inf
    assert due_ms({"properties": {"due": _due("1970-01-02")}}, "due") == seoul_midnight
    assert due_ms({"properties": {"due": _due("1970-01-02", "00:00", "UTC")}}, "due") == 86400 * 1000
    assert due_ms({"properties": {"due": _due("1970-01-02", "00:00", "잘못된/시간대")}}, "due") == seoul_midnight
    assert due_ms({"properties": {"due": _due("엉터리")}}, "due") == math.inf
    # 시간이 없거나 형식이 달라도 날짜는 살린다(원본 ymdToMs)
    no_time = {"properties": {"due": [["‣", [["d", {"type": "datetime", "start_date": "1970-01-02"}]]]]}}
    assert due_ms(no_time, "due") == seoul_midnight
    assert due_ms({"properties": {"due": _due("1970-01-02", "09:30:00", "UTC")}}, "due") == (86400 + 9 * 3600 + 30 * 60) * 1000


async def test_get_my_tasks(client, db, dbws):
    w = dbws
    schema = {
        "title": {"name": "이름", "type": "title"}, "asg": {"name": "담당", "type": "person"},
        "due": {"name": "마감", "type": "date"},
    }
    fmt = {"app_config_uri": "litpage://tasks_collection", "app_uri_map": {
        "litpage://tasks/assign_property": "asg", "litpage://tasks/due_date_property": "due"}}
    u2, u3 = w["u2"], w["u3"]
    d = await create_database(client, w["space"], w["private"], schema=schema, fmt=fmt, rows=[
        {"title": "a", "props": {"asg": person(u2), "due": _due("2026-12-03")}},
        {"title": "b", "props": {"asg": person(u2), "due": _due("2026-12-01")}},
        {"title": "c", "props": {"asg": person(u2)}},
        {"title": "d", "props": {"asg": person(u3), "due": _due("2026-11-30")}},
    ])
    await set_fields(db, "collection", d["collection"], name=text("작업"))
    await _share(db, d["block"], u2)
    # 담당자 역할이 없는 작업 데이터베이스
    other = await create_database(
        client, w["space"], w["private"], schema=schema, rows=[{"title": "z", "props": {"asg": person(u2)}}],
        fmt={"app_config_uri": "litpage://tasks_collection"},
    )
    await _share(db, other["block"], u2)
    await as_user(client, "kim@example.com")
    res = await call(client, "getMyTasks", {"spaceId": w["space"]})
    assert res.status_code == 200, res.text
    body = res.json()
    a, b, c, row_d = d["rows"]
    assert body["taskIds"] == [b, a, c]
    assert body["databases"] == [{
        "collectionId": d["collection"], "blockId": d["block"], "name": "작업",
        "assigneeProperty": "asg", "dueProperty": "due",
    }]
    assert "statusProperty" not in body["databases"][0]
    assert {*body["recordMap"]["block"]} >= {a, b, c, d["block"]}
    assert row_d not in body["recordMap"]["block"]
    res = await call(client, "getMyTasks", {"spaceId": w["space"], "limit": 1})
    assert res.json()["taskIds"] == [b]
    client.cookies.clear()
    assert (await call(client, "getMyTasks", {"spaceId": w["space"]})).status_code == 401


async def test_resolve_unique_id(client, db, dbws):
    w = dbws
    schema = {"title": {"name": "이름", "type": "title"}, "uid": {"name": "ID", "type": "auto_increment_id", "prefix": "TASK"}}
    d = await create_database(client, w["space"], w["private"], schema=schema, rows=[{"title": "r1"}, {"title": "r2"}, {"title": "r3"}])
    await _share(db, d["block"], w["u2"])
    row2 = d["rows"][1]
    assert (await get_record(db, "block", row2))["properties"]["uid"] == [["2"]]
    await as_user(client, "kim@example.com")
    for uid in ("TASK-2", " task-2 "):
        res = await call(client, "resolveUniqueId", {"uid": uid, "spaceId": w["space"]})
        assert res.status_code == 200, res.text
        assert res.json()["pageId"] == row2 and res.json()["spaceId"] == w["space"]
        assert row2 in res.json()["recordMap"]["block"]
    for bad in ("TASK-99", "TASK2", "", "1-2"):
        res = await call(client, "resolveUniqueId", {"uid": bad})
        assert res.status_code == 404 and res.json()["message"] == "페이지를 찾을 수 없습니다."
    await as_user(client, "lee@example.com")
    assert (await call(client, "resolveUniqueId", {"uid": "TASK-2"})).status_code == 404


async def test_my_tasks_ignores_hidden_assignee(client, db, dbws):
    w = dbws
    schema = {
        "title": {"name": "이름", "type": "title"},
        "asg": {"name": "담당", "type": "person", "property_permissions": {"default_access": "none"}},
    }
    fmt = {"app_config_uri": "litpage://tasks_collection", "app_uri_map": {"litpage://tasks/assign_property": "asg"}}
    d = await create_database(client, w["space"], w["private"], schema=schema, fmt=fmt, rows=[
        {"title": "a", "props": {"asg": person(w["u2"])}},
    ])
    await _share(db, d["block"], w["u2"])
    await as_user(client, "kim@example.com")
    body = (await call(client, "getMyTasks", {"spaceId": w["space"]})).json()
    assert body["taskIds"] == []
