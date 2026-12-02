"""게스트 목록·빼기·멤버로 올리기와 게스트의 멤버 요청(원본 workspace.ts getWorkspaceGuests·removeGuest·upgradeGuests,
membership.ts getMembershipRequestState·requestWorkspaceMembership)."""
import pytest

from app.records import permissions
from app.records.permissions import Lookup
from app.records.seed import create_page
from app.records.store import get_record
from tests.db_fixtures import add_permissions, private_page, set_fields
from tests.members_fixtures import add_now, as_user, call, hooks, mws  # noqa: F401
from tests.test_comment_notify import notes


@pytest.fixture
async def gws(client, db, mws):
    """u1 소유자, u2·u3 editor 멤버, u4 비멤버. u1의 개인 페이지 P와 u2의 개인 페이지 Q에 u4 reader."""
    await add_now(db, mws["space"], mws["u2"], "editor")
    await add_now(db, mws["space"], mws["u3"], "editor")
    await db.commit()
    await as_user(client, "park@example.com")
    await call(client, "loadAccountData")  # 한 번 접속해 본 사람이라 lit_user가 있다
    await as_user(client, "hong@example.com")
    p = await private_page(client)
    # add_now로 넣은 멤버는 개인 페이지가 없어 만든다
    q = (await create_page(
        db, space_id=mws["space"], user_id=mws["u2"], parent_id=mws["space"], parent_table="space", title="Q",
        permissions=[{"type": "user_permission", "role": "editor", "user_id": mws["u2"]}],
    ))["id"]
    await db.commit()
    reader = {"type": "user_permission", "role": "reader", "user_id": mws["u4"]}
    await add_permissions(db, p, reader)
    await add_permissions(db, q, dict(reader))
    return {**mws, "P": p, "Q": q}


def _has(block: dict, uid: str) -> bool:
    return any(x.get("user_id") == uid for x in block.get("permissions") or [])


async def test_guests_list(client, gws):
    res = await call(client, "getWorkspaceGuests", {"spaceId": gws["space"]})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["guests"] == [{"userId": gws["u4"], "pageIds": [gws["P"]]}]
    assert gws["Q"] not in body["recordMap"].get("block", {})
    assert gws["u4"] in body["recordMap"]["lit_user"]
    await as_user(client, "kim@example.com")
    assert (await call(client, "getWorkspaceGuests", {"spaceId": gws["space"]})).status_code == 403


async def test_remove_guest(client, db, gws):
    # 공유를 끊은 블록의 "끊기 전" 목록에만 남은 게스트도 빼야 되살리기로 돌아오지 않는다
    owner = {"type": "user_permission", "role": "editor", "user_id": gws["u1"]}
    await set_fields(db, "block", gws["team_home"], permissions_pre_unlink=[
        owner, {"type": "user_permission", "role": "reader", "user_id": gws["u4"]},
    ])
    await as_user(client, "kim@example.com")
    assert (await call(client, "removeGuest", {"spaceId": gws["space"], "userId": gws["u4"]})).status_code == 403
    await as_user(client, "hong@example.com")
    res = await call(client, "removeGuest", {"spaceId": gws["space"], "userId": gws["u4"]})
    assert res.status_code == 200, res.text
    assert res.json()["count"] == 3
    assert gws["Q"] not in res.json()["recordMap"].get("block", {})
    for key, other in (("P", gws["u1"]), ("Q", gws["u2"])):
        block = await get_record(db, "block", gws[key])
        assert not _has(block, gws["u4"]) and _has(block, other)
    assert (await get_record(db, "block", gws["team_home"]))["permissions_pre_unlink"] == [owner]
    assert await permissions.effective_role(Lookup(db), gws["P"], gws["u4"]) == "none"
    res = await call(client, "removeGuest", {"spaceId": gws["space"], "userId": gws["u2"]})
    assert res.status_code == 400
    assert "워크스페이스 멤버는 여기서 뺄 수 없습니다." in res.text


