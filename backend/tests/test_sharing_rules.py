"""공유 쓰기 규칙(app.sharing.policy, guard): 공개 링크 거절, 게스트 정책, permissions_pre_unlink, 옮겨서 권한 얻기 막기."""
from app.records.permissions import Lookup, effective_role
from app.records.store import get_record, new_id
from tests.db_fixtures import add_permissions, private_page, set_fields, text
from tests.members_fixtures import add_now, as_user, call, mws  # noqa: F401
from tests.test_apply_changes import apply, op, tx


def _perm(uid, role):
    return {"type": "user_permission", "user_id": uid, "role": role}


PUBLIC = {"type": "public_permission", "role": "reader"}


def _new_block(sp, bid, parent, type_="page", **extra):
    return [
        op("block", bid, [], "set", {"id": bid, "type": type_, "properties": {"title": text(bid[:4])}, "parent_id": parent,
                                     "parent_table": "block", "alive": True, "space_id": sp, **extra}, space_id=sp),
        op("block", parent, ["content"], "listAfter", {"id": bid}, space_id=sp),
    ]


async def _run(client, *ops):
    return await apply(client, tx(*ops))


async def _setup(client, db, mws):
    """u2·u3 editor 멤버, u4 비멤버. u1의 개인 페이지 P 아래 하위 페이지 C·E, 토글 T(안에 하위 페이지 D), 문단 X.
    u2의 개인 페이지 Q. 마지막에 u1로 로그인한 상태."""
    sp = mws["space"]
    await add_now(db, sp, mws["u2"], "editor")
    await add_now(db, sp, mws["u3"], "editor")
    await db.commit()
    await as_user(client, "kim@example.com")
    q = new_id()
    rm = (await call(client, "loadAccountData")).json()["recordMap"]
    view = next(e["value"]["value"] for e in rm["space_view"].values() if e["value"]["value"]["space_id"] == sp)
    res = await _run(
        client,
        op("block", q, [], "set", {"id": q, "type": "page", "properties": {"title": text("Q")}, "parent_id": sp,
                                   "parent_table": "space", "alive": True, "space_id": sp,
                                   "permissions": [_perm(mws["u2"], "editor")]}, space_id=sp),
        op("space_view", view["id"], ["private_pages"], "listAfter", {"id": q}, space_id=sp),
    )
    assert res.status_code == 200, res.text
    await as_user(client, "hong@example.com")
    p = await private_page(client)
    c, e, t, d, x = (new_id() for _ in range(5))
    res = await _run(
        client, *_new_block(sp, c, p), *_new_block(sp, e, p), *_new_block(sp, t, p, "toggle"), *_new_block(sp, d, t),
        *_new_block(sp, x, p, "text"),
    )
    assert res.status_code == 200, res.text
    return {**mws, "P": p, "Q": q, "C": c, "E": e, "T": t, "D": d, "X": x}


async def _perms(db, bid):
    return (await get_record(db, "block", bid)).get("permissions") or []


def _set_perms(sp, bid, perms):
    return op("block", bid, [], "update", {"permissions": perms}, space_id=sp)


def _move(sp, bid, old_parent, new_parent):
    """화면 MoveTo.tsx와 같은 연산: 부모 바꾸기, 옛 부모 content에서 빼기, 새 부모 content에 넣기."""
    return [
        op("block", bid, [], "update", {"parent_id": new_parent, "parent_table": "block"}, space_id=sp),
        op("block", old_parent, ["content"], "listRemove", {"id": bid}, space_id=sp),
        op("block", new_parent, ["content"], "listAfter", {"id": bid}, space_id=sp),
    ]


