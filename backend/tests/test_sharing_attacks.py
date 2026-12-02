"""공유 최종 검토(2026-12-02)의 공격 시나리오 회귀 테스트. 공격은 "막혀야 한다"는 기대로 쓴다.
검토 결과와 보류한 것: docs/superpowers/plans/2026-12-02-sharing-review.md"""
from app.records.permissions import Lookup, effective_role
from app.records.store import get_record, new_id
from tests.db_fixtures import add_permissions, create_database, set_fields, text
from tests.members_fixtures import as_user, call
from tests.share_fixtures import mws, perm, perms_of, sws  # noqa: F401
from tests.test_apply_changes import apply, op, tx


async def _role(db, bid, uid):
    return await effective_role(Lookup(db), bid, uid)


async def _new_page(client, sp, parent_id, parent_table="block", **extra) -> str:
    pid = new_id()
    res = await apply(client, tx(
        op("block", pid, [], "set", {"id": pid, "type": "page", "properties": {"title": text("공격용")},
                                     "parent_id": parent_id, "parent_table": parent_table, "alive": True,
                                     "space_id": sp, **extra}, space_id=sp),
    ))
    assert res.status_code == 200, res.text
    return pid


async def _own_private(client, sp, uid) -> str:
    """지금 로그인한 사람의 워크스페이스 직속 개인 페이지(본인만 editor)."""
    return await _new_page(client, sp, sp, "space", permissions=[perm(uid, "editor")])


def _move(sp, bid, parent_id, parent_table="block"):
    return op("block", bid, [], "update", {"parent_id": parent_id, "parent_table": parent_table}, space_id=sp)


# ---------------------------------------------------------------- 1. 한 호출 안에서 잠깐 옮겨 권한 얻기

async def test_incall_move_then_share_child(client, db, sws):
    """read_and_write인 u2가 P를 잠깐 자기 개인 페이지 아래로 옮겨(호출 안 역할 editor) 하위 C에 자기 editor를 쓰고 되돌린다."""
    w = sws
    sp, p, c, u2 = w["space"], w["P"], w["C"], w["u2"]
    await add_permissions(db, p, perm(u2, "read_and_write"))
    stored_p = await get_record(db, "block", p)
    await as_user(client, "kim@example.com")
    m = await _own_private(client, sp, u2)
    assert await _role(db, c, u2) == "read_and_write"
    res = await apply(client, tx(
        _move(sp, p, m),
        op("block", c, [], "update", {"permissions": [perm(u2, "editor")]}, space_id=sp),
        _move(sp, p, stored_p["parent_id"], stored_p["parent_table"]),
    ))
    assert res.status_code == 403, res.text
    assert await _role(db, c, u2) == "read_and_write"


async def test_incall_move_then_unlink_locks_owner_out(client, db, sws):
    """같은 방법으로 u2(read_and_write)가 C의 공유를 끊어 소유자 u1을 내쫓고, 공범 u3에게 editor를 준다(자기 역할은 그대로)."""
    w = sws
    sp, p, c, u1, u2, u3 = w["space"], w["P"], w["C"], w["u1"], w["u2"], w["u3"]
    await add_permissions(db, p, perm(u2, "read_and_write"))
    stored_p = await get_record(db, "block", p)
    await as_user(client, "kim@example.com")
    m = await _own_private(client, sp, u2)
    res = await apply(client, tx(
        _move(sp, p, m),
        op("block", c, [], "update", {"permissions": [perm(u2, "read_and_write"), perm(u3, "editor")],
                                      "permissions_unlinked": True}, space_id=sp),
        _move(sp, p, stored_p["parent_id"], stored_p["parent_table"]),
    ))
    assert res.status_code == 403, res.text
    assert await _role(db, c, u1) == "editor" and await _role(db, c, u3) == "none"


