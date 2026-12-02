"""페이지 접근·편집 요청과 받은 편지함 승인(원본 requests.ts의 페이지 부분)."""
from app.notifications.requests import page_approvers
from app.records.permissions import Lookup, effective_role
from app.records.store import get_record
from app.sharing.policy import GUESTS_OFF_MESSAGE
from tests.db_fixtures import add_permissions, set_fields
from tests.share_fixtures import as_user, call, hooks, mws, perm, sws  # noqa: F401
from tests.test_comment_notify import notes


async def _state(client, page_id):
    return (await call(client, "getPageAccessState", {"pageId": page_id})).json()


async def _role(db, page_id, uid):
    return await effective_role(Lookup(db), page_id, uid)


async def _space_settings(db, space_id, **kw):
    sp = await get_record(db, "space", space_id)
    await set_fields(db, "space", space_id, settings={**(sp.get("settings") or {}), **kw})


async def test_access_state(client, db, sws):
    p = sws["P"]
    await add_permissions(db, p, perm(sws["u2"], "reader"))
    await as_user(client, "lee@example.com")
    s = await _state(client, p)
    assert s["state"] == "no_access" and s["isMember"] is True and s["workspaceName"] == "영업팀"
    assert s["canRequest"] is True and s["loggedIn"] is True and s["requested"] is False
    await as_user(client, "park@example.com")
    s = await _state(client, p)
    assert s["isMember"] is False and s["workspaceName"] is None and s["canRequest"] is True
    await _space_settings(db, sws["space"], allow_access_requests=False)
    s = await _state(client, p)
    assert s["requestsDisabled"] is True and s["canRequest"] is False
    await as_user(client, "lee@example.com")
    s = await _state(client, p)
    assert s["canRequest"] is True and s["requestsDisabled"] is False
    await as_user(client, "kim@example.com")
    s = await _state(client, p)
    assert s == {"state": "ok", "role": "reader", "inTrash": False, "canRequestEdit": True, "editRequested": False}
    await as_user(client, "hong@example.com")
    assert (await _state(client, p))["canRequestEdit"] is False
    assert await _state(client, "없는-페이지") == {"state": "missing"}
    assert await _state(client, "../x") == {"state": "missing"}


async def test_request_and_approve(client, db, sws, hooks):
    p = sws["P"]
    await as_user(client, "lee@example.com")
    res = (await call(client, "requestPageAccess", {"pageId": p, "message": " 보고 싶어요 "})).json()
    assert res["requested"] is True
    [n] = await notes(db, sws["u1"])
    assert n["type"] == "access_requested" and n["navigable_block_id"] == p and n["actor_id"] == sws["u3"]
    a = n["activity"]
    assert a["kind"] == "page_access" and a["message"] == "보고 싶어요" and a["requested_role"] == "reader"
    assert a["status"] == "pending" and a["external"] is False and a["request_id"] == res["requestId"]
    again = (await call(client, "requestPageAccess", {"pageId": p})).json()
    assert again == {"requested": True, "requestId": res["requestId"], "already": True}
    assert (await call(client, "getMyAccessRequests", {"spaceId": sws["space"]})).json() == {"teamIds": [], "pageIds": [p]}
    assert (await _state(client, p))["requested"] is True

    await as_user(client, "hong@example.com")
    rid = res["requestId"]
    out = (await call(client, "decideAccessRequest", {"requestId": rid, "approve": True, "role": "comment_only"})).json()
    assert out == {"status": "approved", "role": "comment_only", "requestId": rid}
    assert await _role(db, p, sws["u3"]) == "comment_only"
    [g] = await notes(db, sws["u3"])
    assert g["type"] == "access_granted"
    assert g["activity"] == {"page_id": p, "role": "comment_only", "kind": "page_access", "request_id_resolved": rid}
    [n] = await notes(db, sws["u1"])
    assert n["activity"]["status"] == "approved" and n["activity"]["granted_role"] == "comment_only"
    await as_user(client, "lee@example.com")
    assert (await call(client, "getMyAccessRequests", {"spaceId": sws["space"]})).json() == {"teamIds": [], "pageIds": []}

    # 이미 승인한 요청의 역할 바꾸기("Change")
    await as_user(client, "hong@example.com")
    out = (await call(client, "decideAccessRequest", {"requestId": rid, "approve": True, "role": "reader"})).json()
    assert out == {"status": "approved", "role": "reader", "requestId": rid}
    assert await _role(db, p, sws["u3"]) == "reader"
    same = (await call(client, "decideAccessRequest", {"requestId": rid, "approve": True, "role": "reader"})).json()
    assert same["already"] is True
    # 페이지 역할이 아닌 값으로는 바꾸지 않고, 알림도 다시 가지 않는다
    bad = (await call(client, "decideAccessRequest", {"requestId": rid, "approve": True, "role": "owner"})).json()
    assert bad["already"] is True and bad["role"] == "reader"
    assert len(await notes(db, sws["u3"])) == 2


