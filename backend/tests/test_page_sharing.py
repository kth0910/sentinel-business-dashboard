"""공유 메뉴 읽기(getPageSharing): 사람·그룹 목록, 상속과 공유 끊기, 일반 접근, 보는 사람에 따라 가리는 것."""
from app.records.store import get_record
from tests.db_fixtures import add_permissions, set_fields
from tests.members_fixtures import as_user, call
from tests.share_fixtures import mws, perm, sharing, sws  # noqa: F401

KEYS = {
    "pageId", "myRole", "canManage", "unlinked", "unlinkedFrom", "users", "memberIds", "generalAccess", "restrictedIds",
    "restrictedAddProblem", "groups", "availableGroups", "published", "space", "recordMap",
}


async def _title(db, bid):
    return "".join(d[0] for d in (await get_record(db, "block", bid))["properties"]["title"])


async def _model(client, page_id):
    res = await sharing(client, page_id)
    assert res.status_code == 200, res.text
    return res.json()


async def test_sharing_model(client, db, sws):
    w = sws
    p, u1, u2, u3, u4 = w["P"], w["u1"], w["u2"], w["u3"], w["u4"]
    space = await get_record(db, "space", w["space"])
    m = await _model(client, p)
    assert set(m) == KEYS
    assert m["pageId"] == p and m["myRole"] == "editor" and m["canManage"] is True
    assert m["unlinked"] is False and m["unlinkedFrom"] is None
    assert m["users"] == [{
        "userId": u1, "role": "editor", "sourceId": p, "inherited": False, "isGuest": False, "isRestricted": False,
        "sourceTitle": await _title(db, p),
    }]
    assert m["generalAccess"] == {"kind": "private", "role": "none", "sourceId": None}
    assert m["published"] is None and m["restrictedIds"] == [] and m["restrictedAddProblem"] is None
    assert m["space"] == {"id": space["id"], "name": "영업팀", "domain": space["domain"], "icon": "", "allowPublic": False}
    assert p in m["recordMap"]["block"]

    await add_permissions(db, p, perm(u2, "reader"), perm(u4, "comment_only"))
    m = await _model(client, p)
    assert [(u["userId"], u["role"], u["isGuest"]) for u in m["users"]] == [
        (u1, "editor", False), (u4, "comment_only", True), (u2, "reader", False),
    ]
    assert set(m["memberIds"]) == {u1, u2, u3}
    users = m["recordMap"]["lit_user"]
    assert set(users) == {u1, u2, u3, u4}
    assert users[u2]["value"]["value"]["email"] == "kim@example.com"  # 같은 워크스페이스 멤버

    await as_user(client, "kim@example.com")
    m = await _model(client, p)
    assert m["myRole"] == "reader" and m["canManage"] is False
    u4_rec = m["recordMap"]["lit_user"][u4]["value"]["value"]
    assert u4_rec["name"] == "박민수" and "email" not in u4_rec


async def test_inherited_and_unlinked(client, db, sws):
    w = sws
    p, c, u1, u2 = w["P"], w["C"], w["u1"], w["u2"]
    await add_permissions(db, p, perm(u2, "reader"))
    m = await _model(client, c)
    row = next(u for u in m["users"] if u["userId"] == u2)
    assert row["inherited"] is True and row["sourceId"] == p and row["sourceTitle"] == await _title(db, p)
    assert {b for b in m["recordMap"]["block"]} == {p, c}

    await set_fields(db, "block", c, permissions_unlinked=True, permissions=[perm(u1, "editor")])
    m = await _model(client, c)
    assert [u["userId"] for u in m["users"]] == [u1]
    assert m["users"][0]["inherited"] is False
    assert m["unlinked"] is True
    assert m["unlinkedFrom"] == {"kind": "page", "id": p, "title": await _title(db, p)}
    assert m["generalAccess"] == {"kind": "private", "role": "none", "sourceId": None}


async def test_general_access_kinds(client, db, sws):
    w = sws
    p, home = w["P"], w["team_home"]
    m = await _model(client, home)
    assert m["generalAccess"] == {
        "kind": "team", "role": "editor", "teamId": w["team"], "teamName": "일반", "teamIcon": "🏠", "memberCount": 3,
        "sourceId": home,
    }
    assert w["team"] in m["recordMap"]["team"]

    await add_permissions(db, p, {"type": "space_permission", "role": "comment_only"})
    m = await _model(client, p)
    assert m["generalAccess"] == {"kind": "workspace", "role": "comment_only", "sourceId": p}

    await set_fields(db, "block", p, permissions=[perm(w["u1"], "editor"), {"type": "public_permission", "role": "reader"}])
    m = await _model(client, p)
    assert m["generalAccess"] == {"kind": "private", "role": "none", "sourceId": None}

    # 권한 목록이 없는 공간 직속 페이지: 멤버 모두가 워크스페이스 역할로 본다
    await set_fields(db, "block", p, permissions=[])
    m = await _model(client, p)
    assert m["generalAccess"] == {"kind": "workspace", "role": "read_and_write", "sourceId": p, "implicit": True}


async def test_groups_rows(client, db, sws):
    w = sws
    p, c, g1, u1, u4 = w["P"], w["C"], w["g1"], w["u1"], w["u4"]
    await add_permissions(db, p, {"type": "group_permission", "group_id": g1, "role": "read_and_write"},
                          {"type": "group_permission", "group_id": "지운그룹", "role": "editor"})
    m = await _model(client, p)
    assert m["groups"] == [{
        "groupId": g1, "name": "영업 1팀", "memberCount": 1, "role": "read_and_write", "sourceId": p, "inherited": False,
    }]
    assert m["availableGroups"] == [{"groupId": g1, "name": "영업 1팀", "memberCount": 1}]

    # 하위 페이지만 공유받은 게스트: 멤버 디렉터리·그룹 목록과 읽을 수 없는 부모는 받지 않는다
    await add_permissions(db, c, perm(u4, "reader"))
    await as_user(client, "park@example.com")
    m = await _model(client, c)
    assert m["myRole"] == "reader"
    assert m["availableGroups"] == [] and m["memberIds"] == []
    assert c in m["recordMap"]["block"] and p not in m["recordMap"]["block"]
    assert set(m["recordMap"]["lit_user"]) == {u1, u4}
    assert "email" not in m["recordMap"]["lit_user"][u1]["value"]["value"]
    inherited = next(u for u in m["users"] if u["userId"] == u1)
    assert inherited["sourceId"] == p and inherited["sourceTitle"] == ""  # 읽을 수 없는 부모의 제목은 보내지 않는다


async def test_sharing_requires_access(client, db, sws):
    w = sws
    await as_user(client, "lee@example.com")  # 멤버지만 u1의 개인 페이지는 공유받지 않았다
    res = await sharing(client, w["P"])
    assert res.status_code == 404 and res.json()["message"] == "페이지를 찾을 수 없습니다.", res.text
    res = await call(client, "getPageSharing", {})
    assert res.status_code == 404, res.text
    await call(client, "signOut")
    client.cookies.clear()
    res = await sharing(client, w["P"])
    assert res.status_code == 401, res.text
