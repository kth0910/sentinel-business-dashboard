"""계정 삭제 미리 보기와 계정 삭제(원본 account.ts getAccountDeletionPreview·deleteAccount)."""
import pytest
from sqlalchemy import func, select

from app.account import deletion
from app.auth.models import AuthSession, User
from app.config import get_settings
from app.notifications.notify import push_notification
from app.notifications.requests import access_requests, create_request
from app.records.serverwrite import ServerWrite
from app.records.store import get_record, records
from app.files.rules import path_of
from app.files.store import files
from tests.db_fixtures import add_permissions, set_fields
from tests.file_fixtures import PNG_1PX, upload, upload_dir  # noqa: F401  (upload_dir는 픽스처)
from tests.members_fixtures import PASSWORD, add_now, as_user, call, mws  # noqa: F401


@pytest.fixture(autouse=True)
def _deletion_enabled(monkeypatch):
    """삭제는 사용자 결정으로 막혀 있다(test_deletion_disabled). 여기서는 다시 열 때를 위해 삭제 경로 자체를 검사한다."""
    monkeypatch.setattr(deletion, "DELETION_ENABLED", True)
from tests.test_account_sessions import connect_sockets, disconnect_all
from tests.test_company_login import GOOD_PASSWORD, FakeCompany, make_provider

HONG = "hong@example.com"


async def _setup(client, db, mws):
    """u1(홍길동)의 워크스페이스 셋: X(유일 소유자, 김철수 멤버), Y(혼자), Z(김철수 소유, 홍길동도 소유자)."""
    x, u1, u2 = mws["space"], mws["u1"], mws["u2"]
    await add_now(db, x, u2, "editor")
    await db.commit()
    await as_user(client, HONG)
    y = (await call(client, "createWorkspace", {"name": "개인"})).json()["spaceId"]
    await as_user(client, "kim@example.com")
    z = (await call(client, "createWorkspace", {"name": "디자인팀"})).json()["spaceId"]
    await add_now(db, z, u1, "owner")
    await db.commit()
    await as_user(client, HONG)
    return x, y, z


async def test_deletion_preview(client, db, mws):
    x, y, z = await _setup(client, db, mws)
    # 같은 사람의 소유자 줄이 두 번 있어도 유일한 소유자다
    xs = await get_record(db, "space", x)
    await set_fields(db, "space", x, permissions=[
        *xs["permissions"], {"type": "user_permission", "user_id": mws["u1"], "role": "owner"},
    ])
    res = await call(client, "getAccountDeletionPreview")
    assert res.status_code == 200, res.text
    p = res.json()
    assert sorted(p["toDelete"], key=lambda s: s["name"]) == sorted([
        {"id": x, "name": "영업팀", "icon": "", "otherMembers": 1},
        {"id": y, "name": "개인", "icon": "", "otherMembers": 0},
    ], key=lambda s: s["name"])
    assert p["toLeave"] == [{"id": z, "name": "디자인팀", "icon": ""}]
    assert p["affectedMembers"] == 1
    assert p["mfa"] is False and p["factors"] == [] and p["hasPassword"] is True
    client.cookies.clear()
    assert (await call(client, "getAccountDeletionPreview")).status_code == 401


async def test_delete_account_checks(client, db, mws, monkeypatch):
    x, y, z = await _setup(client, db, mws)
    for email in ("kim@example.com", "", None):
        res = await call(client, "deleteAccount", {"email": email, "confirmWorkspaceIds": [x]})
        assert res.status_code == 400
        assert res.json()["message"] == "확인하려면 이메일 주소를 입력하세요."
    # 다른 멤버가 있는 X를 확인하지 않으면 409(혼자인 Y는 확인하지 않아도 된다)
    for confirm in (None, [], [y], [z]):
        res = await call(client, "deleteAccount", {"email": HONG, "confirmWorkspaceIds": confirm})
        assert res.status_code == 409
        assert res.json()["message"] == "계정과 함께 삭제되는 워크스페이스를 확인하세요: “영업팀”"
    monkeypatch.setattr(get_settings(), "default_space_id", x)
    res = await call(client, "deleteAccount", {"email": HONG, "confirmWorkspaceIds": [x]})
    assert res.status_code == 400
    assert "기본 워크스페이스 “영업팀”" in res.json()["message"]
    # 아무것도 지워지지 않았다
    assert await db.get(User, mws["u1"]) is not None
    assert await get_record(db, "space", x) is not None
    client.cookies.clear()
    assert (await call(client, "deleteAccount", {"email": HONG})).status_code == 401


async def _own_records(db, user_id):
    return (await db.execute(
        select(func.count()).select_from(records)
        .where(records.c.tbl.in_(("notification", "page_visit", "follow")), records.c.data["user_id"].astext == user_id)
    )).scalar_one()