async def test_guest_approve_policy(client, db, sws):
    """밖 사람(u4) 요청: 게스트를 막은 워크스페이스에서는 소유자가 아닌 전체 권한자가 승인할 수 없다."""
    p = sws["P"]
    await add_permissions(db, p, perm(sws["u2"], "editor"))
    await as_user(client, "park@example.com")
    res = (await call(client, "requestPageAccess", {"pageId": p})).json()
    rid = res["requestId"]
    [n] = [x for x in await notes(db, sws["u2"]) if x["type"] == "access_requested"]
    assert n["activity"]["external"] is True
    await set_fields(db, "space", sws["space"], disable_guests=True)
    await as_user(client, "kim@example.com")
    r = await call(client, "decideAccessRequest", {"requestId": rid, "approve": True})
    assert r.status_code == 403 and r.json()["message"] == GUESTS_OFF_MESSAGE
    assert await _role(db, p, sws["u4"]) == "none"
    # 소유자는 게스트 금지의 예외라 승인할 수 있다
    await as_user(client, "hong@example.com")
    out = (await call(client, "decideAccessRequest", {"requestId": rid, "approve": True})).json()
    assert out == {"status": "approved", "role": "reader", "requestId": rid}
    assert await _role(db, p, sws["u4"]) == "reader"


async def test_edit_request(client, db, sws):
    p = sws["P"]
    await add_permissions(db, p, perm(sws["u2"], "reader"))
    await as_user(client, "kim@example.com")
    res = (await call(client, "requestPageAccess", {"pageId": p, "kind": "edit"})).json()
    [n] = await notes(db, sws["u1"])
    assert n["activity"]["kind"] == "page_edit" and n["activity"]["requested_role"] == "read_and_write"
    assert "message" not in n["activity"]
    assert (await _state(client, p))["editRequested"] is True
    await as_user(client, "hong@example.com")
    out = (await call(client, "decideAccessRequest", {"requestId": res["requestId"], "approve": True})).json()
    assert out["role"] == "read_and_write"
    assert await _role(db, p, sws["u2"]) == "read_and_write"


