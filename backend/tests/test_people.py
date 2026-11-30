"""사람 디렉터리·프로필·사람 검색(원본 api/modules/people.ts)."""
import itertools

import pytest

from app.auth.models import User
from app.records.permissions import team_visible_to
from app.records.seed import ensure_user_records
from app.records.serverwrite import ServerWrite
from app.records.store import get_record, now_ms
from tests.members_fixtures import add_now, as_user, call, hooks, mws  # noqa: F401
from tests.test_apply_changes import apply, op, tx

_seq = itertools.count(1)


@pytest.fixture
async def pws(client, db, mws):
    """u2 membership_admin, u3 editor 멤버. 로그인은 u1."""
    await add_now(db, mws["space"], mws["u2"], "membership_admin")
    await add_now(db, mws["space"], mws["u3"], "editor")
    await as_user(client, "hong@example.com")
    return mws


async def _setting(client, ws, key, value):
    n = next(_seq)
    res = await client.post("/api/rpc/applyChanges", json={
        "requestId": f"ppl-r{n}", "transactions": [{"id": f"ppl-t{n}", "spaceId": ws["space"], "operations": [{
            "pointer": {"table": "space", "id": ws["space"], "spaceId": ws["space"]}, "path": ["settings"],
            "command": "update", "args": {key: value},
        }]}],
    })
    assert res.status_code == 200, res.text


async def _share_home_with_guest(db, ws, uid, role="reader"):
    home = await get_record(db, "block", ws["team_home"])
    user = await db.get(User, uid)
    async with ServerWrite(db) as w:
        await ensure_user_records(w.db, user)  # 비멤버는 아직 로그인한 적이 없어 lit_user가 없다
        await w.save("block", {**home, "permissions": [
            *(home.get("permissions") or []), {"type": "user_permission", "user_id": uid, "role": role},
        ]})


async def _directory(client, ws, **kw):
    res = await call(client, "getPeopleDirectory", {"spaceId": ws["space"], **kw})
    assert res.status_code == 200, res.text
    return res.json()


async def test_people_directory_lists_members_sorted(client, db, pws):
    body = await _directory(client, pws)
    people = body["people"]
    assert [p["userId"] for p in people] == [pws["u1"], pws["u2"], pws["u3"]]
    assert [p["role"] for p in people] == ["owner", "membership_admin", "member"]
    for p in people:
        assert set(p) == {"userId", "role", "teams", "timeZone", "title"}
        assert p["timeZone"] == "Asia/Seoul"
        assert [t["id"] for t in p["teams"]] == [pws["team"]]
    assert [p["teams"][0]["owner"] for p in people] == [True, False, False]
    assert body["recordMap"]["lit_user"][pws["u3"]]["value"]["value"]["email"] == "lee@example.com"


async def test_directory_query_filters_name_or_email(client, db, pws):
    by_name = await _directory(client, pws, query="김")
    assert [p["userId"] for p in by_name["people"]] == [pws["u2"]]
    by_mail = await _directory(client, pws, query="lee@")
    assert [p["userId"] for p in by_mail["people"]] == [pws["u3"]]


async def test_directory_hides_guest_email(client, db, pws):
    await _share_home_with_guest(db, pws, pws["u4"])
    with_guests = await _directory(client, pws, includeGuests=True)
    guest = next(p for p in with_guests["people"] if p["userId"] == pws["u4"])
    assert guest["role"] == "guest"
    assert guest["timeZone"] is None
    assert "email" not in with_guests["recordMap"]["lit_user"][pws["u4"]]["value"]["value"]
    without = await _directory(client, pws)
    assert pws["u4"] not in [p["userId"] for p in without["people"]]
    found = await _directory(client, pws, includeGuests=True, query="park@")
    assert found["people"] == []


async def test_profile_private_team_hidden(client, db, pws):
    team = await get_record(db, "team", pws["team"])
    async with ServerWrite(db) as w:
        await w.save("team", {
            **team, "id": "private-team", "name": "비밀 팀", "team_pages": [],
            "settings": {"type": "private"},
            "membership": [{"user_id": pws["u2"], "role": "owner", "added_time": 1}],
        })
    await as_user(client, "lee@example.com")
    res = await call(client, "getPersonProfile", {"spaceId": pws["space"], "userId": pws["u2"]})
    assert res.status_code == 200, res.text
    assert "private-team" not in [t["id"] for t in res.json()["profile"]["teams"]]
    await as_user(client, "hong@example.com")
    res = await call(client, "getPersonProfile", {"spaceId": pws["space"], "userId": pws["u2"]})
    assert "private-team" in [t["id"] for t in res.json()["profile"]["teams"]]


