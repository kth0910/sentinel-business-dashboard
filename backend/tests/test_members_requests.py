import copy
import itertools

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker

import app.realtime.access
from app.auth.models import User
from app.realtime.access import DbAccess
from app.records.apply import Change
from app.records.store import get_record
from tests.members_fixtures import add_now, as_user, call, hooks, mws  # noqa: F401


_seq = itertools.count(1)


async def _apply(client, space_id, op):
    n = next(_seq)  # 같은 트랜잭션 ID는 다시 보내도 건너뛰므로 호출마다 새 ID
    return await client.post("/api/rpc/applyChanges", json={
        "requestId": f"r{n}", "transactions": [{"id": f"t{n}", "spaceId": space_id, "operations": [op]}],
    })


def _op(space_id, command, args, path=None):
    return {"pointer": {"table": "space", "id": space_id, "spaceId": space_id}, "path": path or [],
            "command": command, "args": args}


async def _request(client, mws, emails=("lee@example.com",)):
    return await call(client, "requestMembers", {"spaceId": mws["space"], "emails": list(emails)})


async def _setup_request(client, db, mws):
    await add_now(db, mws["space"], mws["u2"], "editor")
    await as_user(client, "kim@example.com")
    res = await _request(client, mws)
    assert res.status_code == 200
    return res.json()["request"]


def _role(space, user_id):
    for p in space["permissions"]:
        if p.get("user_id") == user_id:
            return p["role"]
    return None


async def test_member_requests_members(client, db, mws):
    await add_now(db, mws["space"], mws["u2"], "editor")
    await as_user(client, "kim@example.com")
    res = await _request(client, mws)
    assert res.status_code == 200
    req = res.json()["request"]
    assert req["emails"] == ["lee@example.com"]
    assert req["requested_by"] == mws["u2"]
    assert req["id"] and req["created_time"]
    space = await get_record(db, "space", mws["space"])
    assert len(space["settings"]["member_requests"]) == 1


async def test_request_unregistered_email_refused(client, db, mws):
    await add_now(db, mws["space"], mws["u2"], "editor")
    await as_user(client, "kim@example.com")
    before = await db.scalar(select(func.count()).select_from(User))
    res = await _request(client, mws, ["nobody@example.com"])
    assert res.status_code == 400
    assert "등록되지 않은 아이디 또는 이메일입니다: nobody@example.com" in res.text
    space = await get_record(db, "space", mws["space"])
    assert not space["settings"].get("member_requests")
    assert await db.scalar(select(func.count()).select_from(User)) == before


async def test_request_empty_emails_refused(client, db, mws):
    await add_now(db, mws["space"], mws["u2"], "editor")
    await as_user(client, "kim@example.com")
    res = await _request(client, mws, [])
    assert res.status_code == 400
    assert "이메일 주소를 하나 이상 입력하세요." in res.text


async def test_request_needs_membership_and_setting(client, db, mws):
    await as_user(client, "park@example.com")
    assert (await _request(client, mws)).status_code == 403
    await add_now(db, mws["space"], mws["u2"], "editor")
    await as_user(client, "hong@example.com")
    res = await _apply(client, mws["space"], _op(mws["space"], "update", {"allow_member_requests": False}, ["settings"]))
    assert res.status_code == 200, res.text
    await as_user(client, "kim@example.com")
    res = await _request(client, mws)
    assert res.status_code == 403
    assert "워크스페이스 소유자가 멤버 추가 요청을 꺼 두었습니다." in res.text


async def test_resolve_member_request_approve(client, db, mws):
    req = await _setup_request(client, db, mws)
    await as_user(client, "hong@example.com")
    res = await call(client, "resolveMemberRequest", {"spaceId": mws["space"], "requestId": req["id"], "approve": True})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["userIds"] == [mws["u3"]]
    assert body["recordMap"]["lit_user"][mws["u3"]]["value"]["role"] == "reader"
    space = await get_record(db, "space", mws["space"])
    assert _role(space, mws["u3"]) == "editor"
    assert not space["settings"].get("member_requests")


async def test_resolve_member_request_decline(client, db, mws):
    req = await _setup_request(client, db, mws)
    await as_user(client, "hong@example.com")
    res = await call(client, "resolveMemberRequest", {"spaceId": mws["space"], "requestId": req["id"], "approve": False})
    assert res.status_code == 200
    assert res.json()["userIds"] == []
    space = await get_record(db, "space", mws["space"])
    assert _role(space, mws["u3"]) is None
    assert not space["settings"].get("member_requests")


async def test_resolve_requires_admin(client, db, mws):
    req = await _setup_request(client, db, mws)
    res = await call(client, "resolveMemberRequest", {"spaceId": mws["space"], "requestId": req["id"], "approve": True})
    assert res.status_code == 403
    await as_user(client, "hong@example.com")
    res = await call(client, "resolveMemberRequest", {"spaceId": mws["space"], "requestId": "nope", "approve": True})
    assert res.status_code == 404
    assert "요청을 찾을 수 없습니다." in res.text


async def test_space_record_hides_requests_and_link_from_members(client, db, mws, monkeypatch, test_engine):
    await _setup_request(client, db, mws)  # u2가 요청, 지금 로그인은 u2
    rm = (await call(client, "loadAccountData")).json()["recordMap"]
    value = rm["space"][mws["space"]]["value"]["value"]
    assert "invite_link_code" not in value
    assert "member_requests" not in value["settings"]
    stored = await get_record(db, "space", mws["space"])
    assert stored["invite_link_code"] and stored["settings"]["member_requests"]
    snapshot = copy.deepcopy(stored)
    monkeypatch.setattr(app.realtime.access, "SessionLocal", async_sessionmaker(test_engine, expire_on_commit=False))

    async def view(uid):  # 실시간 방송이 보내는 모양
        (out,) = await DbAccess().records([Change("space", stored, mws["space"])], uid)
        return out["value"]

    assert "invite_link_code" not in await view(mws["u2"])
    assert "member_requests" not in (await view(mws["u2"]))["settings"]
    assert stored == snapshot  # 원본은 바뀌지 않는다
    assert await view(mws["u1"]) == stored
    await as_user(client, "hong@example.com")
    rm = (await call(client, "loadAccountData")).json()["recordMap"]
    value = rm["space"][mws["space"]]["value"]["value"]
    assert value["invite_link_code"]
    assert len(value["settings"]["member_requests"]) == 1


async def test_server_settings_not_writable_by_apply_changes(client, db, mws):
    sp = mws["space"]
    for key, val in (("member_requests", []), ("groups", []), ("invite_link_enabled", False)):
        res = await _apply(client, sp, _op(sp, "update", {key: val}, ["settings"]))
        assert res.status_code == 403, key
    res = await _apply(client, sp, _op(sp, "update", {"page_view_analytics": False}, ["settings"]))
    assert res.status_code == 200, res.text


async def test_membership_admin_space_fields(client, db, mws):
    sp = mws["space"]
    await add_now(db, sp, mws["u2"], "membership_admin")
    await as_user(client, "kim@example.com")
    res = await _apply(client, sp, _op(sp, "update", {"restrict_group_creation": True}, ["settings"]))
    assert res.status_code == 200, res.text
    res = await _apply(client, sp, _op(sp, "update", {"page_view_analytics": False}, ["settings"]))
    assert res.status_code == 403
    res = await _apply(client, sp, _op(sp, "update", {"name": "바꾼 이름"}, ["name"]))
    assert res.status_code == 403
