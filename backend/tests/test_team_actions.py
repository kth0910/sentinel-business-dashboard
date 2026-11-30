import itertools

from app.records.store import get_record, new_id
from tests.members_fixtures import add_now, as_user, call, hooks, mws  # noqa: F401

_seq = itertools.count(1)


async def _apply(client, space_id, *ops):
    n = next(_seq)
    return await client.post("/api/rpc/applyChanges", json={
        "requestId": f"ta{n}", "transactions": [{"id": f"ta-t{n}", "spaceId": space_id, "operations": list(ops)}],
    })


def _op(table, rid, space_id, command, args, path=None):
    return {"pointer": {"table": table, "id": rid, "spaceId": space_id}, "path": path or [],
            "command": command, "args": args}


async def _make_page(client, mws, parent_id, title="영업 자료", parent_table="block", type_="page"):
    pid = new_id()
    sp = mws["space"]
    res = await _apply(
        client, sp,
        _op("block", pid, sp, "set", {
            "id": pid, "type": type_, "properties": {"title": [[title]]}, "parent_id": parent_id,
            "parent_table": parent_table, "space_id": sp, "alive": True,
        }),
        _op("block", parent_id, sp, "listAfter", {"id": pid}, ["content"]),
    )
    assert res.status_code == 200, res.text
    return pid


async def _make_team(client, mws, name="비공개 팀", type_="closed"):
    tid = new_id()
    sp = mws["space"]
    res = await _apply(client, sp, _op("team", tid, sp, "set", {
        "id": tid, "space_id": sp, "name": name, "description": "", "icon": "", "team_pages": [],
        "parent_id": sp, "parent_table": "space", "alive": True,
        "membership": [{"user_id": mws["u1"], "role": "owner", "added_time": 1}],
        "settings": {"type": type_, "default_page_role": "editor"},
    }))
    assert res.status_code == 200, res.text
    return tid


async def test_create_team_from_page(client, db, mws):
    await add_now(db, mws["space"], mws["u2"], "editor")
    page = await _make_page(client, mws, mws["team_home"])
    res = await call(client, "createTeamFromPage", {"pageId": page})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["members"] == 2
    team = await get_record(db, "team", body["teamId"])
    assert team["name"] == "영업 자료"
    assert team["team_pages"] == [page]
    roles = {m["user_id"]: m["role"] for m in team["membership"]}
    assert roles == {mws["u1"]: "owner", mws["u2"]: "member"}
    block = await get_record(db, "block", page)
    assert (block["parent_table"], block["parent_id"]) == ("team", team["id"])
    home = await get_record(db, "block", mws["team_home"])
    assert page not in home["content"]
    from app.records.seed import space_view_of
    sv2 = await space_view_of(db, mws["u2"], mws["space"])
    assert team["id"] in sv2["joined_teams"]
    sv1 = await space_view_of(db, mws["u1"], mws["space"])
    assert sv1["joined_teams"].count(team["id"]) == 1


async def test_create_team_from_page_rules(client, db, mws):
    await add_now(db, mws["space"], mws["u2"], "editor")
    page = await _make_page(client, mws, mws["team_home"])
    text_block = await _make_page(client, mws, mws["team_home"], "글", type_="text")
    sp = await get_record(db, "space", mws["space"])
    # 개인 환영 페이지
    from app.records.seed import space_view_of
    sv1 = await space_view_of(db, mws["u1"], mws["space"])
    welcome = sv1["private_pages"][0]
    assert (await call(client, "createTeamFromPage", {"pageId": welcome})).status_code == 400
    assert (await call(client, "createTeamFromPage", {"pageId": text_block})).status_code == 400
    assert (await call(client, "createTeamFromPage", {"pageId": new_id()})).status_code == 404
    assert (await call(client, "createTeamFromPage", {"pageId": ""})).status_code == 404
    # 팀 소유자가 아닌 u2
    await as_user(client, "kim@example.com")
    res = await call(client, "createTeamFromPage", {"pageId": page})
    assert res.status_code == 403
    # limit_team_creation: 관리자라도 소유자가 아니면 거절
    await as_user(client, "hong@example.com")
    await add_now(db, mws["space"], mws["u3"], "membership_admin")
    sp = await get_record(db, "space", mws["space"])
    res = await _apply(client, mws["space"], _op("space", mws["space"], mws["space"], "update", {
        "settings": {**sp["settings"], "limit_team_creation": True}}))
    assert res.status_code == 200, res.text
    await as_user(client, "lee@example.com")
    res = await call(client, "createTeamFromPage", {"pageId": page})
    assert res.status_code == 403
    assert res.json()["message"] == "이 워크스페이스에서는 팀스페이스를 만들 수 없습니다."


async def test_set_default_teams(client, db, mws):
    await add_now(db, mws["space"], mws["u2"], "editor")
    team = await _make_team(client, mws)
    res = await call(client, "setDefaultTeams", {"spaceId": mws["space"], "teamIds": [team]})
    assert res.status_code == 200, res.text
    assert "recordMap" in res.json()
    space = await get_record(db, "space", mws["space"])
    assert space["default_team_ids"] == [team]
    t = await get_record(db, "team", team)
    assert mws["u2"] in [m["user_id"] for m in t["membership"]]
    assert t["settings"]["type"] == "open"
    from app.records.seed import space_view_of
    sv2 = await space_view_of(db, mws["u2"], mws["space"])
    assert team in sv2["joined_teams"]
    # 이후 초대한 사람도 멤버가 된다
    await add_now(db, mws["space"], mws["u3"], "editor")
    t = await get_record(db, "team", team)
    assert mws["u3"] in [m["user_id"] for m in t["membership"]]


async def test_set_default_teams_rules(client, db, mws):
    await add_now(db, mws["space"], mws["u2"], "editor")
    await add_now(db, mws["space"], mws["u3"], "membership_admin")
    team = await _make_team(client, mws)
    body = {"spaceId": mws["space"], "teamIds": [team]}
    await as_user(client, "kim@example.com")
    assert (await call(client, "setDefaultTeams", body)).status_code == 403
    await as_user(client, "hong@example.com")
    for ids in ([], [new_id()]):
        res = await call(client, "setDefaultTeams", {"spaceId": mws["space"], "teamIds": ids})
        assert res.status_code == 400
        assert res.json()["message"] == "기본 팀스페이스를 하나 이상 고르세요."
    # 다른 공간의 팀
    other = (await call(client, "createWorkspace", {"name": "다른곳"})).json()["spaceId"]
    other_team = (await get_record(db, "space", other))["default_team_ids"][0]
    res = await call(client, "setDefaultTeams", {"spaceId": mws["space"], "teamIds": [other_team]})
    assert res.status_code == 400
    await as_user(client, "lee@example.com")
    assert (await call(client, "setDefaultTeams", body)).status_code == 200