async def test_profile_recent_pages(client, db, pws):
    await as_user(client, "kim@example.com")
    res = await apply(client, tx(
        op("block", pws["team_home"], ["properties", "title"], "set", [["수정한 제목"]]),
        op("block", pws["team_home"], [], "update", {"last_edited_by_id": pws["u2"], "last_edited_time": now_ms()}),
    ))
    assert res.status_code == 200, res.text
    await as_user(client, "hong@example.com")
    res = await call(client, "getPersonProfile", {"spaceId": pws["space"], "userId": pws["u2"], "withActivity": True})
    body = res.json()
    assert body["recentPages"][0]["pageId"] == pws["team_home"]
    assert isinstance(body["recentPages"][0]["editedTime"], int)
    assert body["collaborators"] == []
    assert body["profilesEnabled"] is True and body["hoverCardsEnabled"] is True and body["activityEnabled"] is True
    assert body["profile"]["userId"] == pws["u2"]
    await _setting(client, pws, "people_activity_enabled", False)
    res = await call(client, "getPersonProfile", {"spaceId": pws["space"], "userId": pws["u2"], "withActivity": True})
    assert res.json()["recentPages"] == []
    assert res.json()["activityEnabled"] is False


async def test_search_people_members_only(client, db, pws):
    await _share_home_with_guest(db, pws, pws["u4"])

    async def search(**kw):
        res = await call(client, "searchPeople", {"spaceId": pws["space"], **kw})
        assert res.status_code == 200, res.text
        return res.json()

    assert (await search(query="kim"))["userIds"] == [pws["u2"]]
    assert (await search(query="park"))["userIds"] == []
    assert await search(query="  ") == {"userIds": [], "recordMap": {}}
    assert len((await search(query="@example", limit=1))["userIds"]) == 1
    assert len((await search(query="@example"))["userIds"]) == 3


async def test_people_requires_membership(client, db, pws):
    await as_user(client, "park@example.com")
    for name, extra in (("getPeopleDirectory", {}), ("getPersonProfile", {"userId": pws["u1"]}), ("searchPeople", {"query": "a"})):
        res = await call(client, name, {"spaceId": pws["space"], **extra})
        assert (res.status_code, res.json()["message"]) == (404, "워크스페이스를 찾을 수 없습니다."), name
    await call(client, "signOut")
    client.cookies.clear()
    res = await call(client, "getPeopleDirectory", {"spaceId": pws["space"]})
    assert res.status_code == 401
    await as_user(client, "hong@example.com")
    await _setting(client, pws, "people_profiles_enabled", False)
    await as_user(client, "lee@example.com")
    body = await _directory(client, pws)
    assert body == {"people": [], "disabled": True, "recordMap": {}}
    await as_user(client, "hong@example.com")
    assert len((await _directory(client, pws))["people"]) == 3


async def test_profile_unknown_user_404(client, db, pws):
    for uid in (pws["u4"], "nobody"):
        res = await call(client, "getPersonProfile", {"spaceId": pws["space"], "userId": uid})
        assert (res.status_code, res.json()["message"]) == (404, "사람을 찾을 수 없습니다."), uid


def test_team_visible_to():
    space = {"permissions": [{"type": "user_permission", "user_id": "a", "role": "editor"},
                             {"type": "user_permission", "user_id": "b", "role": "owner"}]}
    team = {"settings": {"type": "private"}, "membership": [{"user_id": "m", "role": "member"}]}
    assert team_visible_to(team, space, "a") is False
    assert team_visible_to(team, space, "b") is True
    assert team_visible_to({**team, "alive": False}, space, "b") is False
    assert team_visible_to({"settings": {"type": "open"}}, space, "a") is True
    assert team_visible_to(None, space, "a") is False
    assert team_visible_to({}, space, None) is False