async def test_incall_move_reparents_collection(client, db, sws):
    """u2(read_and_write)가 데이터베이스 블록을 잠깐 자기 페이지로 옮겨 collection의 부모를 자기 페이지로 바꾸고 블록은 되돌린다
    → 행들이 u2 페이지에서 상속해 editor가 된다."""
    w = sws
    sp, p, u2 = w["space"], w["P"], w["u2"]
    d = await create_database(client, sp, p, rows=[{"title": "행 1"}])
    await add_permissions(db, p, perm(u2, "read_and_write"))
    row = d["rows"][0]
    await as_user(client, "kim@example.com")
    m = await _own_private(client, sp, u2)
    assert await _role(db, row, u2) == "read_and_write"
    res = await apply(client, tx(
        _move(sp, d["block"], m),
        op("collection", d["collection"], [], "update", {"parent_id": m}, space_id=sp),
        _move(sp, d["block"], p),
    ))
    assert res.status_code == 403, res.text
    assert await _role(db, row, u2) == "read_and_write"


async def test_incall_move_keeps_legit_edits(client, db, sws):
    """막지 않아야 하는 것: 원래 전체 권한이 있으면 옮기면서 공유를 바꿀 수 있고, 편집 권한자는 본문 블록을 자기 페이지로
    옮기면서 그 글자를 고칠 수 있다(옮긴 뒤 역할이 저장된 역할을 넘지 않는 일)."""
    w = sws
    sp, p, c, u1, u2, u3 = w["space"], w["P"], w["C"], w["u1"], w["u2"], w["u3"]
    other = await _new_page(client, sp, p)
    res = await apply(client, tx(
        _move(sp, c, other),
        op("block", c, [], "update", {"permissions": [perm(u1, "editor"), perm(u3, "reader")]}, space_id=sp),
    ))
    assert res.status_code == 200, res.text
    assert await _role(db, c, u3) == "reader"

    para = new_id()
    res = await apply(client, tx(op("block", para, [], "set", {
        "id": para, "type": "text", "properties": {"title": text("문단")}, "parent_id": p, "parent_table": "block",
        "alive": True, "space_id": sp}, space_id=sp)))
    assert res.status_code == 200, res.text
    await add_permissions(db, p, perm(u2, "read_and_write"))
    await as_user(client, "kim@example.com")
    m = await _own_private(client, sp, u2)
    res = await apply(client, tx(
        _move(sp, para, m),
        op("block", para, ["properties", "title"], "set", text("옮긴 문단"), space_id=sp),
    ))
    assert res.status_code == 200, res.text
    assert (await get_record(db, "block", para))["parent_id"] == m


# ---------------------------------------------------------------- 4. 게스트 정책 우회

async def test_guest_policy_incall_move_out_of_team(client, db, sws):
    """팀 settings.disable_guests=True(공간은 허용). 팀 멤버 u2(editor, 소유자 아님)가 팀 페이지 X를 한 호출 안에서 개인 페이지로
    옮겨 게스트 u4를 넣고 다시 팀으로 되돌린다(team_of_block이 호출 중간 상태를 본다)."""
    w = sws
    sp, home, u2, u4 = w["space"], w["team_home"], w["u2"], w["u4"]
    x = await _new_page(client, sp, home)  # u1이 만든 팀 페이지
    team = await get_record(db, "team", w["team"])
    await set_fields(db, "team", w["team"], settings={**(team.get("settings") or {}), "disable_guests": True})
    await as_user(client, "kim@example.com")
    assert await _role(db, x, u2) == "editor"
    m = await _own_private(client, sp, u2)
    res = await apply(client, tx(
        _move(sp, x, m),
        op("block", x, ["permissions"], "set", [perm(u4, "reader")], space_id=sp),
        _move(sp, x, home),
    ))
    assert res.status_code == 403, res.text
    assert await _role(db, x, u4) == "none"


# ---------------------------------------------------------------- 8. restrictPageAccess가 지금보다 넓히기