async def test_delete_account(client, db, mws, upload_dir):
    x, y, z = await _setup(client, db, mws)
    u1, u2 = mws["u1"], mws["u2"]
    z_home = (await get_record(db, "team", (await get_record(db, "space", z))["default_team_ids"][0]))["team_pages"][0]
    # 프로필 사진(Z에 올림): 로그인한 사람은 누구나 프로필을 읽으니 사진도 받을 수 있다
    photo = await upload(client, PNG_1PX, space_id=z)
    assert photo.status_code == 200, photo.text
    photo_id, photo_url = photo.json()["id"], photo.json()["url"]
    await set_fields(db, "lit_user", u1, profile_photo=photo_url)
    await as_user(client, "kim@example.com")
    assert (await client.get(photo_url)).status_code == 200
    # 다른 기기 세션(로그아웃하지 않고 쿠키만 바꿈), 본인 기록(방문·팔로우·알림), 처리 전 접근 요청
    await as_user(client, HONG)
    other_device = client.cookies.get("lit_session")
    client.cookies.clear()
    assert (await call(client, "signInWithEmail", {"email": HONG, "password": PASSWORD})).status_code == 200
    assert len((await call(client, "getMySessions")).json()["sessions"]) == 2
    conns = await connect_sockets([(u1, other_device), (u1, client.cookies.get("lit_session"))])
    try:
        await _delete_and_check(client, db, mws, x, y, z, z_home, other_device, photo_id, photo_url, upload_dir)
        # 지운 계정의 실시간 연결은 모두 닫힌다
        assert [cl.open for cl in conns] == [False, False]
    finally:
        await disconnect_all(conns)


async def _delete_and_check(client, db, mws, x, y, z, z_home, other_device, photo_id, photo_url, upload_dir):
    u1, u2 = mws["u1"], mws["u2"]
    assert (await call(client, "markPageVisited", {"block": {"id": z_home}})).status_code == 200
    assert (await call(client, "setPageNotifySettings", {"pageId": z_home, "level": "all_comments"})).status_code == 200
    async with ServerWrite(db) as w:
        await push_notification(w, user_id=u1, space_id=z, type="comment", navigable_block_id=z_home)
        await push_notification(w, user_id=u2, space_id=z, type="comment", navigable_block_id=z_home)
        await create_request(w.db, kind="page_access", target_id=z_home, space_id=z, requester_id=u1, message=None, role="reader")
    assert await _own_records(db, u1) == 3
    assert await _own_records(db, u2) == 1

    res = await call(client, "deleteAccount", {"email": " Hong@Example.com ", "confirmWorkspaceIds": [x]})
    assert res.status_code == 200, res.text
    assert res.json() == {"deletedWorkspaces": 2}
    assert "lit_session=;" in res.headers["set-cookie"] and "Max-Age=0" in res.headers["set-cookie"]

    # 혼자이거나 유일 소유자인 X·Y는 지워지고, Z에서는 빠진다
    assert await get_record(db, "space", x) is None and await get_record(db, "space", y) is None
    zs = await get_record(db, "space", z)
    assert [p["user_id"] for p in zs["permissions"] if p.get("type") == "user_permission"] == [u2]
    # 계정 줄·세션이 없고, 프로필은 익명화되어 남는다
    db.expire_all()
    assert await db.get(User, u1) is None
    assert (await db.execute(select(func.count()).select_from(AuthSession).where(AuthSession.user_id == u1))).scalar_one() == 0
    profile = await get_record(db, "lit_user", u1)
    assert profile["name"] == "삭제된 사용자" and profile["email"] == "" and profile.get("deleted_time")
    assert "profile_photo" not in profile
    # 프로필 사진은 참조가 남지 않아 줄과 디스크 파일이 지워진다
    assert await db.scalar(select(func.count()).select_from(files).where(files.c.id == photo_id)) == 0
    assert not path_of(upload_dir, photo_id).exists()
    await as_user(client, "kim@example.com")
    assert (await client.get(photo_url)).status_code == 404
    # 본인 기록과 처리 전 요청은 지우고, 다른 사람 것은 남는다
    assert await _own_records(db, u1) == 0
    assert await _own_records(db, u2) == 1
    assert await get_record(db, "user_root", u1) is None
    assert (await db.execute(select(func.count()).select_from(access_requests)
                             .where(access_requests.c.requester_id == u1))).scalar_one() == 0
    # 남은 쿠키로는 아무것도 못 한다
    for token in (other_device, None):
        client.cookies.clear()
        if token:
            client.cookies.set("lit_session", token)
        assert (await call(client, "loadAccountData")).status_code == 401
    assert (await call(client, "signInWithEmail", {"email": HONG, "password": PASSWORD})).status_code == 401


async def test_relogin_gets_new_account(client, db, mws, use_auth_provider):
    """같은 사내 아이디로 다시 로그인하면 새 계정 ID다: 옛 ID에 준 페이지 권한이 되살아나지 않는다."""
    use_auth_provider(make_provider(FakeCompany({"park2": GOOD_PASSWORD})))
    client.cookies.clear()
    first = await call(client, "signInWithEmail", {"email": "park2", "password": GOOD_PASSWORD})
    assert first.status_code == 200 and first.json()["isNewUser"] is True
    old_id = first.json()["userId"]
    await add_permissions(db, mws["team_home"], {"type": "user_permission", "user_id": old_id, "role": "reader"})
    rm = (await call(client, "loadPage", {"pageId": mws["team_home"]})).json()["recordMap"]
    assert mws["team_home"] in (rm.get("block") or {})

    email = (await db.get(User, old_id)).email
    res = await call(client, "deleteAccount", {"email": email})
    assert res.status_code == 200, res.text
    assert res.json() == {"deletedWorkspaces": 0}

    client.cookies.clear()
    again = await call(client, "signInWithEmail", {"email": "park2", "password": GOOD_PASSWORD})
    assert again.status_code == 200 and again.json()["isNewUser"] is True
    assert again.json()["userId"] != old_id
    rm = (await call(client, "loadPage", {"pageId": mws["team_home"]})).json()["recordMap"]
    assert mws["team_home"] not in (rm.get("block") or {})
