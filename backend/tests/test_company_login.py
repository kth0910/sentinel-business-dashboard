"""사내 업무관리시스템 로그인(company 공급자). 사내 서버에는 요청하지 않고 httpx.MockTransport로 응답을 흉내 낸다."""

import logging
from urllib.parse import parse_qs

import httpx
import pytest
from sqlalchemy import select

from app.auth.company import UNREACHABLE_MESSAGE, CompanyLoginProvider, login_succeeded
from app.auth.models import User
from app.auth.providers import get_auth_provider
from app.auth.users import create_user, find_user_by_email
from app.config import Settings

LOGIN_URL = "https://company.invalid/sentimgr/login"
DOMAIN = "corp.test"
GOOD_PASSWORD = "fake-company-pw"
LOCAL_PASSWORD = "local-test-pw"
SIGN_IN_FAILED = "아이디 또는 비밀번호가 올바르지 않습니다."

# 2026-12-01 가짜 아이디로 확인한 실제 실패 응답 모양
FAILURE = (302, "/sentimgr/login.do?error=44&loginRedirect=/sentimgr/login")
# 가정한 성공 응답 모양(로그인 화면이 아닌 곳으로 보냄)
SUCCESS = (302, "/sentimgr/main.do")


class FakeCompany:
    """사내 로그인 서버 흉내. 받은 폼을 기록하고, 정해 둔 아이디·비밀번호면 성공 모양으로 답한다."""

    def __init__(self, accounts: dict[str, str] | None = None, error: Exception | None = None):
        self.accounts = accounts or {}
        self.error = error
        self.forms: list[dict[str, list[str]]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if self.error is not None:
            raise self.error
        assert request.method == "POST" and str(request.url) == LOGIN_URL
        assert request.headers["content-type"] == "application/x-www-form-urlencoded"
        form = parse_qs(request.content.decode(), keep_blank_values=True)
        self.forms.append(form)
        ok = self.accounts.get(form["id"][0]) == form["password"][0]
        status, location = SUCCESS if ok else FAILURE
        return httpx.Response(status, headers={"location": location})

    @property
    def ids(self) -> list[str]:
        return [f["id"][0] for f in self.forms]


def make_provider(fake: FakeCompany) -> CompanyLoginProvider:
    return CompanyLoginProvider(
        login_url=LOGIN_URL,
        email_domain=DOMAIN,
        local_login_emails=frozenset({"admin@example.com", "hong@example.com"}),
        timeout=1.0,
        transport=httpx.MockTransport(fake),
    )


async def call(client, name, body=None):
    return await client.post(f"/api/rpc/{name}", json=body or {})


async def sign_in(client, login, password):
    return await call(client, "signInWithEmail", {"email": login, "password": password})


def assert_refused(res):
    assert res.status_code == 401
    assert res.json()["message"] == SIGN_IN_FAILED
    assert "set-cookie" not in res.headers


# ── 성공 판단 규칙 ──────────────────────────────────────────────


def test_login_succeeded_rules():
    def resp(status, location=None):
        return httpx.Response(status, headers={"location": location} if location else {})

    assert login_succeeded(resp(*FAILURE)) is False
    assert login_succeeded(resp(302, "https://work.example/sentimgr/login.do")) is False
    assert login_succeeded(resp(302, "/sentimgr/login")) is False
    assert login_succeeded(resp(302, "/sentimgr/login.do;jsessionid=ABC")) is False
    assert login_succeeded(resp(302, "/sentimgr/main.do?error=1")) is False
    assert login_succeeded(resp(200)) is False
    assert login_succeeded(resp(*SUCCESS)) is True
    assert login_succeeded(resp(302, "https://work.example/sentimgr/")) is True


def test_company_id_accepts_id_or_company_email():
    p = make_provider(FakeCompany())
    assert p.company_id(" name ") == "name"
    assert p.company_id("name@corp.test") == "name"
    assert p.company_id("Name@CORP.test") == "Name"
    assert p.company_id("name@other.test") is None
    assert p.company_id("na me") is None
    assert p.company_id("") is None


def test_get_auth_provider_company_needs_domain():
    base = {"database_url": "x", "test_database_url": "x", "auth_provider": "company"}
    with pytest.raises(ValueError):
        get_auth_provider(Settings(**base, company_email_domain=None))
    with pytest.raises(ValueError):
        get_auth_provider(Settings(**base, company_email_domain=""))
    p = get_auth_provider(Settings(**base, company_email_domain="@Corp.Test", local_login_emails=" A@x.com , b@y.com "))
    assert isinstance(p, CompanyLoginProvider)
    assert p.email_domain == "corp.test"
    assert p.local_login_emails == frozenset({"a@x.com", "b@y.com"})
    assert p.login_url == Settings.model_fields["company_login_url"].default


# ── 로그인 흐름 ─────────────────────────────────────────────────


async def test_success_signs_into_existing_account(client, db, use_auth_provider):
    # 관리자가 미리 발급한 로컬 출처 계정: 새 계정을 만들지 않고 같은 계정 ID로 들어간다(설계 0.2).
    existing = await create_user(db, "lee@corp.test", "이순신", LOCAL_PASSWORD)
    fake = FakeCompany({"lee": GOOD_PASSWORD})
    use_auth_provider(make_provider(fake))
    res = await sign_in(client, "lee", GOOD_PASSWORD)
    assert res.status_code == 200 and res.json() == {"userId": existing.id, "isNewUser": False}
    assert "lit_session=" in res.headers["set-cookie"]
    assert fake.forms == [{"loginRedirect": [""], "id": ["lee"], "password": [GOOD_PASSWORD]}]
    await db.refresh(existing)
    assert existing.auth_source == "local" and existing.name == "이순신"
    assert (await db.scalar(select(User).where(User.email == "lee@corp.test"))).id == existing.id
    data = (await call(client, "loadAccountData")).json()
    assert data["recordMap"]["lit_user"][existing.id]["value"]["value"]["email"] == "lee@corp.test"


async def test_success_creates_account_once(client, db, use_auth_provider):
    fake = FakeCompany({"Park": GOOD_PASSWORD})
    use_auth_provider(make_provider(fake))
    first = await sign_in(client, "Park", GOOD_PASSWORD)
    assert first.status_code == 200 and first.json()["isNewUser"] is True
    assert fake.ids == ["Park"]  # 사내 아이디는 입력한 대소문자 그대로 보낸다
    user = await find_user_by_email(db, "park@corp.test")
    assert user.id == first.json()["userId"]
    assert user.name == "Park" and user.auth_source == "company" and user.external_id == "park"
    assert user.password_hash is None and user.is_admin is False
    data = (await call(client, "loadAccountData")).json()
    assert data["recordMap"]["user_root"][user.id]["value"]["value"]["space_views"] == []  # 워크스페이스에 넣지 않음

    await call(client, "signOut")
    again = await sign_in(client, "Park@corp.test", GOOD_PASSWORD)
    assert again.json() == {"userId": user.id, "isNewUser": False}
    assert len((await db.scalars(select(User))).all()) == 1


async def test_company_email_input_is_stripped_to_id(client, use_auth_provider):
    fake = FakeCompany({"choi": GOOD_PASSWORD})
    use_auth_provider(make_provider(fake))
    res = await sign_in(client, "  choi@Corp.Test ", GOOD_PASSWORD)
    assert res.status_code == 200
    assert fake.ids == ["choi"]


async def test_company_failure_is_refused(client, db, use_auth_provider, caplog):
    await create_user(db, "lee@corp.test", "이순신", LOCAL_PASSWORD)
    fake = FakeCompany({"lee": GOOD_PASSWORD})
    use_auth_provider(make_provider(fake))
    with caplog.at_level(logging.DEBUG):
        assert_refused(await sign_in(client, "lee", "wrong-pw"))
        assert_refused(await sign_in(client, "ghost", "wrong-pw"))
    assert fake.ids == ["lee", "ghost"]
    assert "wrong-pw" not in caplog.text
    assert await find_user_by_email(db, "ghost@corp.test") is None


async def test_other_domain_and_bad_ids_never_reach_company(client, db, use_auth_provider):
    fake = FakeCompany()
    use_auth_provider(make_provider(fake))
    for login in ("name@other.test", "na me", "a" * 65):
        assert_refused(await sign_in(client, login, GOOD_PASSWORD))
    assert fake.forms == []


async def test_allowlisted_local_accounts_use_local_password(client, db, use_auth_provider):
    hong = await create_user(db, "hong@example.com", "홍길동", LOCAL_PASSWORD)
    admin = await create_user(db, "admin@example.com", "관리자", LOCAL_PASSWORD, is_admin=True)
    fake = FakeCompany()
    use_auth_provider(make_provider(fake))
    res = await sign_in(client, "HONG@example.com", LOCAL_PASSWORD)
    assert res.status_code == 200 and res.json() == {"userId": hong.id, "isNewUser": False}
    assert (await sign_in(client, "admin@example.com", LOCAL_PASSWORD)).json()["userId"] == admin.id
    assert_refused(await sign_in(client, "hong@example.com", "wrong-pw"))
    assert_refused(await sign_in(client, "admin@example.com", "wrong-pw"))
    assert fake.forms == []  # 허용된 테스트 계정은 사내 서버로 보내지 않는다


async def test_non_allowlisted_local_accounts_cannot_use_local_password(client, db, use_auth_provider):
    await create_user(db, "kim@example.com", "김철수", LOCAL_PASSWORD)
    await create_user(db, "lee@corp.test", "이순신", LOCAL_PASSWORD)
    fake = FakeCompany()
    use_auth_provider(make_provider(fake))
    assert_refused(await sign_in(client, "kim@example.com", LOCAL_PASSWORD))
    # 회사 도메인 계정은 로컬 비밀번호가 있어도 사내 서버로만 확인한다.
    assert_refused(await sign_in(client, "lee", LOCAL_PASSWORD))
    assert_refused(await sign_in(client, "lee@corp.test", LOCAL_PASSWORD))
    assert fake.ids == ["lee", "lee"]


@pytest.mark.parametrize(
    "error",
    [httpx.ConnectTimeout("timed out"), httpx.ReadTimeout("timed out"), httpx.ConnectError("refused")],
)
async def test_unreachable_company_server(client, db, use_auth_provider, caplog, error):
    await create_user(db, "lee@corp.test", "이순신", LOCAL_PASSWORD)
    use_auth_provider(make_provider(FakeCompany(error=error)))
    with caplog.at_level(logging.DEBUG):
        res = await sign_in(client, "lee", LOCAL_PASSWORD)
    assert res.status_code == 503
    assert res.json()["message"] == UNREACHABLE_MESSAGE
    assert "set-cookie" not in res.headers
    assert LOCAL_PASSWORD not in caplog.text  # 로컬 비밀번호로 대신 들여보내지도, 기록하지도 않는다


async def test_company_server_error_is_unreachable(client, use_auth_provider):
    def boom(request: httpx.Request) -> httpx.Response:
        return httpx.Response(502)

    p = make_provider(FakeCompany())
    p._transport = httpx.MockTransport(boom)
    use_auth_provider(p)
    res = await sign_in(client, "lee", GOOD_PASSWORD)
    assert res.status_code == 503 and res.json()["message"] == UNREACHABLE_MESSAGE


async def test_check_sign_in_methods_with_company_provider(client, use_auth_provider):
    use_auth_provider(make_provider(FakeCompany()))
    r = await call(client, "checkSignInMethods", {"email": "anyone"})
    assert r.json() == {"hasAccount": True, "passwordSignIn": True, "mustReverify": False}