async def test_public_permission_refused(client, db, mws):
    w = await _setup(client, db, mws)
    sp, p = w["space"], w["P"]
    before = await _perms(db, p)
    res = await _run(client, _set_perms(sp, p, [*before, PUBLIC]))
    assert res.status_code == 403, res.text
    assert await _perms(db, p) == before
    # 이미 남아 있는 공개 링크를 지우는 것은 된다
    await set_fields(db, "block", p, permissions=[*before, PUBLIC])
    res = await _run(client, _set_perms(sp, p, before))
    assert res.status_code == 200, res.text
    assert await _perms(db, p) == before
    # 새 페이지에 심어도 막는다
    res = await _run(client, *_new_block(sp, new_id(), p, permissions=[PUBLIC]))
    assert res.status_code == 403, res.text
    # 남아 있는 공개 링크의 역할을 낮추기는 되고, 올리기는 안 된다
    await set_fields(db, "block", p, permissions=[*before, {**PUBLIC, "role": "editor"}])
    res = await _run(client, _set_perms(sp, p, [*before, PUBLIC]))
    assert res.status_code == 200, res.text
    assert await _perms(db, p) == [*before, PUBLIC]
    res = await _run(client, _set_perms(sp, p, [*before, {**PUBLIC, "role": "read_and_write"}]))
    assert res.status_code == 403, res.text


async def test_guest_policy(client, db, mws):
    w = await _setup(client, db, mws)
    sp, p, c = w["space"], w["P"], w["C"]
    # 기본값: 게스트를 넣을 수 있다
    res = await _run(client, _set_perms(sp, c, [_perm(w["u4"], "reader")]))
    assert res.status_code == 200, res.text
    await add_permissions(db, p, _perm(w["u2"], "editor"))
    await set_fields(db, "space", sp, disable_guests=True)
    before = await _perms(db, p)
    await as_user(client, "kim@example.com")
    res = await _run(client, _set_perms(sp, p, [*before, _perm(w["u4"], "reader")]))
    assert res.status_code == 403, res.text
    await as_user(client, "hong@example.com")  # 소유자는 예외
    res = await _run(client, _set_perms(sp, p, [*before, _perm(w["u4"], "reader")]))
    assert res.status_code == 200, res.text
    await as_user(client, "kim@example.com")  # 이미 있는 게스트의 역할 바꾸기는 새 게스트가 아니다
    res = await _run(client, _set_perms(sp, p, [*before, _perm(w["u4"], "comment_only")]))
    assert res.status_code == 200, res.text
    # 새 하위 페이지에 게스트를 실어 만들기
    res = await _run(client, *_new_block(sp, new_id(), p, permissions=[_perm(w["u2"], "editor"), _perm(w["u4"], "reader")]))
    assert res.status_code == 403, res.text
    res = await _run(client, *_new_block(sp, new_id(), p, permissions=[_perm(w["u2"], "editor")]))
    assert res.status_code == 200, res.text
    # 팀 페이지(u2는 팀 멤버라 전체 권한): 팀 설정이 공간 설정보다 앞선다
    home = w["team_home"]
    team = await get_record(db, "team", w["team"])
    await set_fields(db, "space", sp, disable_guests=False)
    await set_fields(db, "team", w["team"], settings={**(team.get("settings") or {}), "disable_guests": True})
    res = await _run(client, _set_perms(sp, home, [*(await _perms(db, home)), _perm(w["u4"], "reader")]))
    assert res.status_code == 403, res.text
    await set_fields(db, "space", sp, disable_guests=True)
    await set_fields(db, "team", w["team"], settings={**(team.get("settings") or {}), "disable_guests": False})
    res = await _run(client, _set_perms(sp, home, [*(await _perms(db, home)), _perm(w["u4"], "reader")]))
    assert res.status_code == 200, res.text


async def test_pre_unlink_needs_full_access(client, db, mws):
    w = await _setup(client, db, mws)
    sp, c = w["space"], w["C"]
    await add_permissions(db, w["P"], _perm(w["u2"], "read_and_write"))
    await as_user(client, "kim@example.com")
    res = await _run(client, op("block", c, ["permissions_pre_unlink"], "set", [_perm(w["u2"], "editor")], space_id=sp))
    assert res.status_code == 403, res.text
    assert (await get_record(db, "block", c)).get("permissions_pre_unlink") is None
    await as_user(client, "hong@example.com")
    res = await _run(client, op("block", c, ["permissions_pre_unlink"], "set", [_perm(w["u2"], "editor")], space_id=sp))
    assert res.status_code == 200, res.text


async def _tree(db, w):
    return {k: await get_record(db, "block", w[k]) for k in ("P", "Q", "C", "E")}


