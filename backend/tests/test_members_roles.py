from app.records.permissions import Lookup, record_role
from app.records.store import get_record
from tests.members_fixtures import add_now, as_user, call, hooks, mws  # noqa: F401

LAST_OWNER = "워크스페이스에는 소유자가 한 명 이상 있어야 합니다."


def _role(space, user_id):
    for p in space["permissions"]:
        if p.get("user_id") == user_id:
            return p["role"]
    return None


async def _set(client, mws, user, role):
    return await call(client, "setMemberRole", {"spaceId": mws["space"], "userId": user, "role": role})


async def _assert_detached(client, db, mws, user_id, email, space_before_views):
    space = await get_record(db, "space", mws["space"])
    assert _role(space, user_id) is None
    root = await get_record(db, "user_root", user_id)
    assert mws["space"] in root["left_spaces"]
    for sv_id in space_before_views:
        sv = await get_record(db, "space_view", sv_id)
        assert sv["alive"] is False
        assert sv_id not in root["space_views"]
    team = await get_record(db, "team", mws["team"])
    assert all(m["user_id"] != user_id for m in team["membership"])
    await as_user(client, email)
    rm = (await call(client, "loadAccountData")).json()["recordMap"]
    assert mws["space"] not in rm.get("space", {})
    page = (await call(client, "loadPage", {"pageId": mws["team_home"]})).json()
    assert mws["team_home"] not in (page.get("recordMap") or {}).get("block", {})


async def _views_of(db, user_id):
    root = await get_record(db, "user_root", user_id)
    return list(root["space_views"])


async def test_set_member_role_by_owner(client, db, mws):
    await add_now(db, mws["space"], mws["u2"], "editor")
    res = await _set(client, mws, mws["u2"], "membership_admin")
    assert res.status_code == 200
    space = res.json()["recordMap"]["space"][mws["space"]]["value"]["value"]
    assert _role(space, mws["u2"]) == "membership_admin"


async def test_membership_admin_cannot_touch_owners(client, db, mws):
    await add_now(db, mws["space"], mws["u2"], "membership_admin")
    await add_now(db, mws["space"], mws["u3"], "editor")
    await as_user(client, "kim@example.com")
    assert (await _set(client, mws, mws["u1"], "editor")).status_code == 403
    assert (await _set(client, mws, mws["u3"], "owner")).status_code == 403
    assert (await _set(client, mws, mws["u3"], "membership_admin")).status_code == 200


async def test_editor_cannot_change_roles(client, db, mws):
    await add_now(db, mws["space"], mws["u2"], "editor")
    await add_now(db, mws["space"], mws["u3"], "editor")
    await as_user(client, "kim@example.com")
    assert (await _set(client, mws, mws["u3"], "membership_admin")).status_code == 403


async def test_last_owner_cannot_be_demoted(client, db, mws):
    await add_now(db, mws["space"], mws["u2"], "editor")
    res = await _set(client, mws, mws["u1"], "editor")
    assert res.status_code == 400 and res.json()["message"] == LAST_OWNER
    assert (await _set(client, mws, mws["u2"], "owner")).status_code == 200
    assert (await _set(client, mws, mws["u1"], "editor")).status_code == 200


async def test_set_role_of_non_member_404(client, mws):
    res = await _set(client, mws, mws["u4"], "editor")
    assert res.status_code == 404 and res.json()["message"] == "워크스페이스 멤버가 아닙니다."


async def test_remove_member_detaches(client, db, mws):
    await add_now(db, mws["space"], mws["u2"], "editor")
    views = await _views_of(db, mws["u2"])
    res = await call(client, "removeMember", {"spaceId": mws["space"], "userId": mws["u2"]})
    assert res.status_code == 200 and "recordMap" in res.json()
    await _assert_detached(client, db, mws, mws["u2"], "kim@example.com", views)
    rm = (await call(client, "fetchRecords", {"requests": [{"pointer": {"table": "lit_user", "id": mws["u1"]}, "version": -1}]})).json()
    text = str(rm)
    assert "lit_user" in text and mws["u1"] in text and "hong@example.com" not in text


async def test_cannot_remove_last_owner(client, db, mws):
    await add_now(db, mws["space"], mws["u2"], "membership_admin")
    await as_user(client, "kim@example.com")
    res = await call(client, "removeMember", {"spaceId": mws["space"], "userId": mws["u1"]})
    assert res.status_code == 403
    await as_user(client, "hong@example.com")
    res = await call(client, "removeMember", {"spaceId": mws["space"], "userId": mws["u1"]})
    assert res.status_code == 400 and res.json()["message"] == LAST_OWNER


async def test_remove_member_broadcasts_dead_sidebar(client, db, mws, hooks):
    await add_now(db, mws["space"], mws["u2"], "editor")
    sv_id = (await _views_of(db, mws["u2"]))[0]
    hooks.clear()
    await call(client, "removeMember", {"spaceId": mws["space"], "userId": mws["u2"]})
    changes = [c for batch, _ in hooks for c in batch]
    sv = [c for c in changes if c.table == "space_view" and c.record["id"] == sv_id]
    assert sv and sv[-1].record["alive"] is False
    spaces = [c for c in changes if c.table == "space"]
    assert spaces
    assert await record_role(Lookup(db), "space", spaces[-1].record, mws["u2"]) == "none"


async def test_leave_space(client, db, mws):
    await add_now(db, mws["space"], mws["u2"], "editor")
    views = await _views_of(db, mws["u2"])
    await as_user(client, "kim@example.com")
    res = await call(client, "leaveSpace", {"spaceId": mws["space"]})
    assert res.status_code == 200 and res.json() == {}
    await _assert_detached(client, db, mws, mws["u2"], "kim@example.com", views)


async def test_last_owner_cannot_leave_with_others(client, db, mws):
    await add_now(db, mws["space"], mws["u2"], "editor")
    res = await call(client, "leaveSpace", {"spaceId": mws["space"]})
    assert res.status_code == 400
    assert res.json()["message"] == "나가기 전에 다른 사람을 워크스페이스 소유자로 지정하세요."
    await as_user(client, "park@example.com")
    assert (await call(client, "leaveSpace", {"spaceId": mws["space"]})).status_code == 403


async def test_rejoin_after_leave(client, db, mws):
    await add_now(db, mws["space"], mws["u2"], "editor")
    old = await _views_of(db, mws["u2"])
    await as_user(client, "kim@example.com")
    await call(client, "leaveSpace", {"spaceId": mws["space"]})
    await as_user(client, "hong@example.com")
    res = await call(client, "inviteMembers", {"spaceId": mws["space"], "emails": ["kim@example.com"], "role": "editor"})
    assert res.status_code == 200
    views = await _views_of(db, mws["u2"])
    new = [v for v in views if v not in old]
    assert len(new) == 1
    assert (await get_record(db, "space_view", new[0]))["alive"] is True
    await as_user(client, "kim@example.com")
    rm = (await call(client, "loadAccountData")).json()["recordMap"]
    assert mws["space"] in rm["space"]
