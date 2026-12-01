"""데이터베이스 템플릿 적용(원본 shared/automation/templateVars.ts, server/automations/templates.ts,
api/modules/database.ts의 applyDatabaseTemplate)."""
from datetime import datetime
from zoneinfo import ZoneInfo

from app.databases import templates as templates_module
from app.databases.templates import TEMPLATE_ME, instantiate_rich_text, template_date
from app.databases.subitems import encode_relation
from app.records.store import children_of, get_record, new_id
from tests.db_fixtures import add_permissions, create_database, dbws, person, set_fields, text  # noqa: F401
from tests.members_fixtures import as_user, call, hooks, mws  # noqa: F401
from tests.test_apply_changes import apply, op, title_of, tx

NOW = 1764532800000  # 2025-11-30T20:00:00Z = 2025-12-01 05:00 Asia/Seoul


def test_template_dates():
    assert template_date("today", NOW, "Asia/Seoul") == {"type": "date", "start_date": "2025-12-01"}
    assert template_date("now", NOW, "Asia/Seoul") == {
        "type": "datetime", "start_date": "2025-12-01", "start_time": "05:00", "time_zone": "Asia/Seoul",
    }
    assert template_date("today", NOW, "UTC")["start_date"] == "2025-11-30"
    assert template_date("now", NOW, "UTC")["time_zone"] == "UTC"
    assert template_date("now", NOW, "없는/시간대") == template_date("now", NOW, "Asia/Seoul")
    assert template_date("today", NOW, None) == template_date("today", NOW, "Asia/Seoul")
    assert template_date("now", NOW, "") == template_date("now", NOW, "Asia/Seoul")


def test_instantiate_rich_text():
    rt = [
        ["‣", [["d", {"type": "date", "start_date": "2000-01-01", "template_variable": "today", "date_format": "relative"}]]],
        [" "],
        ["‣", [["u", "template-variable:me"]]],
    ]
    out = instantiate_rich_text(rt, now_ms=NOW, time_zone="Asia/Seoul", user_id="u9")
    assert out == [
        ["‣", [["d", {"type": "date", "start_date": "2025-12-01", "date_format": "relative"}]]],
        [" "],
        ["‣", [["u", "u9"]]],
    ]
    assert rt[0][1][0][1]["template_variable"] == "today"  # 받은 값은 바꾸지 않는다
    now_rt = [["‣", [["d", {"type": "date", "start_date": "2000-01-01", "template_variable": "now",
                             "time_format": "H:mm", "reminder": {"value": 0}}]]]]
    assert instantiate_rich_text(now_rt, now_ms=NOW, time_zone="UTC", user_id="u9") == [["‣", [["d", {
        "type": "datetime", "start_date": "2025-11-30", "start_time": "20:00", "time_zone": "UTC",
        "time_format": "H:mm", "reminder": {"value": 0},
    }]]]]
    # 변수가 없는 값은 같은 객체
    plain = [["회의"], ["‣", [["u", "u1"]]], ["‣", [["d", {"type": "date", "start_date": "2000-01-01"}]]]]
    assert instantiate_rich_text(plain, now_ms=NOW, time_zone="Asia/Seoul", user_id="u9") is plain
    assert instantiate_rich_text(None, now_ms=NOW, time_zone="Asia/Seoul", user_id="u9") is None
    assert TEMPLATE_ME == "template-variable:me"


def _today_seoul() -> str:
    return datetime.now(ZoneInfo("Asia/Seoul")).date().isoformat()


SCHEMA = {
    "title": {"name": "이름", "type": "title"},
    "status": {"name": "상태", "type": "select", "options": [{"id": "o1", "value": "진행"}, {"id": "o2", "value": "완료"}]},
    "asg": {"name": "담당", "type": "person"},
    "due": {"name": "마감", "type": "date"},
    "pay": {"name": "급여", "type": "number", "property_permissions": {"default_access": "none"}},
}


