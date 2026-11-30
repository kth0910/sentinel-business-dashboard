"""팀스페이스 멤버 규칙(원본 policy.ts memberInviteAllowed·create_teamspace)과 사이드바 맞추기."""
import pytest

from app.records.seed import space_view_of
from app.records.store import get_record, new_id, now_ms
from tests.members_fixtures import add_now, as_user, call, hooks, mws  # noqa: F401
from tests.test_apply_changes import apply, op, tx


@pytest.fixture
async def tws(client, db, mws):
    """mws에 u2·u3을 editor 멤버로 더한다(기본 팀에는 member로 들어간다). 로그인은 u1."""
    await add_now(db, mws["space"], mws["u2"], "editor")
    await add_now(db, mws["space"], mws["u3"], "editor")
    await as_user(client, "hong@example.com")
    return mws


def new_team(ws, uid, members=None, settings=None, name="새 팀"):
    tid = new_id()
    return tid, {
        "id": tid, "space_id": ws["space"], "name": name, "icon": "", "description": "", "team_pages": [],
        "parent_id": ws["space"], "parent_table": "space", "alive": True,
        "membership": members if members is not None else [{"user_id": uid, "role": "owner", "added_time": now_ms()}],
        "settings": settings or {"type": "open", "default_page_role": "editor"},
    }


async def sv_of(db, ws, uid):
    return await space_view_of(db, uid, ws["space"])


async def create_team(client, db, ws, uid, members=None, settings=None):
    """uid(로그인한 사람)가 팀을 만들고 자기 사이드바에 붙인다."""
    tid, rec = new_team(ws, uid, members, settings)
    sv = await sv_of(db, ws, uid)
    res = await apply(client, tx(
        op("team", tid, [], "set", rec),
        op("space_view", sv["id"], ["joined_teams"], "listAfter", {"id": tid}),
    ))
    assert res.status_code == 200, res.text
    return tid


def owner(uid):
    return {"user_id": uid, "role": "owner", "added_time": 1}


def member(uid):
    return {"user_id": uid, "role": "member", "added_time": 1}


async def test_member_creates_team_and_joins(client, db, tws):
    await as_user(client, "kim@example.com")
    tid = await create_team(client, db, tws, tws["u2"])
    assert tid in (await sv_of(db, tws, tws["u2"]))["joined_teams"]


async def test_limit_team_creation_owner_only(client, db, tws):
    res = await apply(client, tx(op("space", tws["space"], ["settings", "limit_team_creation"], "set", True)))
    assert res.status_code == 200, res.text
    await as_user(client, "kim@example.com")
    _, rec = new_team(tws, tws["u2"])
    res = await apply(client, tx(op("team", rec["id"], [], "set", rec)))
    assert res.status_code == 403
    await as_user(client, "hong@example.com")
    _, rec = new_team(tws, tws["u1"])
    res = await apply(client, tx(op("team", rec["id"], [], "set", rec)))
    assert res.status_code == 200, res.text


async def test_open_team_member_can_add_member(client, db, tws):
    t = await create_team(client, db, tws, tws["u1"], members=[owner(tws["u1"]), member(tws["u2"])])
    await as_user(client, "kim@example.com")
    res = await apply(client, tx(op("team", t, ["membership"], "set", [
        owner(tws["u1"]), member(tws["u2"]), {"user_id": tws["u3"], "role": "member"},
    ])))
    assert res.status_code == 200, res.text
    # 기본 팀(열린 팀)에서도 멤버가 소유자를 건드리지 않는 변경은 허용된다
    team = await get_record(db, "team", tws["team"])
    res = await apply(client, tx(op("team", tws["team"], ["membership"], "set", [
        m for m in team["membership"] if m["user_id"] != tws["u3"]
    ])))
    assert res.status_code == 200, res.text

