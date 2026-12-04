"""템플릿 갤러리 RPC(원본 api/modules/templates.ts): 목록·미리 보기·추가·적용·평가·추가한 템플릿."""
import pytest

from app.records.store import get_record
from app.templates.catalog import TEMPLATES
from app.templates.gallery import GALLERY_SPACE_ID
from tests.db_fixtures import create_database, dbws, private_page, text  # noqa: F401  (dbws 픽스처)
from tests.members_fixtures import as_user, call, mws  # noqa: F401  (mws 픽스처)
from tests.test_apply_changes import apply, op, tx


def _value(rm: dict, table: str, id: str) -> dict:
    return rm[table][id]["value"]["value"]


async def _space_view(client) -> dict:
    rm = (await call(client, "loadAccountData")).json()["recordMap"]
    return next(e["value"]["value"] for e in rm["space_view"].values())


async def _tree(db, root_id: str) -> list[dict]:
    """저장된 페이지 트리(블록, 데이터베이스는 행까지)."""
    out, queue = [], [root_id]
    while queue:
        b = await get_record(db, "block", queue.pop(0))
        if not b or not b.get("alive"):
            continue
        out.append(b)
        queue += b.get("content") or []
        if b.get("collection_id"):
            from app.databases.common import rows_of

            queue += [r["id"] for r in await rows_of(db, b["collection_id"])]
    return out


# ---------- 목록·미리 보기 ----------

async def test_list_templates(client, mws):
    res = await call(client, "listTemplates")
    assert res.status_code == 200
    items = res.json()["templates"]
    assert [t["id"] for t in items] == [t.id for t in TEMPLATES]
    meeting = items[0]
    assert meeting["name"] == "회의록" and meeting["category"] == "work" and meeting["featured"] is True
    assert meeting["creator"] == "Sentinel Workspace" and meeting["adds"] == 0 and meeting["rating"] is None
    assert meeting["reviews"] == 0 and meeting["added"] is False and isinstance(meeting["updatedTime"], int)
    # 썸네일 요약: 데이터베이스 템플릿은 열·행, 페이지 템플릿은 앞쪽 블록
    db = meeting["outline"]["db"]
    assert db["name"] == "회의록" and [c["name"] for c in db["columns"]] == ["이름", "날짜", "종류", "태그"]
    assert db["rows"][0]["cells"][0] == "주간 회의"
    todo = next(t for t in items if t["id"] == "todo-list")
    assert todo["outline"]["blocks"][0]["t"] == "callout"
    assert any(b["t"] == "to_do" and b["c"] for b in todo["outline"]["blocks"])
    # 같은 템플릿은 늘 같은 미리 보기 ID
    again = (await call(client, "listTemplates")).json()["templates"]
    assert again[0]["pageId"] == meeting["pageId"]


async def test_template_rpcs_require_login(client):
    for name in ("listTemplates", "getTemplatePreview", "getTemplate", "getAddedTemplates", "reviewTemplate",
                 "getTemplateReviews", "applyTemplateToDatabase"):
        assert (await call(client, name, {"templateId": "meeting-notes"})).status_code == 401, name


async def test_preview_is_read_only_records(client, mws):
    res = await call(client, "getTemplatePreview", {"templateId": "team-wiki"})
    assert res.status_code == 200
    data = res.json()
    rm = data["recordMap"]
    root = _value(rm, "block", data["pageId"])
    assert root["properties"]["title"] == [["팀 위키"]] and root["space_id"] == GALLERY_SPACE_ID
    assert all(e["value"]["role"] == "reader" for e in rm["block"].values())
    children = [_value(rm, "block", c) for c in root["content"]]
    assert [c["properties"]["title"] for c in children if c["type"] == "page"][0] == [["온보딩"]]


async def test_preview_not_stored(client, db, mws):
    data = (await call(client, "getTemplatePreview", {"templateId": "meeting-notes"})).json()
    assert await get_record(db, "block", data["pageId"]) is None
    rm = data["recordMap"]
    col = next(e["value"]["value"] for e in rm["collection"].values())
    assert col["schema"]["mTyp"]["options"][0]["value"] == "스탠드업"
    assert len(rm["collection_view"]) == 2
    assert any(u["value"]["value"]["name"] == "Sentinel Workspace" for u in rm["lit_user"].values())


async def test_unknown_template(client, mws):
    res = await call(client, "getTemplatePreview", {"templateId": "없는"})
    assert res.status_code == 404 and res.json()["message"] == "템플릿을 찾을 수 없습니다."


# ---------- 추가(getTemplate) ----------

