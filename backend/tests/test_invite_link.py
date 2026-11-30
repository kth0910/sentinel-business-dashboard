from sqlalchemy import select

from app.records.store import current_lsn, get_record, records
from tests.members_fixtures import add_now, as_user, call, hooks, mws  # noqa: F401

BAD = "초대 링크가 올바르지 않거나 재설정되었습니다."


async def _code(db, space_id):
    return (await get_record(db, "space", space_id))["invite_link_code"]


def _role(space, user_id):
    for p in space["permissions"]:
        if p.get("user_id") == user_id:
            return p["role"]
    return "none"


async def test_join_by_invite_link(client, db, mws):
    code = await _code(db, mws["space"])
    await as_user(client, "kim@example.com")
    res = await call(client, "joinSpaceByInviteLink", {"code": code})
    assert res.status_code == 200
    space = await get_record(db, "space", mws["space"])
    assert res.json() == {"spaceId": mws["space"], "domain": space["domain"]}
    assert _role(space, mws["u2"]) == "editor"
    data = (await call(client, "loadAccountData")).json()
    assert mws["space"] in data["recordMap"]["space"]


async def test_join_twice_keeps_role(client, db, mws):
    await add_now(db, mws["space"], mws["u2"], "membership_admin")
    code = await _code(db, mws["space"])
    await as_user(client, "kim@example.com")
    res = await call(client, "joinSpaceByInviteLink", {"code": code})
    assert res.status_code == 200
    assert _role(await get_record(db, "space", mws["space"]), mws["u2"]) == "membership_admin"


async def test_reset_invite_link_invalidates_old(client, db, mws):
    old = await _code(db, mws["space"])
    res = await call(client, "resetInviteLink", {"spaceId": mws["space"]})
    assert res.status_code == 200
    new = await _code(db, mws["space"])
    assert new != old and res.json()["code"] == new
    assert mws["space"] in res.json()["recordMap"]["space"]
    await as_user(client, "kim@example.com")
    res = await call(client, "joinSpaceByInviteLink", {"code": old})
    assert res.status_code == 404
    assert BAD in res.text


async def test_disabled_invite_link_refused(client, db, mws):
    res = await call(client, "setInviteLinkEnabled", {"spaceId": mws["space"], "enabled": False})
    assert res.status_code == 200
    space = await get_record(db, "space", mws["space"])
    assert space["settings"]["invite_link_enabled"] is False
    code = space["invite_link_code"]
    await as_user(client, "kim@example.com")
    res = await call(client, "joinSpaceByInviteLink", {"code": code})
    assert res.status_code == 403
    assert "초대 링크가 꺼져 있습니다. 워크스페이스 관리자에게 직접 추가를 요청하세요." in res.text
    assert _role(await get_record(db, "space", mws["space"]), mws["u2"]) == "none"


async def test_invite_link_admin_only(client, db, mws):
    await add_now(db, mws["space"], mws["u2"], "editor")
    await as_user(client, "kim@example.com")
    assert (await call(client, "resetInviteLink", {"spaceId": mws["space"]})).status_code == 403
    res = await call(client, "setInviteLinkEnabled", {"spaceId": mws["space"], "enabled": False})
    assert res.status_code == 403


async def test_join_rejects_blank_or_malformed_code(client, db, mws):
    await as_user(client, "kim@example.com")
    lsn = await current_lsn(db)
    for code in ("", "   ", "abc", "%%%%%%%%%%%%"):
        res = await call(client, "joinSpaceByInviteLink", {"code": code})
        assert res.status_code == 404, code
        assert BAD in res.text
    assert await current_lsn(db) == lsn


async def test_join_requires_login(client, db, mws):
    code = await _code(db, mws["space"])
    await call(client, "signOut")
    client.cookies.clear()
    res = await call(client, "joinSpaceByInviteLink", {"code": code})
    assert res.status_code == 401
