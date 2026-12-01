import pytest

from tests.members_fixtures import add_now, as_user, call, hooks, mws  # noqa: F401
from tests.test_comment_notify import notes

U4 = "park@example.com"


@pytest.fixture
async def mr(db, mws):
    await add_now(db, mws["space"], mws["u2"], "editor")
    await add_now(db, mws["space"], mws["u3"], "membership_admin")
    await db.commit()
    return mws


async def request(client, space) -> str:
    res = await call(client, "requestMembers", {"spaceId": space, "emails": [U4]})
    assert res.status_code == 200, res.text
    return res.json()["request"]["id"]


async def test_request_notifies_admins(client, db, mr, hooks):
    await as_user(client, "kim@example.com")
    hooks.clear()
    rid = await request(client, mr["space"])
    for admin in (mr["u1"], mr["u3"]):
        [n] = await notes(db, admin)
        assert n["type"] == "space_member_requested" and n["actor_id"] == mr["u2"]
        assert n["activity"] == {"kind": "member", "emails": [U4], "request_id_ws": rid}
    assert await notes(db, mr["u2"]) == []
    assert hooks and all(origin is None for _, origin in hooks)


@pytest.mark.parametrize("approve", [True, False])
async def test_resolve_updates_items(client, db, mr, approve):
    await as_user(client, "kim@example.com")
    rid = await request(client, mr["space"])
    await as_user(client, "hong@example.com")
    res = await call(client, "resolveMemberRequest", {"spaceId": mr["space"], "requestId": rid, "approve": approve})
    assert res.status_code == 200, res.text
    status = "approved" if approve else "denied"
    for admin in (mr["u1"], mr["u3"]):
        [n] = await notes(db, admin)
        assert n["activity"]["status"] == status and n["activity"]["resolved_by_id"] == mr["u1"]
    [g] = await notes(db, mr["u2"])
    assert g["type"] == "access_granted"
    assert g["activity"] == {"kind": "member_request", "status": status, "emails": [U4]}


async def test_admin_own_request_no_self_notice(client, db, mr):
    rid = await request(client, mr["space"])
    assert await notes(db, mr["u1"]) == []
    await call(client, "resolveMemberRequest", {"spaceId": mr["space"], "requestId": rid, "approve": True})
    assert await notes(db, mr["u1"]) == []
    [n] = await notes(db, mr["u3"])
    assert n["activity"]["status"] == "approved"