async def test_get_template_into_private(client, db, mws):
    res = await call(client, "getTemplate", {"templateId": "meeting-notes", "spaceId": mws["space"]})
    assert res.status_code == 200, res.text
    page_id = res.json()["pageId"]
    root = await get_record(db, "block", page_id)
    assert root["type"] == "collection_view_page" and root["parent_table"] == "space"
    assert root["permissions"] == [{"type": "user_permission", "role": "editor", "user_id": mws["u1"]}]
    assert (await _space_view(client))["private_pages"][0] == page_id
    col = await get_record(db, "collection", root["collection_id"])
    assert col["parent_id"] == page_id and col["space_id"] == mws["space"]
    tree = await _tree(db, page_id)
    rows = [b for b in tree if b.get("parent_table") == "collection"]
    assert {r["properties"]["title"][0][0] for r in rows} == {"주간 회의", "4분기 기획", "디자인 리뷰"}
    # 행 본문(안건·메모·할 일)도 복사된다
    assert any(b["type"] == "to_do" for b in tree)
    assert res.json()["recordMap"]["block"][page_id]
    # 다시 목록을 보면 추가 수와 "추가함"이 바뀐다
    meeting = (await call(client, "listTemplates")).json()["templates"][0]
    assert meeting["adds"] == 1 and meeting["added"] is True


async def test_get_template_into_page(client, db, dbws):
    parent = dbws["private"]
    res = await call(client, "getTemplate", {"templateId": "team-wiki", "spaceId": dbws["space"],
                                             "parent": {"kind": "page", "pageId": parent}})
    assert res.status_code == 200, res.text
    page_id = res.json()["pageId"]
    root = await get_record(db, "block", page_id)
    assert root["parent_id"] == parent and root["parent_table"] == "block" and not root.get("permissions")
    assert (await get_record(db, "block", parent))["content"][-1] == page_id
    titles = [b["properties"]["title"][0][0] for b in await _tree(db, page_id) if b["type"] == "page"]
    assert titles[:2] == ["팀 위키", "온보딩"]


async def test_get_template_non_member_or_unwritable(client, db, dbws):
    # 멤버가 아닌 사람(u4)
    await as_user(client, "park@example.com")
    res = await call(client, "getTemplate", {"templateId": "todo-list", "spaceId": dbws["space"]})
    assert res.status_code == 403
    # 다른 사람의 개인 페이지 안에는 넣을 수 없다
    await as_user(client, "kim@example.com")
    res = await call(client, "getTemplate", {"templateId": "todo-list", "spaceId": dbws["space"],
                                             "parent": {"kind": "page", "pageId": dbws["private"]}})
    assert res.status_code == 403
    # 실패한 추가는 세지 않는다
    assert (await call(client, "listTemplates")).json()["templates"][2]["adds"] == 0


async def test_apply_to_blank_page(client, db, mws):
    page = await private_page(client)
    # 환영 페이지는 내용이 있다 → 빈 페이지가 아니다
    res = await call(client, "getTemplate", {"templateId": "todo-list", "spaceId": mws["space"], "applyTo": page})
    assert res.status_code == 400 and res.json()["message"] == "빈 페이지에만 템플릿을 적용할 수 있습니다."
    # 제목만 있는 새 페이지(빈 텍스트 블록 하나)
    from app.records.store import new_id

    sv = await _space_view(client)
    pid, tid = new_id(), new_id()
    sid = mws["space"]
    r = await apply(client, tx(
        op("block", pid, [], "set", {"id": pid, "type": "page", "properties": {"title": text("내 할 일")}, "content": [tid],
                                      "parent_id": sid, "parent_table": "space", "alive": True, "space_id": sid,
                                      "permissions": [{"type": "user_permission", "role": "editor", "user_id": mws["u1"]}]}, space_id=sid),
        op("block", tid, [], "set", {"id": tid, "type": "text", "parent_id": pid, "parent_table": "block", "alive": True,
                                      "space_id": sid}, space_id=sid),
        op("space_view", sv["id"], ["private_pages"], "listAfter", {"id": pid}, space_id=sid),
    ))
    assert r.status_code == 200, r.text
    res = await call(client, "getTemplate", {"templateId": "todo-list", "spaceId": sid, "applyTo": pid})
    assert res.status_code == 200, res.text
    assert res.json()["pageId"] == pid
    root = await get_record(db, "block", pid)
    assert root["properties"]["title"] == [["내 할 일"]]  # 적어 둔 제목은 그대로
    assert root["format"]["page_icon"] == "✅"
    assert root["permissions"] == [{"type": "user_permission", "role": "editor", "user_id": mws["u1"]}]
    assert (await get_record(db, "block", tid))["alive"] is False
    kids = [await get_record(db, "block", c) for c in root["content"]]
    assert kids[0]["type"] == "callout" and sum(1 for k in kids if k["type"] == "to_do") == 8


# ---------- 데이터베이스에 적용 ----------

async def test_apply_template_to_empty_database(client, db, dbws):
    d = await create_database(client, dbws["space"], dbws["private"])
    res = await call(client, "applyTemplateToDatabase", {"templateId": "project-tracker", "blockId": d["block"]})
    assert res.status_code == 200, res.text
    out = res.json()
    block = await get_record(db, "block", d["block"])
    assert block["type"] == "collection_view" and block["collection_id"] == out["collectionId"]
    assert block["format"]["collection_pointer"]["id"] == out["collectionId"]
    col = await get_record(db, "collection", out["collectionId"])
    assert col["parent_id"] == d["block"] and col["schema"]["pSta"]["type"] == "status"
    assert [o["value"] for o in col["schema"]["pSta"]["options"]] == ["시작 전", "진행 중", "완료"]
    views = [await get_record(db, "collection_view", v) for v in block["view_ids"]]
    assert [v["type"] for v in views] == ["board", "table"] and views[0]["query2"]["group_by"] == "pSta"
    from app.databases.common import rows_of

    assert len(await rows_of(db, out["collectionId"])) == 4
    # 원래의 빈 데이터 소스와 보기는 지운다
    assert (await get_record(db, "collection", d["collection"]))["alive"] is False
    assert (await get_record(db, "collection_view", d["view"]))["alive"] is False


