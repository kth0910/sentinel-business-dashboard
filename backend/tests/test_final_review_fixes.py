import itertools
import time

from app.records.store import get_record
from tests.members_fixtures import add_now, as_user, call, hooks, mws  # noqa: F401

REMOVED_MSG = "워크스페이스에서 내보낸 계정은 초대 링크로 다시 참여할 수 없습니다. 워크스페이스 관리자에게 다시 추가를 요청하세요."
_seq = itertools.count(1)


def _role(space, user_id):
    for p in space["permissions"]:
        if p.get("user_id") == user_id:
            return p["role"]
    return "none"


async def _code(db, space_id):
    return (await get_record(db, "space", space_id))["invite_link_code"]


async def _removed(db, space_id):
    return ((await get_record(db, "space", space_id)).get("settings") or {}).get("removed_user_ids") or []


async def test_lookup_invitees_caps_input(client, db, mws):
    emails = [f"user{i}@example.com" for i in range(50000)]
    start = time.monotonic()
    res = await call(client, "lookupInvitees", {"spaceId": mws["space"], "emails": emails})
    elapsed = time.monotonic() - start
    assert res.status_code == 200
    assert len(res.json()["invitees"]) <= 20
    assert elapsed < 2


async def test_removed_member_cannot_rejoin_by_link(client, db, mws):
    await add_now(db, mws["space"], mws["u2"], "editor")
    res = await call(client, "removeMember", {"spaceId": mws["space"], "userId": mws["u2"]})
    assert res.status_code == 200
    assert await _removed(db, mws["space"]) == [mws["u2"]]
    code = await _code(db, mws["space"])
    await as_user(client, "kim@example.com")
    res = await call(client, "joinSpaceByInviteLink", {"code": code})
    assert res.status_code == 403
    assert REMOVED_MSG in res.text
    assert _role(await get_record(db, "space", mws["space"]), mws["u2"]) == "none"


async def test_readded_by_admin_clears_removed_list(client, db, mws):
    await add_now(db, mws["space"], mws["u2"], "editor")
    await call(client, "removeMember", {"spaceId": mws["space"], "userId": mws["u2"]})
    res = await call(client, "inviteMembers", {"spaceId": mws["space"], "emails": ["kim@example.com"]})
    assert res.status_code == 200
    assert await _removed(db, mws["space"]) == []
    assert _role(await get_record(db, "space", mws["space"]), mws["u2"]) == "editor"
    code = await _code(db, mws["space"])
    await as_user(client, "kim@example.com")
    assert (await call(client, "joinSpaceByInviteLink", {"code": code})).status_code == 200


async def test_approved_request_clears_removed_list(client, db, mws):
    await add_now(db, mws["space"], mws["u2"], "editor")
    await add_now(db, mws["space"], mws["u3"], "editor")
    await as_user(client, "hong@example.com")
    await call(client, "removeMember", {"spaceId": mws["space"], "userId": mws["u2"]})
    await as_user(client, "lee@example.com")
    req = (await call(client, "requestMembers", {"spaceId": mws["space"], "emails": ["kim@example.com"]})).json()["request"]
    await as_user(client, "hong@example.com")
    res = await call(client, "resolveMemberRequest", {"spaceId": mws["space"], "requestId": req["id"], "approve": True})
    assert res.status_code == 200
    assert await _removed(db, mws["space"]) == []


async def test_self_leaver_can_rejoin_by_link(client, db, mws):
    await add_now(db, mws["space"], mws["u2"], "editor")
    await as_user(client, "kim@example.com")
    assert (await call(client, "leaveSpace", {"spaceId": mws["space"]})).status_code == 200
    assert await _removed(db, mws["space"]) == []
    code = await _code(db, mws["space"])
    res = await call(client, "joinSpaceByInviteLink", {"code": code})
    assert res.status_code == 200
    assert _role(await get_record(db, "space", mws["space"]), mws["u2"]) == "editor"


async def test_removed_ids_hidden_and_not_writable(client, db, mws):
    await add_now(db, mws["space"], mws["u2"], "editor")
    await add_now(db, mws["space"], mws["u3"], "editor")
    await call(client, "removeMember", {"spaceId": mws["space"], "userId": mws["u3"]})
    await as_user(client, "kim@example.com")
    value = (await call(client, "loadAccountData")).json()["recordMap"]["space"][mws["space"]]["value"]["value"]
    assert "removed_user_ids" not in (value.get("settings") or {})
    await as_user(client, "hong@example.com")
    value = (await call(client, "loadAccountData")).json()["recordMap"]["space"][mws["space"]]["value"]["value"]
    assert value["settings"]["removed_user_ids"] == [mws["u3"]]
    sp, n = mws["space"], next(_seq)
    res = await client.post("/api/rpc/applyChanges", json={"requestId": f"fr{n}", "transactions": [{
        "id": f"ft{n}", "spaceId": sp, "operations": [{
            "pointer": {"table": "space", "id": sp, "spaceId": sp}, "path": ["settings"],
            "command": "update", "args": {"removed_user_ids": []}}]}]})
    assert res.status_code == 403
