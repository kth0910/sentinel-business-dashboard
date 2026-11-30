import itertools

from app.records.store import get_record
from tests.members_fixtures import add_now, as_user, call, hooks, mws  # noqa: F401

_seq = itertools.count(1)


async def _restrict(client, space_id, value):
    n = next(_seq)
    res = await client.post("/api/rpc/applyChanges", json={
        "requestId": f"grp-r{n}", "transactions": [{"id": f"grp-t{n}", "spaceId": space_id, "operations": [{
            "pointer": {"table": "space", "id": space_id, "spaceId": space_id}, "path": ["settings"],
            "command": "update", "args": {"restrict_group_creation": value},
        }]}],
    })
    assert res.status_code == 200, res.text


async def _groups(db, space_id):
    return (await get_record(db, "space", space_id))["settings"].get("groups") or []


async def _setup(client, db, mws):
    await add_now(db, mws["space"], mws["u2"], "editor")
    await add_now(db, mws["space"], mws["u3"], "editor")
    await as_user(client, "kim@example.com")


async def _create(client, mws, members=None, name="영업1팀"):
    res = await call(client, "createGroup", {"spaceId": mws["space"], "name": name, "memberIds": members or [mws["u2"]]})
    assert res.status_code == 200, res.text
    return res.json()["group"]


async def test_create_group(client, db, mws):
    await _setup(client, db, mws)
    res = await call(client, "createGroup", {
        "spaceId": mws["space"], "name": "  영업1팀  ", "memberIds": [mws["u2"], mws["u4"]],
    })
    assert res.status_code == 200, res.text
    body = res.json()
    g = body["group"]
    assert g["name"] == "영업1팀"
    assert g["member_ids"] == [mws["u2"]]
    assert g["owner_ids"] == [mws["u2"]]
    assert g["created_by_id"] == mws["u2"]
    assert body["recordMap"]["space"][mws["space"]]
    assert (await _groups(db, mws["space"]))[0]["id"] == g["id"]
    long = await call(client, "createGroup", {"spaceId": mws["space"], "name": "가" * 101, "memberIds": []})
    assert len(long.json()["group"]["name"]) == 100


async def test_create_group_rules(client, db, mws):
    await _setup(client, db, mws)
    res = await call(client, "createGroup", {"spaceId": mws["space"], "name": "   ", "memberIds": []})
    assert (res.status_code, res.json()["message"]) == (400, "그룹 이름을 입력하세요.")
    await as_user(client, "hong@example.com")
    await _restrict(client, mws["space"], True)
    await as_user(client, "kim@example.com")
    res = await call(client, "createGroup", {"spaceId": mws["space"], "name": "a", "memberIds": []})
    assert (res.status_code, res.json()["message"]) == (
        403, "워크스페이스 소유자와 멤버 관리자만 권한 그룹을 추가할 수 있습니다.")
    await as_user(client, "hong@example.com")
    res = await call(client, "createGroup", {"spaceId": mws["space"], "name": "a", "memberIds": []})
    assert res.status_code == 200
    await as_user(client, "park@example.com")
    res = await call(client, "createGroup", {"spaceId": mws["space"], "name": "a", "memberIds": []})
    assert (res.status_code, res.json()["message"]) == (403, "이 워크스페이스의 멤버가 아닙니다.")


async def test_update_group_by_owner_or_admin(client, db, mws):
    await _setup(client, db, mws)
    g = await _create(client, mws)
    await as_user(client, "lee@example.com")
    res = await call(client, "updateGroup", {"spaceId": mws["space"], "groupId": g["id"], "name": "x"})
    assert (res.status_code, res.json()["message"]) == (403, "그룹 소유자와 워크스페이스 관리자만 이 그룹을 관리할 수 있습니다.")
    await as_user(client, "kim@example.com")
    res = await call(client, "updateGroup", {"spaceId": mws["space"], "groupId": g["id"], "name": " 새 이름 "})
    assert res.status_code == 200 and res.json()["group"]["name"] == "새 이름"
    res = await call(client, "updateGroup", {"spaceId": mws["space"], "groupId": g["id"], "name": " "})
    assert res.status_code == 400
    await as_user(client, "hong@example.com")
    res = await call(client, "updateGroup", {
        "spaceId": mws["space"], "groupId": g["id"], "memberIds": [mws["u2"], mws["u3"], mws["u4"]]})
    assert res.status_code == 200
    assert res.json()["group"]["member_ids"] == [mws["u2"], mws["u3"]]
    res = await call(client, "updateGroup", {
        "spaceId": mws["space"], "groupId": g["id"], "ownerIds": [mws["u3"], mws["u4"]]})
    assert res.status_code == 200
    assert res.json()["group"]["owner_ids"] == [mws["u3"]]
    stored = (await _groups(db, mws["space"]))[0]
    assert stored["owner_ids"] == [mws["u3"]] and stored["name"] == "새 이름"
    res = await call(client, "updateGroup", {"spaceId": mws["space"], "groupId": "nope", "name": "x"})
    assert (res.status_code, res.json()["message"]) == (404, "그룹을 찾을 수 없습니다.")


async def test_delete_group(client, db, mws):
    await _setup(client, db, mws)
    g = await _create(client, mws)
    other = await _create(client, mws, name="두번째")
    await as_user(client, "lee@example.com")
    res = await call(client, "deleteGroup", {"spaceId": mws["space"], "groupId": g["id"]})
    assert res.status_code == 403
    await as_user(client, "kim@example.com")
    res = await call(client, "deleteGroup", {"spaceId": mws["space"], "groupId": g["id"]})
    assert res.status_code == 200 and "recordMap" in res.json()
    assert [x["id"] for x in await _groups(db, mws["space"])] == [other["id"]]
    res = await call(client, "deleteGroup", {"spaceId": mws["space"], "groupId": g["id"]})
    assert (res.status_code, res.json()["message"]) == (404, "그룹을 찾을 수 없습니다.")


async def test_former_member_cannot_manage_group(client, db, mws):
    await _setup(client, db, mws)
    g = await _create(client, mws)
    await as_user(client, "hong@example.com")
    res = await call(client, "removeMember", {"spaceId": mws["space"], "userId": mws["u2"]})
    assert res.status_code == 200
    await as_user(client, "kim@example.com")
    for name, extra in (("updateGroup", {"name": "x"}), ("deleteGroup", {})):
        res = await call(client, name, {"spaceId": mws["space"], "groupId": g["id"], **extra})
        assert (res.status_code, res.json()["message"]) == (403, "이 워크스페이스의 멤버가 아닙니다.")
    stored = await _groups(db, mws["space"])
    assert [(x["id"], x["name"]) for x in stored] == [(g["id"], "영업1팀")]