async def test_apply_template_to_database_rules(client, db, dbws):
    full = await create_database(client, dbws["space"], dbws["private"], rows=[{"title": "행"}])
    res = await call(client, "applyTemplateToDatabase", {"templateId": "project-tracker", "blockId": full["block"]})
    assert res.status_code == 400 and res.json()["message"] == "빈 데이터베이스에만 템플릿을 적용할 수 있습니다."
    empty = await create_database(client, dbws["space"], dbws["private"])
    res = await call(client, "applyTemplateToDatabase", {"templateId": "todo-list", "blockId": empty["block"]})
    assert res.status_code == 400 and res.json()["message"] == "이 템플릿에는 데이터베이스가 없습니다."
    # 읽기만 할 수 있는 사람(개인 페이지라 u2는 볼 수도 없다)
    await as_user(client, "kim@example.com")
    res = await call(client, "applyTemplateToDatabase", {"templateId": "project-tracker", "blockId": empty["block"]})
    assert res.status_code == 403


async def test_apply_template_keeps_database_name(client, db, dbws):
    from tests.db_fixtures import set_fields

    d = await create_database(client, dbws["space"], dbws["private"])
    await set_fields(db, "collection", d["collection"], name=[["우리 팀 일정"]])
    out = (await call(client, "applyTemplateToDatabase", {"templateId": "roadmap", "blockId": d["block"]})).json()
    assert (await get_record(db, "collection", out["collectionId"]))["name"] == [["우리 팀 일정"]]


# ---------- 평가·추가한 템플릿 ----------

async def test_reviews(client, db, mws):
    res = await call(client, "reviewTemplate", {"templateId": "journal", "rating": 5})
    assert res.status_code == 403  # 추가하기 전에는 평가할 수 없다
    reviews = (await call(client, "getTemplateReviews", {"templateId": "journal"})).json()
    assert reviews == {"reviews": [], "histogram": [0, 0, 0, 0, 0], "mine": None, "canReview": False}
    assert (await call(client, "getTemplate", {"templateId": "journal", "spaceId": mws["space"]})).status_code == 200
    assert (await call(client, "getTemplateReviews", {"templateId": "journal"})).json()["canReview"] is True
    res = await call(client, "reviewTemplate", {"templateId": "journal", "rating": 0})
    assert res.status_code == 400 and res.json()["message"] == "별점을 골라 주세요."
    res = await call(client, "reviewTemplate", {"templateId": "journal", "rating": 4, "text": "가" * 1501})
    assert res.status_code == 400
    res = await call(client, "reviewTemplate", {"templateId": "journal", "rating": 4, "title": "좋아요", "text": "잘 씁니다"})
    assert res.status_code == 200
    again = await call(client, "reviewTemplate", {"templateId": "journal", "rating": 1})
    assert again.status_code == 409
    data = (await call(client, "getTemplateReviews", {"templateId": "journal"})).json()
    assert data["histogram"] == [0, 0, 0, 1, 0] and data["canReview"] is False
    assert data["mine"]["name"] == "홍길동" and data["mine"]["title"] == "좋아요"
    journal = next(t for t in (await call(client, "listTemplates")).json()["templates"] if t["id"] == "journal")
    assert journal["rating"] == 4 and journal["reviews"] == 1


async def test_added_templates(client, db, mws):
    first = (await call(client, "getTemplate", {"templateId": "roadmap", "spaceId": mws["space"]})).json()["pageId"]
    (await call(client, "getTemplate", {"templateId": "journal", "spaceId": mws["space"]}))
    second = (await call(client, "getTemplate", {"templateId": "roadmap", "spaceId": mws["space"]})).json()["pageId"]
    data = (await call(client, "getAddedTemplates")).json()
    assert [a["templateId"] for a in data["added"]] == ["roadmap", "journal"]
    roadmap = data["added"][0]
    assert roadmap["times"] == 2 and roadmap["pageId"] == second and roadmap["spaceId"] == mws["space"]
    assert roadmap["myRating"] is None and second in data["recordMap"]["block"] and first != second
    # 다른 사람은 내 추가 기록을 보지 않는다
    await as_user(client, "kim@example.com")
    assert (await call(client, "getAddedTemplates")).json()["added"] == []


@pytest.mark.parametrize("template_id", [t.id for t in TEMPLATES])
async def test_every_template_can_be_added(client, db, mws, template_id):
    res = await call(client, "getTemplate", {"templateId": template_id, "spaceId": mws["space"]})
    assert res.status_code == 200, res.text
