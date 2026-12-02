"""페이지 초대(invitePagePermissions): 사내 아이디·이메일·그룹, 역할 바꾸기, 권한·게스트 정책, 초대 알림."""
from sqlalchemy import func, select

from app.auth.models import User
from app.records.permissions import Lookup, effective_role
from app.records.store import get_record
from app.sharing.policy import GUESTS_OFF_MESSAGE
from tests.db_fixtures import add_permissions, set_fields
from tests.members_fixtures import as_user, call
from tests.share_fixtures import hooks, mws, perm, perms_of, sws  # noqa: F401


async def invite(client, page_id, **body):
    return await call(client, "invitePagePermissions", {"pageId": page_id, **body})


def _entries(perms, kind, key, id):
    return [p for p in perms if p.get("type") == kind and p.get(key) == id]


async def _role(db, bid, uid):
    return await effective_role(Lookup(db), bid, uid)


async def _user_count(db):
    return await db.scalar(select(func.count()).select_from(User))


def _notes(hooks):
    return [ch.record for changes, _ in hooks for ch in changes if ch.table == "notification"]


async def test_invite_by_company_id_and_email(client, db, sws):
    w = sws
    p, park, u2 = w["P"], w["park"], w["u2"]
    res = await invite(client, p, emails=["park", "kim@example.com"], role="reader")
    assert res.status_code == 200, res.text
    body = res.json()
    assert set(body) == {"userIds", "recordMap"}
    assert body["userIds"] == [park, u2]
    assert await _role(db, p, park) == "reader" and await _role(db, p, u2) == "reader"
    assert p in body["recordMap"]["block"]
    assert {park, u2} <= set(body["recordMap"]["lit_user"])  # 아직 로그인 전인 사내 계정도 이름이 보인다
    # 같은 사람을 아이디와 이메일로 두 번 적어도 항목은 하나
    res = await invite(client, p, emails=["park", "park@coolcheck.co.kr"], role="reader")
    assert res.status_code == 200, res.text
    assert res.json()["userIds"] == [park]
    assert len(_entries(await perms_of(db, p), "user_permission", "user_id", park)) == 1


async def test_invite_unknown(client, db, sws):
    w = sws
    p = w["P"]
    before, users = await perms_of(db, p), await _user_count(db)
    res = await invite(client, p, emails=["nobody"], role="reader")
    assert res.status_code == 400 and res.json()["message"] == "등록되지 않은 아이디 또는 이메일입니다: nobody", res.text
    res = await invite(client, p, emails=["park", "nobody@example.com"], role="reader")  # 하나라도 없으면 아무도 넣지 않는다
    assert res.status_code == 400, res.text
    assert await perms_of(db, p) == before
    assert await _user_count(db) == users


async def test_invite_replaces_role(client, db, sws):
    w = sws
    p, u2 = w["P"], w["u2"]
    assert (await invite(client, p, userIds=[u2], role="reader")).status_code == 200
    res = await invite(client, p, emails=["kim@example.com"], role="editor")
    assert res.status_code == 200, res.text
    entries = _entries(await perms_of(db, p), "user_permission", "user_id", u2)
    assert len(entries) == 1 and entries[0]["role"] == "editor"
    # 알 수 없는 역할은 editor(원본과 같음)
    res = await invite(client, p, userIds=[w["u3"]], role="owner")
    assert res.status_code == 200, res.text
    assert _entries(await perms_of(db, p), "user_permission", "user_id", w["u3"])[0]["role"] == "editor"


async def test_invite_needs_full_access(client, db, sws):
    w = sws
    p = w["P"]
    assert (await invite(client, p)).json()["message"] == "초대할 아이디나 이메일을 입력하세요."
    res = await invite(client, p, emails=[], userIds=["없는사람"], groupIds=["없는그룹"])
    assert res.status_code == 400 and res.json()["message"] == "초대할 아이디나 이메일을 입력하세요.", res.text
    await add_permissions(db, p, perm(w["u2"], "read_and_write"))
    before = await perms_of(db, p)
    await as_user(client, "kim@example.com")
    res = await invite(client, p, userIds=[w["u3"]], role="reader")
    assert res.status_code == 403 and res.json()["message"] == "전체 권한이 있는 사람만 다른 사람을 초대할 수 있습니다.", res.text
    await as_user(client, "lee@example.com")
    res = await invite(client, p, userIds=[w["u3"]], role="reader")
    assert res.status_code == 404 and res.json()["message"] == "페이지를 찾을 수 없습니다.", res.text
    await call(client, "signOut")
    client.cookies.clear()
    assert (await invite(client, p, userIds=[w["u3"]])).status_code == 401
    assert await perms_of(db, p) == before