async def test_request_rules(client, db, sws):
    p, c = sws["P"], sws["C"]
    await add_permissions(db, p, perm(sws["u2"], "reader"))
    await as_user(client, "kim@example.com")
    r = await call(client, "requestPageAccess", {"pageId": p, "kind": "access"})
    assert r.status_code == 400 and r.json()["message"] == "이미 이 페이지에 접근할 수 있습니다."

    await _space_settings(db, sws["space"], allow_access_requests=False)
    await as_user(client, "park@example.com")
    r = await call(client, "requestPageAccess", {"pageId": p})
    assert r.status_code == 403 and r.json()["message"] == "워크스페이스 밖 사람은 지금 페이지 접근을 요청할 수 없습니다."
    await _space_settings(db, sws["space"], allow_access_requests=True)

    await as_user(client, "lee@example.com")
    rid = (await call(client, "requestPageAccess", {"pageId": p})).json()["requestId"]
    await as_user(client, "kim@example.com")  # reader: 전체 권한 아님
    r = await call(client, "decideAccessRequest", {"requestId": rid, "approve": True})
    assert r.status_code == 403 and r.json()["message"] == "전체 권한이 있는 사람만 이 요청에 답할 수 있습니다."
    assert await _role(db, p, sws["u3"]) == "none"
    await as_user(client, "hong@example.com")
    out = (await call(client, "decideAccessRequest", {"requestId": rid, "approve": False})).json()
    assert out == {"status": "denied", "role": None, "requestId": rid}
    assert await _role(db, p, sws["u3"]) == "none"
    assert await notes(db, sws["u3"]) == []
    assert [n["activity"]["status"] for n in await notes(db, sws["u1"])] == ["denied"]

    await set_fields(db, "block", c, alive=False)
    await as_user(client, "lee@example.com")
    r = await call(client, "requestPageAccess", {"pageId": c})
    assert r.status_code == 404 and r.json()["message"] == "페이지를 찾을 수 없습니다."
    assert (await call(client, "requestPageAccess", {"pageId": "없음"})).status_code == 404

    await call(client, "signOut")
    client.cookies.clear()
    assert (await call(client, "requestPageAccess", {"pageId": p})).status_code == 401
    s = await _state(client, p)
    assert s["state"] == "no_access" and s["loggedIn"] is False and s["canRequest"] is False


async def test_no_approver(client, db, sws):
    # 전체 권한이 있는 사람이 아무도 없으면 요청할 수 없다
    p = sws["P"]
    await set_fields(db, "block", p, permissions=[perm(sws["u2"], "reader")], created_by_id=sws["u2"])
    await as_user(client, "lee@example.com")
    assert (await _state(client, p))["canRequest"] is False
    r = await call(client, "requestPageAccess", {"pageId": p})
    assert r.status_code == 403 and r.json()["message"] == "지금은 이 요청을 승인할 사람이 없습니다."


async def test_approvers(db, sws):
    p, c = sws["P"], sws["C"]
    u1, u2, u3, u4 = sws["u1"], sws["u2"], sws["u3"], sws["u4"]

    async def approvers(page_id, requester):
        lookup = Lookup(db)
        return await page_approvers(lookup, await lookup.block(page_id), requester)

    # 사슬(P)의 editor 공유자와 만든 사람, 요청자는 빠진다
    await add_permissions(db, p, perm(u2, "editor"), perm(u4, "reader"))
    assert sorted(await approvers(c, u3)) == sorted([u1, u2])
    assert await approvers(c, u1) == [u2]
    # 만든 사람은 지금 editor일 때만
    await set_fields(db, "block", c, created_by_id=u4)
    assert u4 not in await approvers(c, u3)
    # 아무도 없으면 공간 관리자(그 페이지 editor일 때만)
    await set_fields(db, "block", p, permissions=[perm(u2, "reader")], created_by_id=u2)
    assert await approvers(p, u3) == []
    await set_fields(db, "block", p, permissions=[], created_by_id=u3)
    assert await approvers(p, u3) == [u1]  # 권한 목록이 없는 공간 직속 페이지: 멤버 모두 자기 공간 역할
    # 팀 직속 페이지면 팀 소유자: 관리자가 아닌 u2를 팀 소유자로(u1은 일반 팀 멤버, 만든 사람은 요청자 u3)
    home = sws["team_home"]
    team = await get_record(db, "team", sws["team"])
    membership = [{**m, "role": "member"} for m in team["membership"] if m.get("user_id") != u2]
    await set_fields(db, "team", sws["team"], membership=[*membership, {"user_id": u2, "role": "owner"}])
    await set_fields(db, "block", home, created_by_id=u3)
    assert await approvers(home, u3) == [u2]
