import pytest

from app.notifications.activity import reset_throttle
from app.records.store import get_record
from tests.db_fixtures import add_permissions, create_database, dbws, person, set_fields, text  # noqa: F401
from tests.members_fixtures import as_user, call, hooks, mws  # noqa: F401
from tests.test_apply_changes import apply, op, tx
from tests.test_comment_notify import notes

SCHEMA = {
    "title": {"name": "이름", "type": "title"},
    "asg": {"name": "담당", "type": "person"},
    "st": {"name": "상태", "type": "status"},
    "memo": {"name": "메모", "type": "text"},
    "due": {"name": "마감", "type": "date"},
}


@pytest.fixture(autouse=True)
def _reset():
    reset_throttle()


async def setp(client, s, row, pid, value) -> int:
    return (await apply(client, tx(op("block", row, ["properties", pid], "set", value, space_id=s)))).status_code


@pytest.fixture
async def ad(client, dbws):
    d = await create_database(client, dbws["space"], dbws["team_home"], schema=SCHEMA, rows=[{"title": "행"}])
    return {**dbws, "d": d, "R": d["rows"][0], "c": d["collection"]}


async def test_assignment_notifies(client, db, ad, hooks):
    s, r, u2 = ad["space"], ad["R"], ad["u2"]
    hooks.clear()
    res = await apply(client, tx(op("block", r, ["properties", "asg"], "set", person(u2), space_id=s)))
    assert res.status_code == 200
    [n] = await notes(db, u2)
    assert n["type"] == "property_mention" and n["actor_id"] == ad["u1"]
    assert n["activity"] == {"page_id": r, "kind": "property_mention", "property": "asg", "property_name": "담당",
                             "collection_id": ad["c"]}
    assert any(ch.table == "notification" and ch.record["id"] == n["id"] for changes, _ in hooks for ch in changes)
    assert n["id"] not in res.json()["recordMap"].get("notification", {})


async def test_assignment_rules(client, db, ad):
    s, r, u1, u2, u3 = ad["space"], ad["R"], ad["u1"], ad["u2"], ad["u3"]
    assert await setp(client, s, r, "asg", person(u1)) == 200
    assert await notes(db, u1) == []
    assert await setp(client, s, r, "asg", person(u2)) == 200
    assert await setp(client, s, r, "asg", person(u2, u3)) == 200
    assert len(await notes(db, u2)) == 1 and len(await notes(db, u3)) == 1
    # 새 행을 담당자와 함께 만들면 받는다
    d2 = await create_database(client, s, ad["team_home"], schema=SCHEMA,
                               rows=[{"title": "새", "props": {"asg": person(u2)}}])
    assert len(await notes(db, u2)) == 2
    # 알림 끔
    col = await get_record(db, "collection", d2["collection"])
    await set_fields(db, "collection", d2["collection"],
                     schema={**col["schema"], "asg": {**SCHEMA["asg"], "notification_mode": "none"}})
    assert await setp(client, s, d2["rows"][0], "asg", person(u2, u3)) == 200
    assert len(await notes(db, u3)) == 1
    # 사용자와 그룹: 그룹 멤버도 받는다
    g = (await call(client, "createGroup", {"spaceId": s, "name": "영업", "memberIds": [u2, u3]})).json()["group"]["id"]
    await set_fields(db, "collection", d2["collection"],
                     schema={**col["schema"], "asg": {**SCHEMA["asg"], "notification_mode": "users_and_groups"}})
    assert await setp(client, s, d2["rows"][0], "asg", []) == 200  # 이미 값에 있던 사람은 그룹으로 다시 받지 않는다
    reset_throttle()
    assert await setp(client, s, d2["rows"][0], "asg", [["‣", [["g", g, s]]]]) == 200
    assert len(await notes(db, u2)) == 3 and len(await notes(db, u3)) == 2


async def test_assignment_needs_access(client, db, dbws):
    d = await create_database(client, dbws["space"], dbws["private"], schema=SCHEMA, rows=[{"title": "행"}])
    assert await setp(client, dbws["space"], d["rows"][0], "asg", person(dbws["u3"])) == 200
    assert await notes(db, dbws["u3"]) == []


async def test_assignment_throttled(client, db, ad):
    s, r, u2 = ad["space"], ad["R"], ad["u2"]
    assert await setp(client, s, r, "asg", person(u2)) == 200
    assert await setp(client, s, r, "asg", []) == 200
    assert await setp(client, s, r, "asg", person(u2)) == 200
    assert len(await notes(db, u2)) == 1


async def test_follow_updates(client, db, ad):
    s, r, u2, u3 = ad["space"], ad["R"], ad["u2"], ad["u3"]
    await as_user(client, "kim@example.com")
    await call(client, "setPageNotifySettings", {"pageId": r, "level": "all_updates"})
    await as_user(client, "lee@example.com")
    await call(client, "setPageNotifySettings", {"pageId": r, "level": "important_updates"})
    await as_user(client, "hong@example.com")
    assert await setp(client, s, r, "memo", text("메모")) == 200
    [n] = await notes(db, u2)
    assert n["type"] == "page_edit" and n["activity"]["properties"] == [{"id": "memo", "name": "메모"}]
    assert await notes(db, u3) == []
    assert await setp(client, s, r, "st", text("진행")) == 200
    [n3] = await notes(db, u3)
    assert n3["activity"]["properties"] == [{"id": "st", "name": "상태"}]
    await as_user(client, "kim@example.com")
    reset_throttle()
    assert await setp(client, s, r, "memo", text("u2 수정")) == 200
    assert len(await notes(db, u2)) == 1


async def test_follow_updates_throttled(client, db, ad):
    s, r, u2 = ad["space"], ad["R"], ad["u2"]
    await as_user(client, "kim@example.com")
    await call(client, "setPageNotifySettings", {"pageId": r, "level": "all_updates"})
    await as_user(client, "hong@example.com")
    assert await setp(client, s, r, "memo", text("1")) == 200
    assert await setp(client, s, r, "memo", text("2")) == 200
    assert len(await notes(db, u2)) == 1


async def test_rejected_call_creates_no_notification(client, db, dbws):
    s = dbws["space"]
    d = await create_database(client, s, dbws["private"], schema=SCHEMA, rows=[{"title": "행"}])
    await add_permissions(db, d["block"], {"type": "user_permission", "user_id": dbws["u2"], "role": "editor"},
                          {"type": "user_permission", "user_id": dbws["u3"], "role": "reader"})
    await as_user(client, "lee@example.com")
    res = await apply(client, tx(
        op("block", d["rows"][0], ["properties", "asg"], "set", person(dbws["u2"]), space_id=s),
        op("block", dbws["private"], ["properties", "title"], "set", text("남의 페이지"), space_id=s),
    ))
    assert res.status_code == 403
    assert await notes(db, dbws["u2"]) == []