async def _add_page(client, space_id, parent_id, title, body_texts=()):
    """`parent_id` 블록 아래(content 끝)에 하위 페이지와 그 본문 텍스트 블록들을 만든다. (페이지 ID, [본문 ID…])"""
    pid = new_id()
    ops = [
        op("block", pid, [], "set", {"id": pid, "type": "page", "properties": {"title": text(title)}, "parent_id": parent_id,
                                      "parent_table": "block", "alive": True, "space_id": space_id}, space_id=space_id),
        op("block", parent_id, ["content"], "listAfter", {"id": pid}, space_id=space_id),
    ]
    kids = []
    for t in body_texts:
        k = new_id()
        kids.append(k)
        ops.append(op("block", k, [], "set", {"id": k, "type": "text", "properties": {"title": text(t)}, "parent_id": pid,
                                               "parent_table": "block", "alive": True, "space_id": space_id}, space_id=space_id))
        ops.append(op("block", pid, ["content"], "listAfter", {"id": k}, space_id=space_id))
    res = await apply(client, tx(*ops))
    assert res.status_code == 200, res.text
    return pid, kids


async def _add_text(client, space_id, parent_id, title_rt):
    bid = new_id()
    res = await apply(client, tx(
        op("block", bid, [], "set", {"id": bid, "type": "text", "properties": {"title": title_rt}, "parent_id": parent_id,
                                      "parent_table": "block", "alive": True, "space_id": space_id}, space_id=space_id),
        op("block", parent_id, ["content"], "listAfter", {"id": bid}, space_id=space_id),
    ))
    assert res.status_code == 200, res.text
    return bid


TODAY_VAR = [["‣", [["d", {"type": "date", "start_date": "2000-01-01", "template_variable": "today"}]]]]


async def _template_db(client, db, w, *, row_status=None, share="read_and_write"):
    """u1의 개인 페이지 아래 데이터베이스: 템플릿 T(값·아이콘·본문 텍스트 하나·하위 페이지 하나)와 행 R(제목 회의).
    u2에게 데이터베이스를 `share` 역할로 공유한다."""
    d = await create_database(client, w["space"], w["private"], schema=SCHEMA, rows=[
        {"title": "템플릿", "template": True, "props": {
            "status": text("진행"), "asg": person(TEMPLATE_ME), "due": TODAY_VAR, "pay": text("9"),
        }},
        {"title": "회의", "props": {"status": text(row_status)} if row_status else {}},
    ])
    t, r = d["rows"]
    await set_fields(db, "collection", d["collection"], template_pages=[t])
    await set_fields(db, "block", t, format={"page_icon": "📌"})
    body = await _add_text(client, w["space"], t, [["본문 "], ["‣", [["u", TEMPLATE_ME]]]])
    sub, sub_kids = await _add_page(client, w["space"], t, "하위", ["하위 본문"])
    if share:
        await add_permissions(db, d["block"], {"type": "user_permission", "user_id": w["u2"], "role": share})
    return d, t, r, body, sub, sub_kids


async def test_apply_database_template(client, db, dbws, hooks):
    w = dbws
    d, t, r, body, sub, sub_kids = await _template_db(client, db, w)
    await as_user(client, "kim@example.com")
    hooks.clear()
    res = await call(client, "applyDatabaseTemplate", {"rowId": r, "templateId": t})
    assert res.status_code == 200, res.text
    data = res.json()
    assert set(data) == {"blockId", "recordMap"}
    assert data["blockId"] == r
    assert r in data["recordMap"]["block"]
    row = await get_record(db, "block", r)
    props = row["properties"]
    assert title_of(row) == "회의"
    assert props["status"] == [["진행"]]
    assert props["asg"] == person(w["u2"])
    due = props["due"][0][1][0][1]
    assert due == {"type": "date", "start_date": _today_seoul()}
    # 볼 수 없는 속성 값은 복사되지 않는다
    assert "pay" not in props
    assert row["format"]["page_icon"] == "📌"
    assert row["copied_from"] == t
    assert row["last_edited_by_id"] == w["u2"]
    assert len(row["content"]) == 2 and not set(row["content"]) & {body, sub}
    nbody = await get_record(db, "block", row["content"][0])
    assert nbody["copied_from"] == body and nbody["parent_id"] == r
    assert nbody["properties"]["title"] == [["본문 "], ["‣", [["u", w["u2"]]]]]
    nsub = await get_record(db, "block", row["content"][1])
    assert nsub["copied_from"] == sub and title_of(nsub) == "하위" and nsub["parent_id"] == r
    assert len(nsub["content"]) == 1 and nsub["content"][0] != sub_kids[0]
    nsub_body = await get_record(db, "block", nsub["content"][0])
    assert nsub_body["parent_id"] == nsub["id"] and title_of(nsub_body) == "하위 본문"
    # 템플릿은 그대로
    tpl = await get_record(db, "block", t)
    assert tpl["properties"]["asg"] == person(TEMPLATE_ME) and tpl["content"] == [body, sub]
    # 출처 없이 방송
    assert hooks and all(origin is None for _, origin in hooks)