async def test_invite_groups(client, db, sws, hooks):
    w = sws
    p, g1, u2 = w["P"], w["g1"], w["u2"]
    hooks.clear()
    res = await invite(client, p, groupIds=[g1, "없는그룹", g1], role="read_and_write")
    assert res.status_code == 200, res.text
    entries = [x for x in await perms_of(db, p) if x.get("type") == "group_permission"]
    assert len(entries) == 1 and entries[0]["group_id"] == g1 and entries[0]["role"] == "read_and_write"
    assert res.json()["userIds"] == [u2]  # 그룹 멤버도 알림 대상(원본과 같음)
    assert await _role(db, p, u2) == "read_and_write"
    assert [(n["user_id"], n["type"]) for n in _notes(hooks)] == [(u2, "invite")]

    # 멤버가 아닌 사람(전체 권한이 있어도)은 그룹과 공유할 수 없다
    await add_permissions(db, p, perm(w["u4"], "editor"))
    before = await perms_of(db, p)
    await as_user(client, "park@example.com")
    res = await invite(client, p, groupIds=[g1], role="reader")
    assert res.status_code == 403 and res.json()["message"] == "워크스페이스 멤버만 그룹과 공유할 수 있습니다.", res.text
    assert await perms_of(db, p) == before


async def _add_to_group(db, space_id, group_id, uid):
    """멤버 관리를 거치지 않고 그룹 member_ids에 넣는다(워크스페이스를 떠난 사람이 그룹에 남은 모양)."""
    space = await get_record(db, "space", space_id)
    groups = [{**g, "member_ids": [*g["member_ids"], uid]} if g["id"] == group_id else g for g in space["settings"]["groups"]]
    await set_fields(db, "space", space_id, settings={**space["settings"], "groups": groups})


async def test_invite_group_skips_non_members(client, db, sws, hooks):
    w = sws
    p, g1, u2, u4 = w["P"], w["g1"], w["u2"], w["u4"]
    await _add_to_group(db, w["space"], g1, u4)
    hooks.clear()
    res = await invite(client, p, groupIds=[g1], role="reader")
    assert res.status_code == 200, res.text
    assert res.json()["userIds"] == [u2]  # 그룹에 남은 비멤버는 권한도 알림도 받지 않는다
    assert [n["user_id"] for n in _notes(hooks)] == [u2]
    assert await _role(db, p, u4) == "none"
    m = (await call(client, "getPageSharing", {"pageId": p})).json()
    assert [(g["groupId"], g["memberCount"]) for g in m["groups"]] == [(g1, 1)]
    assert [(g["groupId"], g["memberCount"]) for g in m["availableGroups"]] == [(g1, 1)]


async def test_invite_notifies(client, db, sws, hooks):
    w = sws
    p, u1, u2 = w["P"], w["u1"], w["u2"]
    title = "".join(d[0] for d in (await get_record(db, "block", p))["properties"]["title"])
    hooks.clear()
    res = await invite(client, p, userIds=[u2], role="reader")
    assert res.status_code == 200, res.text
    notes = _notes(hooks)
    assert len(notes) == 1
    n = notes[0]
    assert n["user_id"] == u2 and n["type"] == "invite" and n["actor_id"] == u1
    assert n["navigable_block_id"] == p and n["space_id"] == w["space"]
    assert n["activity"] == {"page_id": p, "role": "reader", "title": title}
    assert hooks and all(origin is None for _, origin in hooks)
    # 본인을 초대하면 알림 없음
    hooks.clear()
    res = await invite(client, p, userIds=[u1], role="editor")
    assert res.status_code == 200, res.text
    assert _notes(hooks) == []


async def test_invite_guest_policy(client, db, sws):
    w = sws
    p, park = w["P"], w["park"]
    await add_permissions(db, p, perm(w["u2"], "editor"))
    await set_fields(db, "space", w["space"], disable_guests=True)
    await as_user(client, "kim@example.com")
    res = await invite(client, p, emails=["park"], role="reader")
    assert res.status_code == 403 and res.json()["message"] == GUESTS_OFF_MESSAGE, res.text
    assert not _entries(await perms_of(db, p), "user_permission", "user_id", park)
    res = await invite(client, p, emails=["lee@example.com"], role="reader")  # 멤버는 된다
    assert res.status_code == 200, res.text
    await as_user(client, "hong@example.com")  # 소유자는 예외
    res = await invite(client, p, emails=["park"], role="reader")
    assert res.status_code == 200, res.text
    assert await _role(db, p, park) == "reader"
