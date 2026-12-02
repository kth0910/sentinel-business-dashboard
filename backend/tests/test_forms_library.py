"""양식 응답(원본 api/modules/forms.ts)과 라이브러리 페이지 정보(library.ts)."""
from app.records.store import children_of, get_record, new_id
from tests.db_fixtures import create_database, dbws, text  # noqa: F401  (dbws 픽스처)
from tests.members_fixtures import as_user, call, mws  # noqa: F401  (mws 픽스처)
from tests.test_apply_changes import apply, op, tx

SCHEMA = {
    "title": {"name": "이름", "type": "title"},
    "kind": {"name": "종류", "type": "select", "options": [{"id": "a", "value": "버그", "color": "red"},
                                                          {"id": "b", "value": "제안", "color": "blue"}]},
    "mail": {"name": "메일", "type": "email"},
    "who": {"name": "담당", "type": "person"},
}


async def _form(client, ws, **config) -> dict:
    d = await create_database(client, ws["space"], ws["private"], schema=SCHEMA)
    vid = new_id()
    form = {"version": 1, "title": "요청 양식", "permission": "space", "anonymous": False, "submissionAccess": "none",
            "ownerId": ws["u1"], "questions": [
                {"id": "q1", "config": {"propertyId": "title", "isRequired": True}},
                {"id": "q2", "config": {"propertyId": "kind"}},
                {"id": "q3", "config": {"propertyId": "mail"}},
                {"id": "q4", "config": {"propertyId": "who"}},
            ], **config}
    pointer = {"id": d["collection"], "table": "collection", "spaceId": ws["space"]}
    r = await apply(client, tx(
        op("collection_view", vid, [], "set", {"id": vid, "type": "form", "name": "양식", "format": {
            "collection_pointer": pointer, "form_config": form}, "parent_id": d["block"], "parent_table": "block",
            "alive": True, "space_id": ws["space"]}, space_id=ws["space"]),
        op("block", d["block"], ["view_ids"], "listAfter", {"id": vid}, space_id=ws["space"]),
    ))
    assert r.status_code == 200, r.text
    return {**d, "form_view": vid}


async def _rows(db, col_id: str) -> list[dict]:
    return [b for b in await children_of(db, "block", col_id) if b.get("alive") and b.get("parent_table") == "collection"]


async def test_get_public_form(client, db, dbws):
    f = await _form(client, dbws)
    assert (await call(client, "getPublicForm", {"viewId": "없는-보기"})).json() == {"status": "notfound"}
    res = await call(client, "getPublicForm", {"viewId": f["form_view"]})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "ok" and body["spaceName"] == "영업팀"
    form = body["form"]
    assert form["title"] == "요청 양식" and [q["id"] for q in form["questions"]] == ["q1", "q2", "q3", "q4"]
    assert form["questions"][0]["name"] == "이름" and form["questions"][0]["required"] is True
    assert form["submitAs"]["id"] == dbws["u1"] and form["anonymous"] is False
    assert {m["id"] for m in form["members"]} == {dbws["u1"], dbws["u2"], dbws["u3"]}
    # 로그인하지 않았으면 공개 양식이라도 로그인부터
    await call(client, "signOut")
    client.cookies.clear()
    assert (await call(client, "getPublicForm", {"viewId": f["form_view"]})).json()["status"] == "login"


async def test_public_form_needs_login_and_hides_people(client, db, dbws):
    f = await _form(client, dbws, permission="public")
    form = (await call(client, "getPublicForm", {"viewId": f["form_view"]})).json()["form"]
    assert form["anonymous"] is True and form["members"] == [] and "q4" not in [q["id"] for q in form["questions"]]
    await call(client, "signOut")
    client.cookies.clear()
    assert (await call(client, "getPublicForm", {"viewId": f["form_view"]})).json()["status"] == "login"
    res = await call(client, "submitFormResponse", {"viewId": f["form_view"], "answers": {"q1": "익명"}})
    assert res.status_code == 401


