"""다른 워크스페이스로 복제(원본 move.ts getMoveTargets·duplicateToSpace)."""
from app.records.seed import space_view_of
from app.records.store import children_of, get_record, new_id
from tests.db_fixtures import add_permissions, create_database, dbws, set_fields, text  # noqa: F401
from tests.members_fixtures import add_now, as_user, call, hooks, mws  # noqa: F401
from tests.test_apply_changes import apply, op, title_of, tx


async def _page(client, space_id, parent_id, title, parent_table="block"):
    pid, body = new_id(), new_id()
    list_op = (op("block", parent_id, ["content"], "listAfter", {"id": pid}, space_id=space_id) if parent_table == "block"
               else op("team", parent_id, ["team_pages"], "listAfter", {"id": pid}, space_id=space_id))
    res = await apply(client, tx(
        op("block", pid, [], "set", {"id": pid, "type": "page", "properties": {"title": text(title)}, "parent_id": parent_id,
                                     "parent_table": parent_table, "alive": True, "space_id": space_id}, space_id=space_id),
        list_op,
        op("block", body, [], "set", {"id": body, "type": "text", "properties": {"title": text(f"{title} 본문")},
                                      "parent_id": pid, "parent_table": "block", "alive": True, "space_id": space_id},
           space_id=space_id),
        op("block", pid, ["content"], "listAfter", {"id": body}, space_id=space_id),
    ))
    assert res.status_code == 200, res.text
    return pid


async def _second_space(client, db):
    """u1(홍길동)이 만든 두 번째 워크스페이스: (space ID, 기본 팀 ID)."""
    res = await call(client, "createWorkspace", {"name": "개발팀"})
    assert res.status_code == 200, res.text
    space = await get_record(db, "space", res.json()["spaceId"])
    return space["id"], space["default_team_ids"][0]


async def test_move_targets(client, db, dbws):
    w = dbws
    b_space, b_team = await _second_space(client, db)
    res = await call(client, "getMoveTargets", {"spaceId": b_space})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["spaceId"] == b_space and body["teamIds"] == [b_team]
    assert b_team in body["recordMap"]["team"] and b_space in body["recordMap"]["space"]
    await as_user(client, "kim@example.com")
    assert (await call(client, "getMoveTargets", {"spaceId": b_space})).status_code == 403
    assert (await call(client, "getMoveTargets", {"spaceId": w["space"]})).status_code == 200


async def test_duplicate_to_space(client, db, dbws):
    w = dbws
    p = await _page(client, w["space"], w["team_home"], "원본")
    child = await _page(client, w["space"], p, "하위")
    d = await create_database(client, w["space"], p, rows=[{"title": "행1"}, {"title": "행2"}])
    b_space, b_team = await _second_space(client, db)
    res = await call(client, "duplicateToSpace", {"blockIds": [p], "spaceId": b_space, "parent": {"kind": "private"}})
    assert res.status_code == 200, res.text
    body = res.json()
    nid = body["blockIds"][0]
    assert body["spaceId"] == b_space and body["domain"]
    assert nid in body["recordMap"]["block"]
    new = await get_record(db, "block", nid)
    assert new["space_id"] == b_space and new["parent_table"] == "space" and new["copied_from"] == p
    assert title_of(new) == "원본"
    assert new["permissions"][0]["user_id"] == w["u1"] and new["permissions"][0]["role"] == "editor"
    sv = await space_view_of(db, w["u1"], b_space)
    assert sv["private_pages"][0] == nid
    kids = [await get_record(db, "block", c) for c in new["content"]]
    assert {k["copied_from"] for k in kids} >= {child, d["block"]}
    assert all(k["space_id"] == b_space for k in kids)
    new_db = next(k for k in kids if k["copied_from"] == d["block"])
    col = await get_record(db, "collection", new_db["collection_id"])
    assert col["space_id"] == b_space and col["id"] != d["collection"]
    rows = [r for r in await children_of(db, "block", col["id"]) if r.get("parent_table") == "collection"]
    assert sorted(title_of(r) for r in rows) == ["행1", "행2"]
    # 원본은 그대로
    assert (await get_record(db, "block", p))["space_id"] == w["space"]

    # 팀스페이스와 페이지 아래로
    res = await call(client, "duplicateToSpace", {"blockIds": [child], "spaceId": b_space, "parent": {"kind": "team", "teamId": b_team}})
    assert res.status_code == 200, res.text
    team = await get_record(db, "team", b_team)
    assert team["team_pages"][-1] == res.json()["blockIds"][0]
    res = await call(client, "duplicateToSpace", {"blockIds": [child], "spaceId": b_space, "parent": {"kind": "page", "pageId": nid}})
    assert res.status_code == 200, res.text
    assert (await get_record(db, "block", nid))["content"][-1] == res.json()["blockIds"][0]