async def test_template_keeps_existing_values_unless_override(client, db, dbws):
    w = dbws
    d, t, r, *_ = await _template_db(client, db, w, row_status="완료")
    await set_fields(db, "block", r, format={"page_icon": "🔥"})
    await as_user(client, "kim@example.com")
    res = await call(client, "applyDatabaseTemplate", {"rowId": r, "templateId": t})
    assert res.status_code == 200, res.text
    row = await get_record(db, "block", r)
    assert row["properties"]["status"] == [["완료"]]
    assert row["format"]["page_icon"] == "🔥"
    assert title_of(row) == "회의"
    res = await call(client, "applyDatabaseTemplate", {"rowId": r, "templateId": t, "override": True})
    assert res.status_code == 200, res.text
    row = await get_record(db, "block", r)
    assert row["properties"]["status"] == [["진행"]]
    assert row["format"]["page_icon"] == "📌"
    # 템플릿 제목이 비어 있지 않으므로 덮는다(원본과 같음)
    assert title_of(row) == "템플릿"
    assert len(row["content"]) == 4


async def test_template_inline_database_and_filter(client, db, dbws):
    w = dbws
    d, t, r, *_ = await _template_db(client, db, w)
    inner = await create_database(client, w["space"], t, rows=[{"title": "안쪽 행"}, {"title": "안쪽 템플릿"}])
    inner_row, inner_tpl = inner["rows"]
    # template_pages에만 있는(is_template 표시 없는) 인라인 데이터베이스 템플릿: 변수는 그대로 남는다
    await set_fields(db, "block", inner_tpl, properties={"title": [["담당 "], ["‣", [["u", TEMPLATE_ME]]]]})
    await set_fields(db, "collection", inner["collection"], template_pages=[inner_tpl])
    await set_fields(db, "collection_view", inner["view"], page_sort=[inner_row])
    # 원본 데이터베이스를 가리키는 연결 보기: 필터 값에 템플릿 자신
    lb, lv, x = new_id(), new_id(), new_id()
    pointer = {"id": d["collection"], "table": "collection", "spaceId": w["space"]}
    query2 = {"filter": {"operator": "and", "filters": [
        {"property": "title", "filter": {"operator": "string_is", "value": {"type": "exact", "value": t}}},
    ]}}
    res = await apply(client, tx(
        op("block", lb, [], "set", {
            "id": lb, "type": "collection_view", "properties": {}, "format": {"collection_pointer": pointer},
            "collection_id": d["collection"], "view_ids": [lv], "parent_id": t, "parent_table": "block",
            "alive": True, "space_id": w["space"],
        }, space_id=w["space"]),
        op("collection_view", lv, [], "set", {
            "id": lv, "type": "table", "name": "연결", "format": {"collection_pointer": pointer}, "query2": query2,
            "page_sort": [x, r],
            "parent_id": lb, "parent_table": "block", "alive": True, "space_id": w["space"],
        }, space_id=w["space"]),
        op("block", t, ["content"], "listAfter", {"id": lb}, space_id=w["space"]),
        op("block", x, [], "set", {"id": x, "type": "page", "properties": {"title": text("다른 행")},
                                    "parent_id": d["collection"], "parent_table": "collection", "alive": True,
                                    "space_id": w["space"]}, space_id=w["space"]),
    ))
    assert res.status_code == 200, res.text
    res = await call(client, "applyDatabaseTemplate", {"rowId": r, "templateId": t})
    assert res.status_code == 200, res.text
    row = await get_record(db, "block", r)
    blocks = [await get_record(db, "block", i) for i in row["content"]]
    ninner = next(b for b in blocks if b["copied_from"] == inner["block"])
    assert ninner["parent_id"] == r and ninner["type"] == "collection_view"
    ncol = await get_record(db, "collection", ninner["collection_id"])
    assert ncol["id"] != inner["collection"] and ncol["parent_id"] == ninner["id"]
    assert ninner["format"]["collection_pointer"]["id"] == ncol["id"]
    nrows = [b for b in await children_of(db, "block", ncol["id"]) if b.get("parent_table") == "collection"]
    by_src = {b["copied_from"]: b for b in nrows}
    assert set(by_src) == {inner_row, inner_tpl}
    assert title_of(by_src[inner_row]) == "안쪽 행" and by_src[inner_row]["id"] != inner_row
    ntpl = by_src[inner_tpl]
    assert ncol["template_pages"] == [ntpl["id"]]
    assert ntpl["properties"]["title"] == [["담당 "], ["‣", [["u", TEMPLATE_ME]]]]
    assert len(ninner["view_ids"]) == 1 and ninner["view_ids"][0] != inner["view"]
    nview = await get_record(db, "collection_view", ninner["view_ids"][0])
    assert nview["format"]["collection_pointer"]["id"] == ncol["id"]
    # 복사된 데이터 소스의 보기: 직접 정렬은 복사된 행으로
    assert nview["page_sort"] == [by_src[inner_row]["id"]]
    nlinked = next(b for b in blocks if b["copied_from"] == lb)
    assert nlinked["collection_id"] == d["collection"]
    assert len(nlinked["view_ids"]) == 1 and nlinked["view_ids"][0] != lv
    nlv = await get_record(db, "collection_view", nlinked["view_ids"][0])
    assert nlv["parent_id"] == nlinked["id"]
    assert nlv["query2"]["filter"]["filters"][0]["filter"]["value"]["value"] == r
    # 바깥 데이터베이스를 가리키는 연결 보기의 직접 정렬은 그대로
    assert nlv["page_sort"] == [x, r]
    # 원래 보기는 그대로
    assert (await get_record(db, "collection_view", lv))["query2"] == query2


