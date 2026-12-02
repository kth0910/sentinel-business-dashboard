"""비밀번호 바꾸기(원본 handlers.ts changePassword)와 계정 보안 정보: 로컬 비밀번호로 로그인하는 계정만 바꿀 수 있다."""
import httpx
import pytest

from app.account import password as password_module
from app.auth.company import CompanyLoginProvider
from app.auth.users import COMPANY_SOURCE, create_user
from tests.members_fixtures import PASSWORD, call
from tests.test_account_sessions import connect_sockets, disconnect_all

NEW_PASSWORD = "새비밀번호-2026-abc"
LOGIN_URL = "https://company.invalid/sentimgr/login"


@pytest.fixture(autouse=True)
def _reset_limit():
    password_module.PASSWORD_CHECKS.reset()
    yield
    password_module.PASSWORD_CHECKS.reset()


async def _login(client, email, password=PASSWORD):
    client.cookies.clear()
    return await call(client, "signInWithEmail", {"email": email, "password": password})


def _company_provider(local=frozenset({"hong@example.com"})):
    def refuse(request: httpx.Request) -> httpx.Response:  # 사내 서버: 모두 실패
        return httpx.Response(302, headers={"location": "/sentimgr/login.do?error=44"})

    return CompanyLoginProvider(login_url=LOGIN_URL, local_login_emails=local, timeout=1.0, transport=httpx.MockTransport(refuse))


async def test_change_password_local_account(client, db):
    hong = await create_user(db, "hong@example.com", "홍길동", PASSWORD)
    other_device = (await _login(client, "hong@example.com")).status_code
    assert other_device == 200
    other_token = client.cookies.get("lit_session")
    assert (await _login(client, "hong@example.com")).status_code == 200
    sec = (await call(client, "getAccountSecurity")).json()
    assert sec["hasPassword"] is True
    conns = await connect_sockets([(hong.id, other_token), (hong.id, client.cookies.get("lit_session"))])
    try:
        res = await call(client, "changePassword", {"password": NEW_PASSWORD, "currentPassword": PASSWORD})
        assert res.status_code == 200, res.text
        assert res.json() == {}
        # 다른 기기의 실시간 연결도 닫힌다
        assert [cl.open for cl in conns] == [False, True]
    finally:
        await disconnect_all(conns)
    # 지금 세션은 그대로, 다른 기기 세션은 끝난다
    assert (await call(client, "loadAccountData")).status_code == 200
    me = client.cookies.get("lit_session")
    client.cookies.clear()
    client.cookies.set("lit_session", other_token)
    assert (await call(client, "loadAccountData")).status_code == 401
    client.cookies.set("lit_session", me)
    # 새 비밀번호로만 로그인한다
    assert (await _login(client, "hong@example.com", PASSWORD)).status_code == 401
    assert (await _login(client, "hong@example.com", NEW_PASSWORD)).status_code == 200


async def test_wrong_current_password(client, db):
    await create_user(db, "hong@example.com", "홍길동", PASSWORD)
    await _login(client, "hong@example.com")
    for current in ("틀린-비밀번호-1", None, ""):
        res = await call(client, "changePassword", {"password": NEW_PASSWORD, "currentPassword": current})
        assert res.status_code == 401
        assert res.json()["message"] == "현재 비밀번호가 올바르지 않습니다."
    assert (await _login(client, "hong@example.com", PASSWORD)).status_code == 200


@pytest.mark.parametrize("bad,message", [
    ("short1a", "비밀번호를 더 길게 정하세요."),
    ("a1" * 129, "비밀번호가 너무 깁니다."),
    ("aaaa1111", "서로 다른 글자를 4개 이상 쓰세요."),
    ("abcdefghij", "15자보다 짧은 비밀번호에는 글자와 숫자를 모두 넣으세요."),
    ("12345678901", "15자보다 짧은 비밀번호에는 글자와 숫자를 모두 넣으세요."),
    (None, "비밀번호를 더 길게 정하세요."),
])
async def test_password_rules(client, db, bad, message):
    await create_user(db, "hong@example.com", "홍길동", PASSWORD)
    await _login(client, "hong@example.com")
    res = await call(client, "changePassword", {"password": bad, "currentPassword": PASSWORD})
    assert res.status_code == 400
    assert res.json()["message"] == message


async def test_long_password_without_digits_ok(client, db):
    await create_user(db, "hong@example.com", "홍길동", PASSWORD)
    await _login(client, "hong@example.com")
    res = await call(client, "changePassword", {"password": "아주 긴 한국어 문장 비밀번호", "currentPassword": PASSWORD})
    assert res.status_code == 200


async def test_company_account_cannot_set_password(client, db, use_auth_provider):
    # 로컬 테스트 계정(LOCAL_LOGIN_EMAILS 안), 그 밖의 로컬 계정, 사내 계정
    await create_user(db, "hong@example.com", "홍길동", PASSWORD)
    await create_user(db, "kim@example.com", "김철수", PASSWORD)
    park = await create_user(db, "park@coolcheck.co.kr", "park", None, auth_source=COMPANY_SOURCE, external_id="park")
    use_auth_provider(_company_provider())
    assert (await _login(client, "hong@example.com")).status_code == 200
    assert (await call(client, "getAccountSecurity")).json()["hasPassword"] is True
    res = await call(client, "changePassword", {"password": NEW_PASSWORD, "currentPassword": PASSWORD})
    assert res.status_code == 200

    # LOCAL_LOGIN_EMAILS 밖 로컬 계정과 사내 계정: 세션을 직접 만들어 확인한다(사내 공급자로는 로그인할 수 없다)
    from app.auth.sessions import create_session

    for user_id in ((await _user_id(db, "kim@example.com")), park.id):
        token = await create_session(db, user_id)
        client.cookies.clear()
        client.cookies.set("lit_session", token)
        assert (await call(client, "getAccountSecurity")).json()["hasPassword"] is False
        for body in ({"password": NEW_PASSWORD, "currentPassword": PASSWORD}, {"password": NEW_PASSWORD}):
            res = await call(client, "changePassword", body)
            assert res.status_code == 400
            assert res.json()["message"] == "사내 계정의 비밀번호는 사내 시스템에서 바꿉니다."
    await db.refresh(park)
    assert park.password_hash is None


async def _user_id(db, email):
    from app.auth.users import find_user_by_email

    return (await find_user_by_email(db, email)).id


async def test_password_check_limit(client, db):
    await create_user(db, "hong@example.com", "홍길동", PASSWORD)
    await _login(client, "hong@example.com")
    for _ in range(10):
        res = await call(client, "changePassword", {"password": NEW_PASSWORD, "currentPassword": "틀린-비밀번호-1"})
        assert res.status_code == 401
    res = await call(client, "changePassword", {"password": NEW_PASSWORD, "currentPassword": PASSWORD})
    assert res.status_code == 429


async def test_password_needs_login(client, db):
    assert (await call(client, "changePassword", {"password": NEW_PASSWORD})).status_code == 401
    assert (await call(client, "getAccountSecurity")).status_code == 401