async def test_duplicate_to_space_rules(client, db, dbws):
    w = dbws
    # 팀 페이지는 팀 멤버(김철수)에게 전체 권한을 주므로 홍길동의 개인 페이지 아래에서 시작한다
    p = await _page(client, w["space"], w["private"], "원본")
    b_space, b_team = await _second_space(client, db)
    priv = {"kind": "private"}
    # 같은 공간, 페이지가 아닌 블록, 없는 블록
    assert (await call(client, "duplicateToSpace", {"blockIds": [p], "spaceId": w["space"], "parent": priv})).status_code == 400
    body_block = (await get_record(db, "block", p))["content"][0]
    assert (await call(client, "duplicateToSpace", {"blockIds": [body_block], "spaceId": b_space, "parent": priv})).status_code == 400
    assert (await call(client, "duplicateToSpace", {"blockIds": [new_id()], "spaceId": b_space, "parent": priv})).status_code == 404
    assert (await call(client, "duplicateToSpace", {"blockIds": [], "spaceId": b_space, "parent": priv})).status_code == 400
    # 다른 공간의 팀, 없는 팀
    a_team = {"kind": "team", "teamId": w["team"]}
    assert (await call(client, "duplicateToSpace", {"blockIds": [p], "spaceId": b_space, "parent": a_team})).status_code == 404
    # 원본 공간이 다른 워크스페이스로 옮기기를 막음
    space = await get_record(db, "space", w["space"])
    await set_fields(db, "space", w["space"], settings={**space["settings"], "disable_move_to_space": True})
    assert (await call(client, "duplicateToSpace", {"blockIds": [p], "spaceId": b_space, "parent": priv})).status_code == 403
    await set_fields(db, "space", w["space"], settings=space["settings"])

    # 김철수: 대상 공간 멤버가 아니면 403, 멤버여도 원본 페이지 편집 권한만 있으면 403
    await as_user(client, "kim@example.com")
    assert (await call(client, "duplicateToSpace", {"blockIds": [p], "spaceId": b_space, "parent": priv})).status_code == 403
    await add_now(db, b_space, w["u2"], "editor")
    await add_permissions(db, p, {"type": "user_permission", "user_id": w["u2"], "role": "read_and_write"})
    res = await call(client, "duplicateToSpace", {"blockIds": [p], "spaceId": b_space, "parent": priv})
    assert res.status_code == 403 and "전체 권한" in res.json()["message"]
    # 대상 공간에서 편집할 수 없는 페이지 아래로는 안 됨(홍길동의 개인 페이지)
    await add_permissions(db, p, {"type": "user_permission", "user_id": w["u2"], "role": "editor"})
    b_private = (await space_view_of(db, w["u1"], b_space))["private_pages"][0]
    res = await call(client, "duplicateToSpace", {"blockIds": [p], "spaceId": b_space, "parent": {"kind": "page", "pageId": b_private}})
    assert res.status_code == 403
    res = await call(client, "duplicateToSpace", {"blockIds": [p], "spaceId": b_space, "parent": priv})
    assert res.status_code == 200, res.text


async def test_duplicate_to_space_hides(client, db, dbws):
    """복제하는 사람이 읽을 수 없는 하위 페이지(공유를 끊은 것)는 복사되지 않는다."""
    w = dbws
    p = await _page(client, w["space"], w["private"], "원본")
    secret = await _page(client, w["space"], p, "비밀")
    b_space, _ = await _second_space(client, db)
    await add_now(db, b_space, w["u2"], "editor")
    await add_permissions(db, p, {"type": "user_permission", "user_id": w["u2"], "role": "editor"})
    await set_fields(db, "block", secret, permissions_unlinked=True,
                     permissions=[{"type": "user_permission", "user_id": w["u1"], "role": "editor"}])
    await as_user(client, "kim@example.com")
    res = await call(client, "duplicateToSpace", {"blockIds": [p], "spaceId": b_space, "parent": {"kind": "private"}})
    assert res.status_code == 200, res.text
    new = await get_record(db, "block", res.json()["blockIds"][0])
    copied = [(await get_record(db, "block", c))["copied_from"] for c in new["content"]]
    assert secret not in copied and len(copied) == 1
    assert "비밀" not in str(res.json()["recordMap"])
