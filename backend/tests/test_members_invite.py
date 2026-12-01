from sqlalchemy import func, select

from app.auth.models import User
from app.records.store import current_lsn, get_record, put_record
from tests.members_fixtures import add_now, as_user, call, hooks, mws  # noqa: F401


def _role(space, user_id):
    for p in space["permissions"]:
        if p.get("user_id") == user_id:
            return p["role"]
    return None


async def _invite(client, mws, emails, role="editor"):
    return await call(client, "inviteMembers", {"spaceId": mws["space"], "emails": emails, "role": role})


async def test_invite_adds_registered_account(client, db, mws):
    res = await _invite(client, mws, ["kim@example.com"], "editor")
    assert res.status_code == 200
    assert res.json() == {"userIds": [mws["u2"]]}
    space = await get_record(db, "space", mws["space"])
    assert _role(space, mws["u2"]) == "editor"
    await as_user(client, "kim@example.com")
    rm = (await call(client, "loadAccountData")).json()["recordMap"]
    assert mws["space"] in rm["space"]
    assert [e["value"]["value"]["name"] for e in rm["team"].values()] == ["일반"]
    sv = await get_record(db, "user_root", mws["u2"])
    views = [await get_record(db, "space_view", i) for i in sv["space_views"]]
    assert [v["joined_teams"] for v in views] == [[mws["team"]]]


async def test_invite_unregistered_email_creates_nothing(client, db, mws):
    lsn = await current_lsn(db)
    res = await _invite(client, mws, ["kim@example.com", "nobody@example.com"])
    assert res.status_code == 400
    assert res.json()["message"] == "등록되지 않은 아이디 또는 이메일입니다: nobody@example.com"
    assert await db.scalar(select(func.count()).select_from(User)) == 4
    space = await get_record(db, "space", mws["space"])
    assert _role(space, mws["u2"]) is None
    assert await current_lsn(db) == lsn


async def test_invite_email_is_case_insensitive(client, db, mws):
    res = await _invite(client, mws, [" KIM@Example.COM "])
    assert res.status_code == 200 and res.json() == {"userIds": [mws["u2"]]}
    assert _role(await get_record(db, "space", mws["space"]), mws["u2"]) == "editor"


async def test_invite_invalid_email_400(client, mws):
    for bad in ("not-an-email@", "has space", "a,b"):
        res = await _invite(client, mws, [bad])
        assert res.status_code == 400
        assert "올바른 아이디나 이메일 주소가 아닙니다" in res.json()["message"]
    # 아이디 모양이지만 없는 계정
    res = await _invite(client, mws, ["not-an-email"])
    assert res.status_code == 400
    assert res.json()["message"] == "등록되지 않은 아이디 또는 이메일입니다: not-an-email"


async def test_invite_requires_admin(client, db, mws):
    await add_now(db, mws["space"], mws["u2"], "editor")
    await as_user(client, "kim@example.com")
    assert (await _invite(client, mws, ["lee@example.com"])).status_code == 403
    await as_user(client, "park@example.com")
    assert (await _invite(client, mws, ["lee@example.com"])).status_code == 403
    await call(client, "signOut")
    client.cookies.clear()
    assert (await _invite(client, mws, ["lee@example.com"])).status_code == 401


async def test_only_owner_adds_owner(client, db, mws):
    await add_now(db, mws["space"], mws["u2"], "membership_admin")
    await as_user(client, "kim@example.com")
    assert (await _invite(client, mws, ["lee@example.com"], "owner")).status_code == 403
    assert (await _invite(client, mws, ["lee@example.com"], "editor")).status_code == 200


async def test_invite_keeps_existing_role(client, db, mws):
    await add_now(db, mws["space"], mws["u2"], "membership_admin")
    res = await _invite(client, mws, ["kim@example.com"], "editor")
    assert res.status_code == 200 and res.json() == {"userIds": [mws["u2"]]}
    assert _role(await get_record(db, "space", mws["space"]), mws["u2"]) == "membership_admin"


async def test_invite_rejects_unknown_and_restricted_roles(client, mws):
    res = await _invite(client, mws, ["kim@example.com"], "restricted_member")
    assert res.status_code == 400 and res.json()["message"] == "제한 멤버는 지원하지 않습니다."
    res = await _invite(client, mws, ["kim@example.com"], "reader")
    assert res.status_code == 400 and res.json()["message"] == "알 수 없는 역할입니다."


async def test_invite_broadcasts_space_and_sidebar(client, db, mws, hooks):
    await _invite(client, mws, ["kim@example.com"])
    assert len(hooks) == 1
    changes, _ = hooks[0]
    tables = {c.table for c in changes}
    assert {"space", "space_view", "user_root", "team", "lit_user"} <= tables
    assert any(c.table == "space_view" and c.record["parent_id"] == mws["u2"] for c in changes)
    assert any(c.table == "user_root" and c.record["id"] == mws["u2"] for c in changes)
    assert any(c.table == "lit_user" and c.record["id"] == mws["u2"] for c in changes)


async def test_lookup_invitees(client, db, mws):
    await as_user(client, "kim@example.com")
    await call(client, "loadAccountData")  # u2의 lit_user·user_settings 레코드가 생긴다
    await as_user(client, "hong@example.com")
    body = {"spaceId": mws["space"], "emails": ["kim@example.com", "nobody@example.com"]}
    res = await call(client, "lookupInvitees", body)
    assert res.status_code == 200
    assert res.json() == {"invitees": [
        {"email": "kim@example.com", "name": "김철수"}, {"email": "nobody@example.com"},
    ]}
    settings = await get_record(db, "user_settings", mws["u2"])
    await put_record(db, "user_settings", {
        **settings, "settings": {**settings["settings"], "profile_discoverable": False},
    })
    await db.commit()
    res = await call(client, "lookupInvitees", body)
    assert res.json()["invitees"][0] == {"email": "kim@example.com"}
    await as_user(client, "park@example.com")
    assert (await call(client, "lookupInvitees", body)).status_code == 403


async def test_lookup_invitees_name_without_lit_user(client, db, mws):
    assert await get_record(db, "lit_user", mws["u2"]) is None  # u2는 로그인한 적이 없다
    res = await call(client, "lookupInvitees", {"spaceId": mws["space"], "emails": ["kim@example.com"]})
    assert res.json() == {"invitees": [{"email": "kim@example.com", "name": "김철수"}]}