async def _restrict(client, page_id, **body):
    return await call(client, "restrictPageAccess", {"pageId": page_id, **body})


async def test_restrict_with_unlinked_middle_ancestor(client, db, sws):
    """팀 홈 → A(공유 끊음, u1만) → X. u3(팀 멤버)은 X에 접근이 없다. u1이 X를 끊으면 팀 권한이 복사돼 u3이 접근을 얻는다."""
    w = sws
    sp, home, u1, u3 = w["space"], w["team_home"], w["u1"], w["u3"]
    a = await _new_page(client, sp, home)
    x = await _new_page(client, sp, a)
    await set_fields(db, "block", a, permissions=[perm(u1, "editor")], permissions_unlinked=True)
    assert await _role(db, x, u3) == "none"
    res = await _restrict(client, x)
    assert res.status_code == 200, res.text
    assert await _role(db, x, u3) == "none", await perms_of(db, x)


async def test_restrict_again_on_unlinked_page_adds_team(client, db, sws):
    """이미 끊긴 팀 페이지 X(u1, u2만)에서 u2를 빼는 restrict가 팀·워크스페이스 기본 권한을 다시 더한다."""
    w = sws
    sp, home, u1, u2, u3 = w["space"], w["team_home"], w["u1"], w["u2"], w["u3"]
    x = await _new_page(client, sp, home)
    await set_fields(db, "block", x, permissions=[perm(u1, "editor"), perm(u2, "reader")], permissions_unlinked=True)
    assert await _role(db, x, u3) == "none"
    res = await _restrict(client, x, removeUserId=u2)
    assert res.status_code == 200, res.text
    assert await _role(db, x, u3) == "none", await perms_of(db, x)


async def test_restrict_team_roles_none(client, db, sws):
    """open 팀의 workspace_page_role=none(팀 밖 멤버 접근 없음), default_page_role=none(팀 멤버 접근 없음).
    restrict가 none을 기본값(read_and_write·editor)으로 바꿔 복사하면 안 된다."""
    w = sws
    sp, home, u1, u2, u3 = w["space"], w["team_home"], w["u1"], w["u2"], w["u3"]
    x = await _new_page(client, sp, home)
    team = await get_record(db, "team", w["team"])
    await set_fields(db, "team", w["team"],
                     settings={**(team.get("settings") or {}), "type": "open", "workspace_page_role": "none",
                               "default_page_role": "none"},
                     membership=[{"user_id": u1, "role": "owner"}, {"user_id": u2, "role": "member"}])
    assert await _role(db, x, u2) == "none" and await _role(db, x, u3) == "none"
    res = await _restrict(client, x)
    assert res.status_code == 200, res.text
    got = {"u2(팀 멤버)": await _role(db, x, u2), "u3(팀 밖)": await _role(db, x, u3)}
    assert got == {"u2(팀 멤버)": "none", "u3(팀 밖)": "none"}, (got, await perms_of(db, x))


async def test_restrict_archived_team(client, db, sws):
    """보관된 open 팀: 팀 밖 멤버는 접근이 없다. restrict가 space_permission을 복사하면 안 된다."""
    w = sws
    sp, home, u1, u3 = w["space"], w["team_home"], w["u1"], w["u3"]
    x = await _new_page(client, sp, home)
    team = await get_record(db, "team", w["team"])
    await set_fields(db, "team", w["team"], archived_by=u1,
                     membership=[m for m in team["membership"] if m.get("user_id") != u3])
    assert await _role(db, x, u3) == "none"
    res = await _restrict(client, x)
    assert res.status_code == 200, res.text
    assert await _role(db, x, u3) == "none", await perms_of(db, x)


# ---------------------------------------------------------------- 9. 정보 노출