async def test_template_self_relation_and_locked_values(client, db, dbws):
    """템플릿 자신을 가리키는 관계는 새 페이지를 가리키고, 편집할 수 없는 행의 기존 값은 템플릿 ID가 있어도 그대로."""
    w = dbws
    d, t, r, *_ = await _template_db(client, db, w)
    col = await get_record(db, "collection", d["collection"])
    await set_fields(db, "collection", d["collection"], schema={
        **col["schema"],
        "self": {"name": "이 템플릿", "type": "relation", "collection_id": d["collection"], "version": "v2"},
        "lock": {"name": "잠금", "type": "relation", "collection_id": d["collection"], "version": "v2",
                 "property_permissions": {"default_access": "reader"}},
    })
    tpl = await get_record(db, "block", t)
    await set_fields(db, "block", t, properties={**tpl["properties"], "self": encode_relation([t], w["space"])})
    row = await get_record(db, "block", r)
    locked = encode_relation([t], w["space"])
    await set_fields(db, "block", r, properties={**row["properties"], "lock": locked})
    await as_user(client, "kim@example.com")
    res = await call(client, "applyDatabaseTemplate", {"rowId": r, "templateId": t})
    assert res.status_code == 200, res.text
    props = (await get_record(db, "block", r))["properties"]
    assert props["self"] == encode_relation([r], w["space"])
    assert props["lock"] == locked
    assert props["status"] == [["진행"]]


