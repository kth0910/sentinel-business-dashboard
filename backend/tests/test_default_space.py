"""새 계정을 기본 워크스페이스(DEFAULT_SPACE_ID)에 자동으로 넣기. 사내 서버는 test_company_login의 흉내를 쓴다."""
import logging

import pytest

from app.auth.models import User
from app.auth.users import create_user
from app.config import get_settings
from app.members import workspace as workspace_module
from app.records.store import get_record
from tests.members_fixtures import call, mws  # noqa: F401
from tests.test_company_login import GOOD_PASSWORD, LOCAL_PASSWORD, FakeCompany, make_provider, sign_in


@pytest.fixture
def default_space(monkeypatch):
    def set_space(space_id):
        monkeypatch.setattr(get_settings(), "default_space_id", space_id)

    return set_space


def perms_of(space, uid):
    return [p for p in space.get("permissions") or [] if p.get("user_id") == uid]


async def space_views_of(db, uid):
    root = await get_record(db, "user_root", uid)
    views = [await get_record(db, "space_view", sv) for sv in (root or {}).get("space_views") or []]
    return [v["space_id"] for v in views if v and v.get("alive")]


async def test_new_account_joins_default_space_as_editor(client, db, mws, use_auth_provider, default_space):
    default_space(mws["space"])
    use_auth_provider(make_provider(FakeCompany({"choi": GOOD_PASSWORD})))
    res = await sign_in(client, "choi", GOOD_PASSWORD)
    assert res.status_code == 200 and res.json()["isNewUser"] is True
    uid = res.json()["userId"]
    space = await get_record(db, "space", mws["space"])
    assert [p["role"] for p in perms_of(space, uid)] == ["editor"]  # 초대와 같은 기본 역할
    assert await space_views_of(db, uid) == [mws["space"]]
    team = await get_record(db, "team", mws["team"])
    assert any(m["user_id"] == uid for m in team["membership"])  # 기본 팀에도 들어간다

    # 다시 로그인해도 두 번 넣지 않는다
    await call(client, "signOut")
    again = await sign_in(client, "choi", GOOD_PASSWORD)
    assert again.json() == {"userId": uid, "isNewUser": False}
    assert len(perms_of(await get_record(db, "space", mws["space"]), uid)) == 1
    assert await space_views_of(db, uid) == [mws["space"]]


async def test_helper_skips_existing_member(db, mws, default_space):
    default_space(mws["space"])
    user = await create_user(db, "lee@coolcheck.co.kr", "이순신", None)
    await workspace_module.join_default_space(db, user)
    await workspace_module.join_default_space(db, user)
    assert len(perms_of(await get_record(db, "space", mws["space"]), user.id)) == 1
    assert await space_views_of(db, user.id) == [mws["space"]]
    # 이미 다른 역할인 멤버(소유자 홍길동)는 역할을 바꾸지 않는다
    await workspace_module.join_default_space(db, await db.get(User, mws["u1"]))
    assert [p["role"] for p in perms_of(await get_record(db, "space", mws["space"]), mws["u1"])] == ["owner"]


async def test_existing_account_is_not_added(client, db, mws, use_auth_provider, default_space):
    default_space(mws["space"])
    existing = (await create_user(db, "kim@coolcheck.co.kr", "김철수", LOCAL_PASSWORD)).id
    use_auth_provider(make_provider(FakeCompany({"kim": GOOD_PASSWORD})))
    res = await sign_in(client, "kim", GOOD_PASSWORD)
    assert res.json() == {"userId": existing, "isNewUser": False}
    assert perms_of(await get_record(db, "space", mws["space"]), existing) == []


async def test_empty_setting_does_nothing(client, db, mws, use_auth_provider, default_space):
    for value in (None, ""):
        default_space(value)
        login = "noset" if value is None else "emptyset"
        use_auth_provider(make_provider(FakeCompany({login: GOOD_PASSWORD})))
        res = await sign_in(client, login, GOOD_PASSWORD)
        assert res.status_code == 200 and res.json()["isNewUser"] is True
        uid = res.json()["userId"]
        assert perms_of(await get_record(db, "space", mws["space"]), uid) == []
        assert await space_views_of(db, uid) == []


