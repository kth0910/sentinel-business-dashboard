"""공유 역할 계산: 그룹 공유(group_permission)와 검색 숨김의 그룹 분기(원본 permissions.ts rolesFrom·groupIdsOf)."""
from app.records.permissions import Lookup, effective_role, record_role
from app.records.store import get_record, new_id
from app.search.quickfind import hidden_from_search
from tests.db_fixtures import add_permissions, create_database, private_page, set_fields, text
from tests.members_fixtures import add_now, as_user, call, mws  # noqa: F401
from tests.test_apply_changes import apply, op, tx


async def _setup(client, db, mws):
    """u2·u3 editor 멤버, u1의 개인 페이지 P와 그 아래 하위 페이지 C, 그룹 g1 = {u2}."""
    await add_now(db, mws["space"], mws["u2"], "editor")
    await add_now(db, mws["space"], mws["u3"], "editor")
    await db.commit()
    await as_user(client, "hong@example.com")
    sp, p, c = mws["space"], await private_page(client), new_id()
    res = await apply(client, tx(
        op("block", c, [], "set", {"id": c, "type": "page", "properties": {"title": text("C")}, "parent_id": p,
                                   "parent_table": "block", "alive": True, "space_id": sp}, space_id=sp),
        op("block", p, ["content"], "listAfter", {"id": c}, space_id=sp),
    ))
    assert res.status_code == 200, res.text
    res = await call(client, "createGroup", {"spaceId": sp, "name": "영업1팀", "memberIds": [mws["u2"]]})
    assert res.status_code == 200, res.text
    return {**mws, "P": p, "C": c, "g1": res.json()["group"]["id"]}


def _group(gid, role):
    return {"type": "group_permission", "group_id": gid, "role": role}


async def _role(db, block_id, user_id):
    return await effective_role(Lookup(db), block_id, user_id)


async def test_group_permission_gives_role(client, db, mws):
    w = await _setup(client, db, mws)
    await add_permissions(db, w["P"], _group(w["g1"], "read_and_write"))
    assert await _role(db, w["P"], w["u2"]) == "read_and_write"
    assert await _role(db, w["C"], w["u2"]) == "read_and_write"
    assert await _role(db, w["P"], w["u3"]) == "none"


async def test_group_permission_needs_membership(client, db, mws):
    w = await _setup(client, db, mws)
    await add_permissions(db, w["P"], _group(w["g1"], "read_and_write"))
    space = await get_record(db, "space", w["space"])
    perms = [p for p in space["permissions"] if p.get("user_id") != w["u2"]]
    await set_fields(db, "space", w["space"], permissions=perms)
    groups = (await get_record(db, "space", w["space"]))["settings"]["groups"]
    assert w["u2"] in groups[0]["member_ids"]  # 그룹에는 남아 있다
    assert await _role(db, w["P"], w["u2"]) == "none"
    assert await _role(db, w["C"], w["u2"]) == "none"


async def test_deleted_group_gives_nothing(client, db, mws):
    w = await _setup(client, db, mws)
    await add_permissions(db, w["P"], _group(w["g1"], "read_and_write"))
    space = await get_record(db, "space", w["space"])
    await set_fields(db, "space", w["space"], settings={**space["settings"], "groups": []})
    assert await _role(db, w["P"], w["u2"]) == "none"


async def test_group_on_database_rows(client, db, mws):
    w = await _setup(client, db, mws)
    d = await create_database(client, w["space"], w["P"], rows=[{"title": "r1"}])
    await add_permissions(db, d["block"], _group(w["g1"], "reader"))
    lk = Lookup(db)
    assert await effective_role(lk, d["rows"][0], w["u2"]) == "reader"
    col = await get_record(db, "collection", d["collection"])
    assert await record_role(lk, "collection", col, w["u2"]) == "reader"
    assert await record_role(lk, "collection", col, w["u3"]) == "none"


async def test_hidden_from_search_group_branch(client, db, mws):
    w = await _setup(client, db, mws)
    await add_permissions(
        db, w["P"], {"type": "space_permission", "role": "reader", "unlisted": True}, _group(w["g1"], "reader"),
    )
    page = await get_record(db, "block", w["P"])
    assert await hidden_from_search(Lookup(db), page, w["u2"]) is False  # 그룹 권한이 있다
    assert await hidden_from_search(Lookup(db), page, w["u3"]) is True  # 방문 기록 없음