async def test_template_rules(client, db, dbws):
    w = dbws
    d, t, r, *_ = await _template_db(client, db, w, share="reader")
    other = await create_database(client, w["space"], w["private"], rows=[{"title": "남의 템플릿", "template": True}])
    await add_permissions(db, other["block"], {"type": "user_permission", "user_id": w["u2"], "role": "read_and_write"})
    plain = await create_database(client, w["space"], w["private"], rows=[{"title": "행"}, {"title": "다른 행"}])
    await add_permissions(db, plain["block"], {"type": "user_permission", "user_id": w["u2"], "role": "read_and_write"})
    await as_user(client, "kim@example.com")
    # 템플릿이 아닌 다른 행
    res = await call(client, "applyDatabaseTemplate", {"rowId": plain["rows"][0], "templateId": plain["rows"][1]})
    assert res.status_code == 404 and "템플릿을 찾을 수 없습니다." in res.text
    # 다른 데이터베이스의 템플릿
    res = await call(client, "applyDatabaseTemplate", {"rowId": plain["rows"][0], "templateId": other["rows"][0]})
    assert res.status_code == 404 and "템플릿을 찾을 수 없습니다." in res.text
    # 없는 행
    res = await call(client, "applyDatabaseTemplate", {"rowId": new_id(), "templateId": t})
    assert res.status_code == 404 and "페이지를 찾을 수 없습니다." in res.text
    # 읽기만 가능
    res = await call(client, "applyDatabaseTemplate", {"rowId": r, "templateId": t})
    assert res.status_code == 403 and "이 페이지를 편집할 권한이 없습니다." in res.text
    # 비로그인
    await call(client, "signOut")
    client.cookies.clear()
    res = await call(client, "applyDatabaseTemplate", {"rowId": r, "templateId": t})
    assert res.status_code == 401


async def test_template_dead_or_hidden(client, db, dbws):
    w = dbws
    d, t, r, *_ = await _template_db(client, db, w)
    hidden = await create_database(client, w["space"], w["private"], rows=[{"title": "숨은 행"}])
    await as_user(client, "kim@example.com")
    # 볼 수 없는 행은 없는 것과 같다
    res = await call(client, "applyDatabaseTemplate", {"rowId": hidden["rows"][0], "templateId": t})
    assert res.status_code == 404 and "페이지를 찾을 수 없습니다." in res.text
    await set_fields(db, "block", t, alive=False)
    res = await call(client, "applyDatabaseTemplate", {"rowId": r, "templateId": t})
    assert res.status_code == 404 and "템플릿을 찾을 수 없습니다." in res.text
    await set_fields(db, "block", t, alive=True)
    await set_fields(db, "block", r, alive=False)
    res = await call(client, "applyDatabaseTemplate", {"rowId": r, "templateId": t})
    assert res.status_code == 404 and "페이지를 찾을 수 없습니다." in res.text


async def test_template_too_large(client, db, dbws, monkeypatch):
    w = dbws
    d, t, r, *_ = await _template_db(client, db, w)
    monkeypatch.setattr(templates_module, "MAX_TEMPLATE_OPS", 2)
    res = await call(client, "applyDatabaseTemplate", {"rowId": r, "templateId": t})
    assert res.status_code == 413 and "템플릿이 너무 커서 적용할 수 없습니다." in res.text
    row = await get_record(db, "block", r)
    assert not row.get("content") and "copied_from" not in row


async def test_template_keeps_concurrent_property_edit(client, db, dbws, monkeypatch):
    """연산을 만든 뒤 적용 전에 다른 사용자가 같은 행의 다른 속성·다른 자식을 바꿔도 그 변경이 남는다."""
    w = dbws
    d, t, r, *_ = await _template_db(client, db, w)
    await as_user(client, "kim@example.com")
    extra = new_id()
    real_apply = templates_module.apply_as_user

    async def interleaved(ctx, uid, space_id, ops):
        row = await get_record(db, "block", r)
        row["properties"]["memo"] = text("동시 편집")
        row["content"] = [*(row.get("content") or []), extra]
        await set_fields(db, "block", r, properties=row["properties"], content=row["content"])
        return await real_apply(ctx, uid, space_id, ops)

    monkeypatch.setattr(templates_module, "apply_as_user", interleaved)
    res = await call(client, "applyDatabaseTemplate", {"rowId": r, "templateId": t})
    assert res.status_code == 200, res.text
    row = await get_record(db, "block", r)
    assert row["properties"]["memo"] == text("동시 편집")
    assert row["properties"]["status"] == [["진행"]]
    assert row["content"][0] == extra and len(row["content"]) == 3