async def test_member_cannot_promote_or_remove_owner(client, db, tws):
    # u2가 열린 팀에서 u3을 owner로 올림 → 거절 (u3은 이미 member)
    team = await get_record(db, "team", tws["team"])
    await as_user(client, "kim@example.com")
    promoted = [{**m, "role": "owner"} if m["user_id"] == tws["u3"] else m for m in team["membership"]]
    assert any(m["user_id"] == tws["u3"] for m in team["membership"])
    res = await apply(client, tx(op("team", tws["team"], ["membership"], "set", promoted)))
    assert res.status_code == 403
    # 소유자 u1 제거 → 거절
    res = await apply(client, tx(op("team", tws["team"], ["membership"], "set", [
        m for m in team["membership"] if m["user_id"] != tws["u1"]
    ])))
    assert res.status_code == 403
    # 자기 역할을 owner로 → 거절
    res = await apply(client, tx(op("team", tws["team"], ["membership"], "set", [
        {**m, "role": "owner"} if m["user_id"] == tws["u2"] else m for m in team["membership"]
    ])))
    assert res.status_code == 403
    # 기본 팀에 u3을 새로 owner로 추가하는 경우도 거절(u3은 이미 있으니 팀 T에서)
    await as_user(client, "hong@example.com")
    t3 = await create_team(client, db, tws, tws["u1"], members=[owner(tws["u1"]), member(tws["u2"])])
    await as_user(client, "kim@example.com")
    res = await apply(client, tx(op("team", t3, ["membership"], "set", [
        owner(tws["u1"]), member(tws["u2"]), {"user_id": tws["u3"], "role": "owner"},
    ])))
    assert res.status_code == 403


async def test_closed_team_owner_only_invites(client, db, tws):
    res = await apply(client, tx(op("team", tws["team"], ["settings"], "set", {
        "type": "closed", "invite_access": "owners",
    })))
    assert res.status_code == 200, res.text
    team = await get_record(db, "team", tws["team"])
    await as_user(client, "kim@example.com")
    res = await apply(client, tx(op("team", tws["team"], ["membership"], "set", [
        *team["membership"], {"user_id": tws["u3"], "role": "member"},
    ])))
    assert res.status_code == 403


async def test_team_member_must_be_workspace_member(client, db, tws):
    team = await get_record(db, "team", tws["team"])
    res = await apply(client, tx(op("team", tws["team"], ["membership"], "set", [
        *team["membership"], {"user_id": tws["u4"], "role": "member"},
    ])))
    assert res.status_code == 403
    # 일반 멤버가 비멤버를 넣는 것도 거절
    await as_user(client, "kim@example.com")
    res = await apply(client, tx(op("team", tws["team"], ["membership"], "set", [
        *team["membership"], {"user_id": tws["u4"], "role": "member"},
    ])))
    assert res.status_code == 403


async def test_added_member_gets_team_in_sidebar(client, db, tws, hooks):
    t = await create_team(client, db, tws, tws["u1"], members=[owner(tws["u1"])])
    before = await sv_of(db, tws, tws["u2"])
    assert t not in before["joined_teams"]
    hooks.clear()
    res = await apply(client, tx(op("team", t, ["membership"], "set", [owner(tws["u1"]), member(tws["u2"])])))
    assert res.status_code == 200, res.text
    after = await sv_of(db, tws, tws["u2"])
    assert after["joined_teams"][-1] == t
    assert after["version"] == before["version"] + 1
    changes = [ch for batch, _ in hooks for ch in batch]
    assert any(ch.table == "space_view" and ch.record["id"] == after["id"] for ch in changes)
    assert after["id"] not in res.json()["recordMap"].get("space_view", {})


async def test_new_team_with_members_lands_in_sidebars(client, db, tws):
    tid, rec = new_team(tws, tws["u1"], members=[owner(tws["u1"]), member(tws["u2"])])
    sv1 = await sv_of(db, tws, tws["u1"])
    res = await apply(client, tx(
        op("team", tid, [], "set", rec),
        op("space_view", sv1["id"], ["joined_teams"], "listAfter", {"id": tid}),
    ))
    assert res.status_code == 200, res.text
    assert tid in (await sv_of(db, tws, tws["u2"]))["joined_teams"]
    assert (await sv_of(db, tws, tws["u1"]))["joined_teams"].count(tid) == 1