async def test_sharing_menu_private_team_name_to_guest(client, db, sws):
    """private 팀 페이지를 공유받은 게스트 u4에게 공유 메뉴가 팀 이름을 보낸다(팀 레코드는 빼지만 generalAccess에 이름이 있다)."""
    w = sws
    sp, home, u4 = w["space"], w["team_home"], w["u4"]
    x = await _new_page(client, sp, home, permissions=[perm(u4, "reader")])
    team = await get_record(db, "team", w["team"])
    await set_fields(db, "team", w["team"], name="비밀 인수합병 TF",
                     settings={**(team.get("settings") or {}), "type": "private"})
    await as_user(client, "park@example.com")
    res = await call(client, "getPageSharing", {"pageId": x})
    assert res.status_code == 200, res.text
    assert "비밀 인수합병 TF" not in res.text, res.json()["generalAccess"]


# ---------------------------------------------------------------- 막혀 있는지 확인(통과가 정상)

async def test_blocked_request_approval_rules(client, db, sws):
    """요청 승인: read_and_write는 승인 못 하고, 거절된 요청은 다시 승인되지 않는다."""
    w = sws
    p, u2, u3 = w["P"], w["u2"], w["u3"]
    await add_permissions(db, p, perm(u2, "read_and_write"))
    await as_user(client, "lee@example.com")
    res = await call(client, "requestPageAccess", {"pageId": p})
    assert res.status_code == 200, res.text
    rid = res.json()["requestId"]
    await as_user(client, "kim@example.com")
    res = await call(client, "decideAccessRequest", {"requestId": rid, "approve": True, "role": "editor"})
    assert res.status_code == 403, res.text
    await as_user(client, "hong@example.com")
    assert (await call(client, "decideAccessRequest", {"requestId": rid, "approve": False})).status_code == 200
    res = await call(client, "decideAccessRequest", {"requestId": rid, "approve": True, "role": "editor"})
    assert res.status_code == 200 and res.json().get("already") is True, res.text
    assert await _role(db, p, u3) == "none"


async def test_blocked_restore_planted_guest(client, db, sws):
    """게스트 금지 공간: 소유자 아닌 전체 권한자가 permissions_pre_unlink에 게스트를 심고 되살리기 → 거절."""
    w = sws
    sp, p, c, u2, u4 = w["space"], w["P"], w["C"], w["u2"], w["u4"]
    await add_permissions(db, p, perm(u2, "editor"))
    await set_fields(db, "space", sp, disable_guests=True)
    await as_user(client, "kim@example.com")
    res = await apply(client, tx(op("block", c, [], "update", {
        "permissions": [perm(u2, "editor")], "permissions_unlinked": True,
        "permissions_pre_unlink": [perm(u4, "editor")]}, space_id=sp)))
    assert res.status_code == 200, res.text  # 전체 권한자라 심기 자체는 된다
    res = await call(client, "restoreInheritedAccess", {"pageId": c})
    assert res.status_code == 403, res.text
    assert await _role(db, c, u4) == "none"


async def test_blocked_guest_admin_rpcs(client, db, sws):
    """게스트 빼기·올리기: 관리자 아님 → 403, 멤버 빼기 → 400."""
    w = sws
    sp, u2, u4 = w["space"], w["u2"], w["u4"]
    await add_permissions(db, w["P"], perm(u4, "reader"))
    await as_user(client, "kim@example.com")
    assert (await call(client, "removeGuest", {"spaceId": sp, "userId": u4})).status_code == 403
    assert (await call(client, "upgradeGuests", {"spaceId": sp, "userIds": [u4]})).status_code == 403
    await as_user(client, "hong@example.com")
    assert (await call(client, "removeGuest", {"spaceId": sp, "userId": u2})).status_code == 400


# ---------------------------------------------------------------- 2차 검토(고친 코드)