async def test_submit_and_validate(client, db, dbws):
    f = await _form(client, dbws)
    res = await call(client, "submitFormResponse", {"viewId": f["form_view"], "answers": {"q3": "메일 아님"}})
    assert res.status_code == 200
    assert res.json() == {"errors": {"q1": "이 질문에 답해 주세요.", "q3": "올바른 이메일 주소가 아닙니다."}}
    res = await call(client, "submitFormResponse", {"viewId": f["form_view"], "answers": {
        "q1": "로그인 오류", "q2": "없는 선택지", "q3": "a@b.co", "q4": [dbws["u2"], dbws["u4"]]}})
    assert res.status_code == 200, res.text
    assert res.json()["canView"] is True
    row = await get_record(db, "block", res.json()["pageId"])
    assert row["properties"]["title"] == [["로그인 오류"]] and row["properties"]["mail"] == [["a@b.co"]]
    assert "kind" not in row["properties"]  # 있는 선택지만
    assert row["properties"]["who"] == [["‣", [["u", dbws["u2"]]]]]  # 워크스페이스 멤버만
    assert row["format"]["form_response"] == {"form_view_id": f["form_view"], "anonymous": False}


async def test_member_without_access_submits_through_owner(client, db, dbws):
    f = await _form(client, dbws, submissionAccess="reader")
    await as_user(client, "kim@example.com")
    assert (await call(client, "getPublicForm", {"viewId": f["form_view"]})).json()["status"] == "ok"
    res = await call(client, "submitFormResponse", {"viewId": f["form_view"], "answers": {"q1": "요청", "q2": "제안"}})
    assert res.status_code == 200, res.text
    assert res.json()["canView"] is True  # 응답 접근 권한(읽기)
    row = await get_record(db, "block", res.json()["pageId"])
    assert row["properties"]["kind"] == [["제안"]]
    assert row["permissions"] == [{"type": "user_permission", "role": "reader", "user_id": dbws["u2"]}]
    assert len(await _rows(db, f["collection"])) == 1


async def test_denied_closed_and_email(client, db, dbws):
    f = await _form(client, dbws)
    await as_user(client, "park@example.com")  # 워크스페이스 멤버가 아니다
    assert (await call(client, "getPublicForm", {"viewId": f["form_view"]})).json()["status"] == "denied"
    assert (await call(client, "submitFormResponse", {"viewId": f["form_view"], "answers": {"q1": "x"}})).status_code == 403
    await as_user(client, "hong@example.com")
    closed = await _form(client, dbws, permission="closed")
    assert (await call(client, "getPublicForm", {"viewId": closed["form_view"]})).json()["status"] == "closed"
    # 편집할 수 있는 사람의 미리 보기는 닫힌 양식도 보인다
    assert (await call(client, "getPublicForm", {"viewId": closed["form_view"], "preview": True})).json()["status"] == "ok"
    res = await call(client, "emailFormResponse", {"viewId": f["form_view"], "pageId": "x"})
    assert res.status_code == 400 and res.json()["message"] == "응답 사본 메일은 아직 보낼 수 없습니다."


async def test_conditional_question(client, db, dbws):
    f = await _form(client, dbws)
    view = await get_record(db, "collection_view", f["form_view"])
    cfg = view["format"]["form_config"]
    cfg["questions"][2]["config"]["condition"] = {"questionId": "q2", "operator": "any", "values": ["버그"]}
    cfg["questions"][2]["config"]["isRequired"] = True
    r = await apply(client, tx(op("collection_view", f["form_view"], ["format", "form_config"], "set", cfg,
                                  space_id=dbws["space"])))
    assert r.status_code == 200
    # 조건이 맞지 않아 숨은 필수 질문은 검사하지 않는다
    res = await call(client, "submitFormResponse", {"viewId": f["form_view"], "answers": {"q1": "a", "q2": "제안"}})
    assert "pageId" in res.json()
    res = await call(client, "submitFormResponse", {"viewId": f["form_view"], "answers": {"q1": "a", "q2": "버그"}})
    assert res.json() == {"errors": {"q3": "이 질문에 답해 주세요."}}


async def test_library(client, db, dbws):
    d = await create_database(client, dbws["space"], dbws["private"], schema={"title": {"name": "이름", "type": "title"}},
                              rows=[{"title": "행"}])
    res = await call(client, "getLibraryPageMeta", {"pageIds": [dbws["private"], d["rows"][0], "없는-페이지"]})
    assert res.status_code == 200
    rm = res.json()["recordMap"]
    assert dbws["private"] in rm["block"] and d["rows"][0] in rm["block"] and d["block"] in rm["block"]
    assert d["collection"] in rm["collection"] and dbws["u1"] in rm["lit_user"]
    await as_user(client, "kim@example.com")  # u1의 개인 페이지는 볼 수 없다
    rm = (await call(client, "getLibraryPageMeta", {"pageIds": [dbws["private"]]})).json()["recordMap"]
    assert dbws["private"] not in rm.get("block", {})
    res = await call(client, "getLibraryMeetingNotes", {"spaceId": dbws["space"]})
    assert res.json()["pageIds"] == []
