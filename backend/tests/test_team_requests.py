import subprocess
import sys

import pytest
from sqlalchemy import create_engine, inspect

from app.records.store import get_record
from tests.members_fixtures import add_now, as_user, call, hooks, mws  # noqa: F401
from tests.test_comment_notify import notes
from tests.test_team_actions import _make_team


@pytest.fixture
async def tr(client, db, mws):
    await add_now(db, mws["space"], mws["u2"], "editor")
    await add_now(db, mws["space"], mws["u3"], "editor")
    await db.commit()
    await as_user(client, "hong@example.com")
    return {**mws, "T": await _make_team(client, mws)}


def test_migration_creates_access_requests(test_database_url_env):
    r = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], env=test_database_url_env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    engine = create_engine(test_database_url_env["DATABASE_URL"])
    try:
        assert inspect(engine).has_table("access_requests")
    finally:
        engine.dispose()
    r = subprocess.run([sys.executable, "-m", "alembic", "downgrade", "base"], env=test_database_url_env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


async def test_request_join_team(client, db, tr, hooks):
    await as_user(client, "kim@example.com")
    res = (await call(client, "requestJoinTeam", {"teamId": tr["T"], "message": " 들어가고 싶어요 "})).json()
    assert res["requested"] is True
    [n] = await notes(db, tr["u1"])
    assert n["type"] == "team_join_requested"
    assert n["activity"]["message"] == "들어가고 싶어요" and n["activity"]["status"] == "pending"
    again = (await call(client, "requestJoinTeam", {"teamId": tr["T"]})).json()
    assert again == {"requested": True, "requestId": res["requestId"], "already": True}
    mine = (await call(client, "getMyAccessRequests", {"spaceId": tr["space"]})).json()
    assert mine == {"teamIds": [tr["T"]], "pageIds": []}


async def test_request_join_rules(client, tr):
    assert (await call(client, "requestJoinTeam", {"teamId": tr["T"]})).json() == {"requested": False, "member": True}
    open_team = await _make_team(client, tr, "열린 팀", "open")
    private = await _make_team(client, tr, "비공개", "private")
    await as_user(client, "kim@example.com")
    assert (await call(client, "requestJoinTeam", {"teamId": open_team})).status_code == 400
    assert (await call(client, "requestJoinTeam", {"teamId": private})).status_code == 404
    assert (await call(client, "requestJoinTeam", {"teamId": "없음"})).status_code == 404
    await as_user(client, "park@example.com")
    assert (await call(client, "requestJoinTeam", {"teamId": tr["T"]})).status_code == 404
    await call(client, "signOut")
    client.cookies.clear()
    for name in ("requestJoinTeam", "getMyAccessRequests", "decideAccessRequest"):
        assert (await call(client, name, {"teamId": tr["T"]})).status_code == 401


async def test_approve_join(client, db, tr, hooks):
    await as_user(client, "kim@example.com")
    rid = (await call(client, "requestJoinTeam", {"teamId": tr["T"]})).json()["requestId"]
    await as_user(client, "hong@example.com")
    res = await call(client, "decideAccessRequest", {"requestId": rid, "approve": True})
    assert res.json() == {"status": "approved", "requestId": rid}
    team = await get_record(db, "team", tr["T"])
    assert {"user_id": tr["u2"], "role": "member"}.items() <= next(
        m for m in team["membership"] if m["user_id"] == tr["u2"]).items()
    [n] = await notes(db, tr["u1"])
    assert n["activity"]["status"] == "approved" and n["activity"]["granted_role"] == "member"
    [a] = await notes(db, tr["u2"])
    assert a["type"] == "team_join_approved"
    again = (await call(client, "decideAccessRequest", {"requestId": rid, "approve": True})).json()
    assert again["already"] is True
    await as_user(client, "kim@example.com")
    assert (await call(client, "getMyAccessRequests", {"spaceId": tr["space"]})).json() == {"teamIds": [], "pageIds": []}
    rm = (await call(client, "loadAccountData")).json()["recordMap"]
    view = next(e["value"]["value"] for e in rm["space_view"].values() if e["value"]["value"]["space_id"] == tr["space"])
    assert tr["T"] in view["joined_teams"]


async def test_deny_and_permissions(client, db, tr):
    await as_user(client, "kim@example.com")
    rid = (await call(client, "requestJoinTeam", {"teamId": tr["T"]})).json()["requestId"]
    await as_user(client, "lee@example.com")
    assert (await call(client, "decideAccessRequest", {"requestId": rid, "approve": True})).status_code == 403
    await as_user(client, "hong@example.com")
    assert (await call(client, "decideAccessRequest", {"requestId": rid, "approve": False})).json() == {
        "status": "denied", "requestId": rid}
    assert await notes(db, tr["u2"]) == []
    assert (await call(client, "decideAccessRequest", {"requestId": "없음"})).status_code == 404