async def test_archived_open_team_self_join(client, db, sws):
    """보관된 open 팀: 팀 밖 멤버 u3이 applyChanges로 membership에 자기를 넣어(self_join) 팀 페이지 editor를 얻지 못한다
    (requestJoinTeam의 team_join_mode none과 같게)."""
    w = sws
    sp, home, u1, u3 = w["space"], w["team_home"], w["u1"], w["u3"]
    team = await get_record(db, "team", w["team"])
    members = [m for m in team["membership"] if m.get("user_id") != u3]
    await set_fields(db, "team", w["team"], archived_by=u1, membership=members)
    assert await _role(db, home, u3) == "none"
    await as_user(client, "lee@example.com")
    res = await apply(client, tx(op("team", w["team"], [], "update",
                                    {"membership": [*members, {"user_id": u3, "role": "member"}]}, space_id=sp)))
    assert res.status_code == 403, res.text
    assert await _role(db, home, u3) == "none"


async def test_guest_then_move_into_guest_off_team_one_call(client, db, sws):
    """팀 disable_guests=True. 팀 멤버 u2가 개인 페이지 X에 게스트를 넣고 같은 호출에서 X를 팀 페이지 아래로 옮긴다 → 403
    (최종 자리의 팀으로 다시 본다). 여러 호출로 나누는 쪽은 보류 B2."""
    w = sws
    sp, home, u2, u4 = w["space"], w["team_home"], w["u2"], w["u4"]
    team = await get_record(db, "team", w["team"])
    await set_fields(db, "team", w["team"], settings={**(team.get("settings") or {}), "disable_guests": True})
    await as_user(client, "kim@example.com")
    m = await _own_private(client, sp, u2)
    x = await _new_page(client, sp, m)
    res = await apply(client, tx(
        op("block", x, ["permissions"], "set", [perm(u4, "reader")], space_id=sp),
        _move(sp, x, home),
    ))
    assert res.status_code == 403, res.text
    assert await _role(db, x, u4) == "none"


async def test_legit_move_to_private_with_permissions(client, db, sws):
    """정상 흐름(화면 dropIntoContainer 'moveToPrivate'): 팀 멤버(editor) u2가 팀 직속 페이지를 개인 페이지로 옮기며
    같은 호출에서 permissions를 [본인 editor]로 쓴다 → 200."""
    w = sws
    sp, team_id, u2 = w["space"], w["team"], w["u2"]
    x = await _new_page(client, sp, team_id, "team")
    await as_user(client, "kim@example.com")
    assert await _role(db, x, u2) == "editor"
    res = await apply(client, tx(
        op("team", team_id, ["team_pages"], "listRemove", {"id": x}, space_id=sp),
        op("block", x, [], "update", {"parent_id": sp, "parent_table": "space", "alive": True}, space_id=sp),
        op("block", x, [], "update", {"last_edited_time": 1, "last_edited_by_id": u2}, space_id=sp),
        op("block", x, [], "update", {"permissions": [perm(u2, "editor")]}, space_id=sp),
    ))
    assert res.status_code == 200, res.text


async def test_legit_reorder_by_read_and_write(client, db, sws):
    """정상 흐름(사이드바 dropPage inside): read_and_write인 u2가 P 안의 하위 페이지 C를 형제 페이지 Q 안으로 옮기고
    목록·last_edited를 같이 고친다 → 200."""
    w = sws
    sp, p, c, u2 = w["space"], w["P"], w["C"], w["u2"]
    q = await _new_page(client, sp, p)
    await add_permissions(db, p, perm(u2, "read_and_write"))
    await as_user(client, "kim@example.com")
    res = await apply(client, tx(
        op("block", p, ["content"], "listRemove", {"id": c}, space_id=sp),
        op("block", c, [], "update", {"parent_id": q, "parent_table": "block", "alive": True}, space_id=sp),
        op("block", q, ["content"], "listAfter", {"id": c}, space_id=sp),
        op("block", c, [], "update", {"last_edited_time": 1, "last_edited_by_id": u2}, space_id=sp),
        op("block", p, [], "update", {"last_edited_time": 1}, space_id=sp),
    ))
    assert res.status_code == 200, res.text
    assert (await get_record(db, "block", c))["parent_id"] == q