async def test_move_cannot_raise_own_role(client, db, mws):
    w = await _setup(client, db, mws)
    sp, p, q, c, e = w["space"], w["P"], w["Q"], w["C"], w["E"]
    await add_permissions(db, p, _perm(w["u2"], "read_and_write"))
    await as_user(client, "kim@example.com")
    stored = await _tree(db, w)
    res = await _run(client, *_move(sp, c, p, q))
    assert res.status_code == 403, res.text
    assert await _tree(db, w) == stored
    # 두 호출로 나눠도: P 안의 다른 하위 페이지 아래로는 되고(역할 그대로), 거기서 Q로는 안 된다
    res = await _run(client, *_move(sp, c, p, e))
    assert res.status_code == 200, res.text
    assert (await get_record(db, "block", c))["parent_id"] == e
    res = await _run(client, *_move(sp, c, e, q))
    assert res.status_code == 403, res.text
    assert (await get_record(db, "block", c))["parent_id"] == e
    assert c not in ((await get_record(db, "block", q)).get("content") or [])
    # 전체 권한을 받으면 옮길 수 있다
    await add_permissions(db, c, _perm(w["u2"], "editor"))
    res = await _run(client, *_move(sp, c, e, q))
    assert res.status_code == 200, res.text
    assert (await get_record(db, "block", c))["parent_id"] == q


async def test_move_container_with_page(client, db, mws):
    w = await _setup(client, db, mws)
    sp, p, q = w["space"], w["P"], w["Q"]
    await add_permissions(db, p, _perm(w["u2"], "read_and_write"))
    await as_user(client, "kim@example.com")
    res = await _run(client, *_move(sp, w["T"], p, q))
    assert res.status_code == 403, res.text
    assert (await get_record(db, "block", w["T"]))["parent_id"] == p
    # 하위 페이지가 없는 본문 블록은 복사·붙여 넣기와 같아서 옮길 수 있다
    res = await _run(client, *_move(sp, w["X"], p, q))
    assert res.status_code == 200, res.text
    assert (await get_record(db, "block", w["X"]))["parent_id"] == q


async def _role(db, block_id, user_id):
    return await effective_role(Lookup(db), block_id, user_id)


async def test_move_container_with_hidden_page(client, db, mws):
    """content에서 뺀 하위 페이지도 parent_id로는 그 블록에서 상속한다: 숨겨 두고 옮겨도 막는다."""
    w = await _setup(client, db, mws)
    sp, p, q, t, d = w["space"], w["P"], w["Q"], w["T"], w["D"]
    await add_permissions(db, p, _perm(w["u2"], "read_and_write"))
    await as_user(client, "kim@example.com")
    # 한 호출: T의 content에서 D를 빼면서 T를 옮기기
    res = await _run(client, *_move(sp, t, p, q), op("block", t, ["content"], "listRemove", {"id": d}, space_id=sp))
    assert res.status_code == 403, res.text
    assert (await get_record(db, "block", t))["parent_id"] == p
    # 여러 호출: D를 지운 상태(alive false)로 T를 옮기기
    res = await _run(client, op("block", d, [], "update", {"alive": False}, space_id=sp))
    assert res.status_code == 200, res.text
    res = await _run(client, *_move(sp, t, p, q))
    assert res.status_code == 403, res.text
    assert (await get_record(db, "block", t))["parent_id"] == p
    assert await _role(db, d, w["u2"]) == "read_and_write"


async def test_page_type_change_needs_full_access(client, db, mws):
    """페이지를 본문 블록으로 바꿔(type) 옮긴 뒤 되돌리는 우회: 첫 호출부터 막는다. 전체 권한자는 바꿀 수 있다."""
    w = await _setup(client, db, mws)
    sp, p, c = w["space"], w["P"], w["C"]
    await add_permissions(db, p, _perm(w["u2"], "read_and_write"))
    await as_user(client, "kim@example.com")
    res = await _run(client, op("block", c, [], "update", {"type": "text"}, space_id=sp))
    assert res.status_code == 403, res.text
    assert (await get_record(db, "block", c))["type"] == "page"
    res = await _run(client, *_move(sp, c, p, w["Q"]))
    assert res.status_code == 403, res.text
    assert await _role(db, c, w["u2"]) == "read_and_write"
    await as_user(client, "hong@example.com")
    res = await _run(client, op("block", w["E"], [], "update", {"type": "text"}, space_id=sp))
    assert res.status_code == 200, res.text
    assert (await get_record(db, "block", w["E"]))["type"] == "text"
