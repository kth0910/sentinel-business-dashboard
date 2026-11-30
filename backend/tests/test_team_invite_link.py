import subprocess
import sys

import sqlalchemy as sa
from sqlalchemy import func, select

from app.records.seed import space_view_of
from app.records.serverwrite import ServerWrite
from app.records.store import get_record
from tests.members_fixtures import add_now, as_user, call, hooks, mws  # noqa: F401


async def test_migration_creates_team_invite_links(test_database_url_env):
    def run(*args):
        r = subprocess.run([sys.executable, "-m", "alembic", *args], env=test_database_url_env, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr

    run("upgrade", "head")
    engine = sa.create_engine(test_database_url_env["DATABASE_URL"])
    try:
        assert "team_invite_links" in sa.inspect(engine).get_table_names()
    finally:
        engine.dispose()
    run("downgrade", "base")


async def _setup(client, db, mws):
    """u2는 T 멤버, u3은 워크스페이스 멤버(T 밖), u4는 비멤버. 마지막 로그인은 u1."""
    await add_now(db, mws["space"], mws["u2"], "editor")
    await add_now(db, mws["space"], mws["u3"], "editor")
    async with ServerWrite(db) as w:
        team = await w.get("team", mws["team"])
        await w.save("team", {**team, "membership": [
            *[m for m in team["membership"] if m["user_id"] != mws["u2"]],
            {"user_id": mws["u2"], "role": "member", "added_time": 1},
        ]})
        # 기본 팀은 워크스페이스에 들어오면 자동으로 멤버가 되므로, u3은 팀 밖으로 되돌린다
        sv = await space_view_of(w.db, mws["u3"], mws["space"])
        await w.save("space_view", {**sv, "joined_teams": []})
        team = await w.get("team", mws["team"])
        await w.save("team", {**team, "membership": [m for m in team["membership"] if m["user_id"] != mws["u3"]]})
    await as_user(client, "hong@example.com")


async def _team_settings(db, team_id, settings):
    async with ServerWrite(db) as w:
        team = await w.get("team", team_id)
        await w.save("team", {**team, "settings": {**(team.get("settings") or {}), **settings}})


async def _row_count(db):
    from app.members.team_invite import team_invite_links

    return (await db.execute(select(func.count()).select_from(team_invite_links))).scalar_one()


async def test_get_team_invite_link_creates_once(client, db, mws):
    await _setup(client, db, mws)
    res = await call(client, "getTeamInviteLink", {"teamId": mws["team"]})
    assert res.status_code == 200
    body = res.json()
    assert body["enabled"] is True and body["code"]
    assert body["path"] == f"/team-invite/{body['code']}"
    again = (await call(client, "getTeamInviteLink", {"teamId": mws["team"]})).json()
    assert again["code"] == body["code"]
    assert await _row_count(db) == 1


async def test_invite_link_hidden_from_non_inviters(client, db, mws):
    await _setup(client, db, mws)
    await _team_settings(db, mws["team"], {"type": "closed", "invite_access": "owners"})
    await as_user(client, "kim@example.com")
    res = await call(client, "getTeamInviteLink", {"teamId": mws["team"]})
    assert res.status_code == 403
    assert "멤버를 초대할 수 있는 사람만 초대 링크를 볼 수 있습니다." in res.text
    await as_user(client, "lee@example.com")
    assert (await call(client, "getTeamInviteLink", {"teamId": mws["team"]})).status_code == 403
    await as_user(client, "park@example.com")
    res = await call(client, "getTeamInviteLink", {"teamId": mws["team"]})
    assert res.status_code == 404
    assert "팀스페이스를 찾을 수 없습니다." in res.text


async def test_reset_team_invite_link(client, db, mws):
    await _setup(client, db, mws)
    old = (await call(client, "getTeamInviteLink", {"teamId": mws["team"]})).json()["code"]
    res = await call(client, "resetTeamInviteLink", {"teamId": mws["team"]})
    assert res.status_code == 200
    new = res.json()
    assert new["code"] != old and new["path"] == f"/team-invite/{new['code']}" and new["enabled"] is True
    assert await _row_count(db) == 1
    res = await call(client, "getTeamInvite", {"code": old})
    assert res.json() == {"state": "invalid"}
    await as_user(client, "kim@example.com")
    res = await call(client, "resetTeamInviteLink", {"teamId": mws["team"]})
    assert res.status_code == 403
    assert "팀스페이스 소유자만 초대 링크를 재설정할 수 있습니다." in res.text


async def test_get_team_invite_states(client, db, mws):
    await _setup(client, db, mws)
    code = (await call(client, "getTeamInviteLink", {"teamId": mws["team"]})).json()["code"]
    assert (await call(client, "getTeamInvite", {"code": code})).json()["state"] == "member"
    await as_user(client, "lee@example.com")
    body = (await call(client, "getTeamInvite", {"code": code})).json()
    team = await get_record(db, "team", mws["team"])
    space = await get_record(db, "space", mws["space"])
    assert body == {
        "state": "join", "requested": False,
        "team": {
            "id": team["id"], "name": team.get("name") or "", "icon": team.get("icon") or "",
            "type": (team.get("settings") or {}).get("type", "open"), "memberCount": len(team["membership"]),
        },
        "space": {"id": space["id"], "name": space.get("name") or "", "icon": space.get("icon") or "", "domain": space.get("domain")},
    }
    await as_user(client, "park@example.com")
    assert (await call(client, "getTeamInvite", {"code": code})).json()["state"] == "no_access"
    await _team_settings(db, mws["team"], {"invite_link_enabled": False})
    await as_user(client, "lee@example.com")
    assert (await call(client, "getTeamInvite", {"code": code})).json() == {"state": "disabled"}


async def test_join_team_by_invite_link(client, db, mws):
    await _setup(client, db, mws)
    code = (await call(client, "getTeamInviteLink", {"teamId": mws["team"]})).json()["code"]
    await as_user(client, "lee@example.com")
    res = await call(client, "joinTeamByInviteLink", {"code": code})
    assert res.status_code == 200
    body = res.json()
    team = await get_record(db, "team", mws["team"])
    sv = await space_view_of(db, mws["u3"], mws["space"])
    assert [m["role"] for m in team["membership"] if m["user_id"] == mws["u3"]] == ["member"]
    assert mws["team"] in sv["joined_teams"]
    assert (body["teamId"], body["spaceId"], body["domain"]) == (mws["team"], mws["space"], (await get_record(db, "space", mws["space"]))["domain"])
    assert mws["team"] in body["recordMap"]["team"]
    assert sv["id"] in body["recordMap"]["space_view"]
    # 다시 참여해도 중복 없음
    assert (await call(client, "joinTeamByInviteLink", {"code": code})).status_code == 200
    team = await get_record(db, "team", mws["team"])
    assert [m["user_id"] for m in team["membership"]].count(mws["u3"]) == 1


async def test_team_link_refused_for_outsiders(client, db, mws):
    await _setup(client, db, mws)
    code = (await call(client, "getTeamInviteLink", {"teamId": mws["team"]})).json()["code"]
    await as_user(client, "park@example.com")
    res = await call(client, "joinTeamByInviteLink", {"code": code})
    assert res.status_code == 403
    assert "이 링크로는 팀스페이스에 참여할 수 없습니다." in res.text
    res = await call(client, "requestMembershipByTeamInvite", {"code": code, "message": "들어가고 싶어요"})
    assert res.status_code == 403
    assert "워크스페이스 멤버만" in res.text
    for rpc_name in ("joinTeamByInviteLink", "requestMembershipByTeamInvite"):
        res = await call(client, rpc_name, {"code": "abc!"})
        assert res.status_code == 404, rpc_name
    await as_user(client, "lee@example.com")
    res = await call(client, "requestMembershipByTeamInvite", {"code": code})
    assert res.json() == {"requested": False, "member": True}
