"""멤버 관리 RPC의 브로드캐스트는 origin 없이 나가야 호출자의 탭도 갱신된다."""
from tests.members_fixtures import add_now, as_user, call, hooks, mws  # noqa: F401
from tests.test_team_invite_link import _setup

TAB = {"x-lit-client-id": "tab-1"}


def _assert_no_origin(hooks):
    assert hooks, "브로드캐스트가 한 번도 일어나지 않았다"
    assert [origin for _, origin in hooks] == [None] * len(hooks)


async def test_invite_members(client, mws, hooks):
    res = await call(client, "inviteMembers", {"spaceId": mws["space"], "emails": ["kim@example.com"], "role": "editor"}, TAB)
    assert res.status_code == 200, res.text
    _assert_no_origin(hooks)


async def test_set_member_role(client, db, mws, hooks):
    await add_now(db, mws["space"], mws["u2"], "editor")
    hooks.clear()
    res = await call(client, "setMemberRole", {"spaceId": mws["space"], "userId": mws["u2"], "role": "membership_admin"}, TAB)
    assert res.status_code == 200, res.text
    _assert_no_origin(hooks)


async def test_remove_member(client, db, mws, hooks):
    await add_now(db, mws["space"], mws["u2"], "editor")
    hooks.clear()
    res = await call(client, "removeMember", {"spaceId": mws["space"], "userId": mws["u2"]}, TAB)
    assert res.status_code == 200, res.text
    _assert_no_origin(hooks)


async def test_leave_space(client, db, mws, hooks):
    await add_now(db, mws["space"], mws["u2"], "editor")
    await as_user(client, "kim@example.com")
    hooks.clear()
    res = await call(client, "leaveSpace", {"spaceId": mws["space"]}, TAB)
    assert res.status_code == 200, res.text
    _assert_no_origin(hooks)


async def test_join_space_by_invite_link(client, db, mws, hooks):
    from app.records.store import get_record

    code = (await get_record(db, "space", mws["space"]))["invite_link_code"]
    await as_user(client, "kim@example.com")
    hooks.clear()
    res = await call(client, "joinSpaceByInviteLink", {"code": code}, TAB)
    assert res.status_code == 200, res.text
    _assert_no_origin(hooks)


async def test_set_default_teams(client, mws, hooks):
    res = await call(client, "setDefaultTeams", {"spaceId": mws["space"], "teamIds": [mws["team"]]}, TAB)
    assert res.status_code == 200, res.text
    _assert_no_origin(hooks)


async def test_create_group(client, mws, hooks):
    res = await call(client, "createGroup", {"spaceId": mws["space"], "name": "기획", "memberIds": []}, TAB)
    assert res.status_code == 200, res.text
    _assert_no_origin(hooks)


async def test_join_team_by_invite_link(client, db, mws, hooks):
    await _setup(client, db, mws)
    code = (await call(client, "getTeamInviteLink", {"teamId": mws["team"]})).json()["code"]
    await as_user(client, "lee@example.com")
    hooks.clear()
    res = await call(client, "joinTeamByInviteLink", {"code": code}, TAB)
    assert res.status_code == 200, res.text
    _assert_no_origin(hooks)
