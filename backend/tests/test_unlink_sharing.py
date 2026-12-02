"""공유 상속 끊기·되살리기(restrictPageAccess, restoreInheritedAccess)."""
from app.records.permissions import Lookup, effective_role
from app.records.store import get_record, new_id
from app.sharing.policy import GUESTS_OFF_MESSAGE
from tests.db_fixtures import add_permissions, set_fields, text
from tests.members_fixtures import as_user, call
from tests.share_fixtures import mws, perm, perms_of, sws  # noqa: F401
from tests.test_apply_changes import apply, op, tx

DENIED = "전체 권한이 있는 사람만 공유를 바꿀 수 있습니다."


async def restrict(client, page_id, **body):
    return await call(client, "restrictPageAccess", {"pageId": page_id, **body})


async def restore(client, page_id):
    return await call(client, "restoreInheritedAccess", {"pageId": page_id})


async def _role(db, bid, uid):
    return await effective_role(Lookup(db), bid, uid)


def _people(perms):
    return {(p["type"], p.get("user_id") or p.get("group_id"), p["role"]) for p in perms}


async def _shared(db, w):
    """P에 u2 read_and_write, u3 reader, g1 comment_only."""
    await add_permissions(db, w["P"], perm(w["u2"], "read_and_write"), perm(w["u3"], "reader"),
                          {"type": "group_permission", "group_id": w["g1"], "role": "comment_only"})


async def test_unlink_copies_inherited(client, db, sws):
    w = sws
    p, c, u1, u2, u3, g1 = w["P"], w["C"], w["u1"], w["u2"], w["u3"], w["g1"]
    await _shared(db, w)
    before = await perms_of(db, c)
    res = await restrict(client, c, removeUserId=u3)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["unlinked"] is True and body["permissions"] == 3 and c in body["recordMap"]["block"]
    stored = await get_record(db, "block", c)
    assert _people(stored["permissions"]) == {
        ("user_permission", u1, "editor"), ("user_permission", u2, "read_and_write"), ("group_permission", g1, "comment_only"),
    }
    assert stored["permissions_unlinked"] is True and stored["permissions_pre_unlink"] == before
    assert await _role(db, c, u3) == "none" and await _role(db, p, u3) == "reader"
    # 이미 끊겼고 바꿀 것이 없으면 그대로
    res = await restrict(client, c)
    assert res.status_code == 200 and res.json() == {"unlinked": True, "recordMap": {}}, res.text


async def test_unlink_change_role(client, db, sws):
    w = sws
    c, u1, u2 = w["C"], w["u1"], w["u2"]
    await _shared(db, w)
    res = await restrict(client, c, userId=u2, role="reader")
    assert res.status_code == 200, res.text
    # u2는 g1(comment_only) 멤버라 실제 역할은 comment_only. 바꾼 것은 u2 자신의 항목
    assert ("user_permission", u2, "reader") in _people(await perms_of(db, c))
    assert await _role(db, c, u2) == "comment_only"
    pre = (await get_record(db, "block", c))["permissions_pre_unlink"]
    res = await restrict(client, c, userId=u1, role="reader")  # 보낸 사람 본인은 바꾸지 않는다
    assert res.status_code == 200, res.text
    assert await _role(db, c, u1) == "editor"
    assert (await get_record(db, "block", c))["permissions_pre_unlink"] == pre  # 이미 끊긴 페이지는 처음 목록을 지킨다


async def test_unlink_team_page_private(client, db, sws):
    w = sws
    s, home, u1, u2 = w["space"], w["team_home"], w["u1"], w["u2"]
    t = new_id()
    res = await apply(client, tx(
        op("block", t, [], "set", {"id": t, "type": "page", "properties": {"title": text("팀 하위")}, "parent_id": home,
                                   "parent_table": "block", "alive": True, "space_id": s}, space_id=s),
        op("block", home, ["content"], "listAfter", {"id": t}, space_id=s),
    ))
    assert res.status_code == 200, res.text
    assert await _role(db, t, u2) == "editor"  # 팀 멤버
    res = await restrict(client, t, general="private")
    assert res.status_code == 200, res.text
    perms = await perms_of(db, t)
    assert not [p for p in perms if p["type"] in ("team_permission", "space_permission")]
    assert ("user_permission", u1, "editor") in _people(perms)
    assert await _role(db, t, u1) == "editor" and await _role(db, t, u2) == "none"


async def test_unlink_general_workspace(client, db, sws):
    w = sws
    c, u3 = w["C"], w["u3"]
    await _shared(db, w)
    res = await restrict(client, c, general="workspace", generalRole="reader", removeUserId=u3)
    assert res.status_code == 200, res.text
    perms = await perms_of(db, c)
    assert [p["role"] for p in perms if p["type"] == "space_permission"] == ["reader"]
    assert not [p for p in perms if p.get("user_id") == u3]
    assert await _role(db, c, u3) == "reader"  # 워크스페이스 접근으로


async def test_restore(client, db, sws):
    w = sws
    p, c, u3 = w["P"], w["C"], w["u3"]
    await _shared(db, w)
    before = await perms_of(db, c)
    assert (await restrict(client, c, removeUserId=u3)).status_code == 200
    res = await restore(client, c)
    assert res.status_code == 200, res.text
    assert res.json()["unlinked"] is False and c in res.json()["recordMap"]["block"]
    stored = await get_record(db, "block", c)
    assert (stored.get("permissions") or []) == before
    assert not stored.get("permissions_unlinked") and not stored.get("permissions_pre_unlink")
    assert await _role(db, c, u3) == "reader"
    res = await restore(client, p)
    assert res.status_code == 200 and res.json() == {"unlinked": False, "recordMap": {}}, res.text


async def test_unlink_rules(client, db, sws):
    w = sws
    p, c, u2, u4 = w["P"], w["C"], w["u2"], w["u4"]
    await _shared(db, w)
    await as_user(client, "kim@example.com")  # read_and_write
    for res in (await restrict(client, c, removeUserId=w["u3"]), await restore(client, c)):
        assert res.status_code == 403 and res.json()["message"] == DENIED, res.text
    await as_user(client, "park@example.com")
    for res in (await restrict(client, c), await restore(client, c)):
        assert res.status_code == 404 and res.json()["message"] == "페이지를 찾을 수 없습니다.", res.text
    await call(client, "signOut")
    client.cookies.clear()
    for res in (await restrict(client, c), await restore(client, c)):
        assert res.status_code == 401, res.text

    # 게스트를 막은 워크스페이스: 소유자가 아닌 전체 권한자가 게스트를 넣으면 한국어 이유로 거절
    await set_fields(db, "space", w["space"], disable_guests=True)
    await add_permissions(db, p, perm(u2, "editor"))
    await as_user(client, "kim@example.com")
    res = await restrict(client, c, userId=u4, role="reader")
    assert res.status_code == 403 and res.json()["message"] == GUESTS_OFF_MESSAGE, res.text

    # 휴지통의 페이지
    await set_fields(db, "block", c, alive=False)
    res = await restrict(client, c)
    assert res.status_code == 404, res.text