async def test_removed_team_member_loses_sidebar_entry(client, db, tws):
    t = await create_team(client, db, tws, tws["u1"], members=[owner(tws["u1"]), member(tws["u2"])])
    assert t in (await sv_of(db, tws, tws["u2"]))["joined_teams"]
    res = await apply(client, tx(op("team", t, ["membership"], "set", [owner(tws["u1"])])))
    assert res.status_code == 200, res.text
    assert t not in (await sv_of(db, tws, tws["u2"]))["joined_teams"]


async def test_self_join_and_leave_unchanged(client, db, tws):
    t = await create_team(client, db, tws, tws["u1"], members=[owner(tws["u1"])])
    await as_user(client, "lee@example.com")
    sv = await sv_of(db, tws, tws["u3"])
    res = await apply(client, tx(
        op("team", t, ["membership"], "set", [owner(tws["u1"]), {"user_id": tws["u3"], "role": "member"}]),
        op("space_view", sv["id"], ["joined_teams"], "listAfter", {"id": t}),
    ))
    assert res.status_code == 200, res.text
    assert (await sv_of(db, tws, tws["u3"]))["joined_teams"].count(t) == 1
    res = await apply(client, tx(
        op("team", t, ["membership"], "set", [owner(tws["u1"])]),
        op("space_view", sv["id"], ["joined_teams"], "listRemove", {"id": t}),
    ))
    assert res.status_code == 200, res.text
    assert t not in (await sv_of(db, tws, tws["u3"]))["joined_teams"]


async def test_owner_of_new_team_can_add_owner(client, db, tws):
    await as_user(client, "kim@example.com")
    t2 = await create_team(client, db, tws, tws["u2"], members=[owner(tws["u2"])])
    res = await apply(client, tx(op("team", t2, ["membership"], "set", [
        owner(tws["u2"]), {"user_id": tws["u3"], "role": "owner"},
    ])))
    assert res.status_code == 200, res.text


async def test_duplicate_membership_entries_rejected(client, db, tws):
    t = await create_team(client, db, tws, tws["u1"], members=[owner(tws["u1"]), member(tws["u2"])])
    await as_user(client, "kim@example.com")
    # 비소유자가 자기 항목을 owner+member로 중복
    res = await apply(client, tx(op("team", t, ["membership"], "set", [
        owner(tws["u1"]), {"user_id": tws["u2"], "role": "owner"}, member(tws["u2"]),
    ])))
    assert res.status_code == 403
    # 새 사람을 owner+member 중복으로 추가
    res = await apply(client, tx(op("team", t, ["membership"], "set", [
        owner(tws["u1"]), member(tws["u2"]), {"user_id": tws["u3"], "role": "owner"}, member(tws["u3"]),
    ])))
    assert res.status_code == 403
    # user_id가 목록이면 500이 아니라 403
    res = await apply(client, tx(op("team", t, ["membership"], "set", [
        owner(tws["u1"]), member(tws["u2"]), {"user_id": [tws["u3"]], "role": "member"},
    ])))
    assert res.status_code == 403
    # 소유자가 중복 user_id로 만들거나 고쳐도 거절
    await as_user(client, "hong@example.com")
    tid, rec = new_team(tws, tws["u1"], members=[owner(tws["u1"]), member(tws["u2"]), member(tws["u2"])])
    assert (await apply(client, tx(op("team", tid, [], "set", rec)))).status_code == 403
    res = await apply(client, tx(op("team", t, ["membership"], "set", [
        owner(tws["u1"]), member(tws["u2"]), member(tws["u2"]),
    ])))
    assert res.status_code == 403
    res = await apply(client, tx(op("team", t, ["membership"], "set", [
        owner(tws["u1"]), {"user_id": {"x": 1}, "role": "member"},
    ])))
    assert res.status_code == 403
    assert len((await get_record(db, "team", t))["membership"]) == 2