async def test_upgrade_guests(client, db, gws):
    res = await call(client, "upgradeGuests", {"spaceId": gws["space"], "userIds": [gws["u4"]], "role": "restricted_member"})
    assert res.status_code == 400 and "제한 멤버는 지원하지 않습니다." in res.text
    await as_user(client, "kim@example.com")
    assert (await call(client, "upgradeGuests", {"spaceId": gws["space"], "userIds": [gws["u4"]]})).status_code == 403
    await as_user(client, "hong@example.com")
    res = await call(client, "upgradeGuests", {"spaceId": gws["space"], "userIds": ["없는-계정", gws["u4"], gws["u2"]]})
    assert res.status_code == 200, res.text
    assert res.json()["userIds"] == [gws["u4"]]
    space = await get_record(db, "space", gws["space"])
    assert {"type": "user_permission", "role": "editor", "user_id": gws["u4"]}.items() <= next(
        p for p in space["permissions"] if p.get("user_id") == gws["u4"]
    ).items()
    assert next(p for p in space["permissions"] if p.get("user_id") == gws["u2"])["role"] == "editor"
    root = await get_record(db, "user_root", gws["u4"])
    assert root and root["space_views"]
    assert (await get_record(db, "space_view", root["space_views"][-1]))["space_id"] == gws["space"]


async def _state(client, space):
    res = await call(client, "getMembershipRequestState", {"spaceId": space})
    assert res.status_code == 200, res.text
    return res.json()


async def test_membership_request(client, db, gws, hooks):
    await as_user(client, "park@example.com")
    st = await _state(client, gws["space"])
    assert st["guest"] is True and st["canRequest"] is True and st["requested"] is False
    assert st["workspaceName"] == "영업팀"
    hooks.clear()
    res = await call(client, "requestWorkspaceMembership", {"spaceId": gws["space"], "message": "같이 일해요"})
    assert res.status_code == 200, res.text
    rid = res.json()["requestId"]
    assert res.json()["requested"] is True
    [n] = await notes(db, gws["u1"])
    assert n["type"] == "space_member_requested" and n["actor_id"] == gws["u4"]
    assert n["activity"] == {
        "kind": "member", "self": True, "emails": ["park@example.com"], "message": "같이 일해요",
        "request_id_ws": rid, "status": "pending",
    }
    assert hooks and all(origin is None for _, origin in hooks)
    space = await get_record(db, "space", gws["space"])
    [req] = space["settings"]["member_requests"]
    assert req["via"] == "guest" and req["self"] is True and req["requested_by"] == gws["u4"]
    again = await call(client, "requestWorkspaceMembership", {"spaceId": gws["space"]})
    assert again.json() == {"requested": True, "requestId": rid}
    assert len(await notes(db, gws["u1"])) == 1
    assert (await _state(client, gws["space"]))["requested"] is True
    await as_user(client, "hong@example.com")
    res = await call(client, "resolveMemberRequest", {"spaceId": gws["space"], "requestId": rid, "approve": True})
    assert res.status_code == 200, res.text
    assert permissions.is_space_member(await get_record(db, "space", gws["space"]), gws["u4"])
    await as_user(client, "park@example.com")
    assert await _state(client, gws["space"]) == {"guest": False}


async def test_membership_request_rules(client, db, gws):
    space = await get_record(db, "space", gws["space"])
    await set_fields(db, "space", gws["space"], settings={**space["settings"], "allow_guest_member_requests": False})
    await as_user(client, "park@example.com")
    assert (await _state(client, gws["space"]))["canRequest"] is False
    res = await call(client, "requestWorkspaceMembership", {"spaceId": gws["space"]})
    assert res.status_code == 403 and "워크스페이스 소유자가 게스트의 멤버 요청을 꺼 두었습니다." in res.text
    # u3을 멤버에서 빼면 공유받은 것이 없는 사람
    space = await get_record(db, "space", gws["space"])
    await set_fields(db, "space", gws["space"], permissions=[p for p in space["permissions"] if p.get("user_id") != gws["u3"]])
    await as_user(client, "lee@example.com")
    assert await _state(client, gws["space"]) == {"guest": False}
    res = await call(client, "requestWorkspaceMembership", {"spaceId": gws["space"]})
    assert res.status_code == 404 and "워크스페이스를 찾을 수 없습니다." in res.text
    await as_user(client, "kim@example.com")
    res = await call(client, "requestWorkspaceMembership", {"spaceId": gws["space"]})
    assert res.json() == {"requested": False, "member": True}
    await call(client, "signOut")
    client.cookies.clear()
    for name in ("getMembershipRequestState", "requestWorkspaceMembership", "getWorkspaceGuests", "removeGuest", "upgradeGuests"):
        assert (await call(client, name, {"spaceId": gws["space"]})).status_code == 401