async def test_missing_space_does_not_break_login(client, db, use_auth_provider, default_space):
    default_space("no-such-space")
    use_auth_provider(make_provider(FakeCompany({"jung": GOOD_PASSWORD})))
    res = await sign_in(client, "jung", GOOD_PASSWORD)
    assert res.status_code == 200 and res.json()["isNewUser"] is True
    assert "lit_session=" in res.headers["set-cookie"]
    assert await space_views_of(db, res.json()["userId"]) == []


async def test_join_failure_is_logged_and_login_succeeds(
    client, db, mws, use_auth_provider, default_space, monkeypatch, caplog
):
    default_space(mws["space"])

    async def broken(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(workspace_module, "add_member", broken)
    use_auth_provider(make_provider(FakeCompany({"yoon": GOOD_PASSWORD})))
    with caplog.at_level(logging.ERROR):
        res = await sign_in(client, "yoon", GOOD_PASSWORD)
    assert res.status_code == 200 and res.json()["isNewUser"] is True
    uid = res.json()["userId"]
    assert perms_of(await get_record(db, "space", mws["space"]), uid) == []
    assert "기본 워크스페이스" in caplog.text
    assert (await call(client, "loadAccountData")).status_code == 200  # 세션은 살아 있다


async def _private_pages(db, uid, space_id):
    root = await get_record(db, "user_root", uid)
    for sv_id in (root or {}).get("space_views") or []:
        sv = await get_record(db, "space_view", sv_id)
        if sv and sv.get("space_id") == space_id:
            return sv.get("private_pages") or []
    return []


async def test_new_account_gets_daily_report_private_page(client, db, mws, use_auth_provider, default_space):
    default_space(mws["space"])
    use_auth_provider(make_provider(FakeCompany({"park": GOOD_PASSWORD})))
    uid = (await sign_in(client, "park", GOOD_PASSWORD)).json()["userId"]
    [pid] = await _private_pages(db, uid, mws["space"])
    page = await get_record(db, "block", pid)
    # 비공개: 부모는 워크스페이스, 권한은 본인뿐
    assert page["properties"]["title"] == [["일일업무보고 메일 양식"]] and page["format"]["page_icon"] == "📨"
    assert page["parent_table"] == "space" and page["permissions"] == [{"type": "user_permission", "role": "editor", "user_id": uid}]
    assert pid != "e8bb3832-e081-4909-b2ed-1cca2ee00f05"  # 블록 ID는 새로
    # 자식 블록 트리(표·행·메일 버튼)가 새 ID로 이어진다
    seen, stack, legends = [], list(page["content"]), []
    while stack:
        b = await get_record(db, "block", stack.pop())
        assert b and b["space_id"] == mws["space"] and b["created_by_id"] == uid
        seen.append(b["type"])
        stack.extend(b.get("content") or [])
        title = (b.get("properties") or {}).get("title") or []
        if b["type"] == "text" and title and title[0][0] == "■":
            legends.append((b.get("format") or {}).get("block_text_align"))
    assert seen.count("table") == 5 and seen.count("table_row") == 16 and seen.count("button") == 1
    # 색 범례(■ : 신규 …)는 표 위 오른쪽에 붙는다
    assert legends == ["right"] * 3
    # 다시 로그인해도 또 만들지 않는다
    await call(client, "signOut")
    await sign_in(client, "park", GOOD_PASSWORD)
    assert await _private_pages(db, uid, mws["space"]) == [pid]


async def test_page_failure_keeps_membership(client, db, mws, use_auth_provider, default_space, monkeypatch, caplog):
    default_space(mws["space"])

    async def broken(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(workspace_module, "add_default_private_page", broken)
    use_auth_provider(make_provider(FakeCompany({"han": GOOD_PASSWORD})))
    with caplog.at_level(logging.ERROR):
        uid = (await sign_in(client, "han", GOOD_PASSWORD)).json()["userId"]
    assert [p["role"] for p in perms_of(await get_record(db, "space", mws["space"]), uid)] == ["editor"]
    assert "기본 비공개 페이지" in caplog.text
