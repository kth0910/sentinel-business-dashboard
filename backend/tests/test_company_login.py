"""사내 업무관리시스템 로그인(company 공급자). 사내 서버에는 요청하지 않고 httpx.MockTransport로 응답을 흉내 낸다."""

import asyncio
import logging
from urllib.parse import parse_qs

import httpx
import pytest
from sqlalchemy import select

from app.auth.company import (
    UNREACHABLE_MESSAGE, CompanyLoginProvider, login_rejected, login_succeeded, page_job, page_name,
)
from app.auth.models import User
from app.auth.providers import get_auth_provider
from app.auth.throttle import RATE_LIMITED_MESSAGE, LoginThrottle
from app.auth.users import create_user, find_company_user
from app.config import Settings
from app.rpc.errors import RateLimitedError, ServiceUnavailableError

LOGIN_URL = "https://company.invalid/sentimgr/login"
GOOD_PASSWORD = "fake-company-pw"
LOCAL_PASSWORD = "local-test-pw"
SIGN_IN_FAILED = "아이디 또는 비밀번호가 올바르지 않습니다."

# 2026-12-01 가짜 아이디로 확인한 실제 실패 응답 모양
FAILURE = (302, "/sentimgr/login.do?error=44&loginRedirect=/sentimgr/login")
# 가정한 성공 응답 모양(로그인 화면이 아닌 같은 출처로 보내며 세션 쿠키를 줌)
SUCCESS = (302, "/sentimgr/main.do")
SESSION_COOKIE = "JSESSIONID=FAKE123; Path=/sentimgr; Secure; HttpOnly"


class FakeCompany:
    """사내 로그인 서버 흉내. 받은 폼을 기록하고, 정해 둔 아이디·비밀번호면 성공 모양으로 답한다."""

    def __init__(self, accounts: dict[str, str] | None = None, error: Exception | None = None, on_call=None,
                 names: dict[str, str] | None = None, titles: dict[str, tuple[str, str]] | None = None):
        self.accounts = accounts or {}
        self.error = error
        self.on_call = on_call
        self.names = names or {}  # 로그인 뒤 화면 머리글에 보여 줄 이름(아이디 → 이름)
        self.titles = titles or {}  # 첫 화면 주석의 로그인 정보(아이디 → (part, emp_position))
        self.forms: list[dict[str, list[str]]] = []
        self.pages: list[str] = []
        self.last_ok: str | None = None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.method == "GET":  # 로그인 성공 뒤 첫 화면
            self.pages.append(str(request.url))
            assert "JSESSIONID=FAKE123" in request.headers.get("cookie", "")
            name = self.names.get(self.last_ok or "")
            body = (f'<div class="profileBox"><span onclick="MyPage_exec();" class="name  st-pointer st-color-link">'
                    f'<i class="fas fa-user-circle fa-lg"></i> {name}</span></div>') if name else "<html></html>"
            if (title := self.titles.get(self.last_ok or "")) is not None:
                body += (f"<!-- Login [seq=7, name={name}, id={self.last_ok}, pwd=SECRETHASH, part={title[0]}, lv=5, "
                         f"display=Y, emp_position={title[1]}] -->")
            return httpx.Response(200, text=body)
        if self.on_call is not None:
            self.on_call()
        if self.error is not None:
            raise self.error
        assert request.method == "POST" and str(request.url) == LOGIN_URL
        assert request.headers["content-type"] == "application/x-www-form-urlencoded"
        form = parse_qs(request.content.decode(), keep_blank_values=True)
        self.forms.append(form)
        ok = self.accounts.get(form["id"][0]) == form["password"][0]
        if ok:
            self.last_ok = form["id"][0]
            return httpx.Response(SUCCESS[0], headers=[("location", SUCCESS[1]), ("set-cookie", SESSION_COOKIE)])
        return httpx.Response(FAILURE[0], headers={"location": FAILURE[1]})

    @property
    def ids(self) -> list[str]:
        return [f["id"][0] for f in self.forms]


def make_provider(fake, **kwargs) -> CompanyLoginProvider:
    return CompanyLoginProvider(
        login_url=LOGIN_URL,
        local_login_emails=frozenset({"admin@example.com", "hong@example.com"}),
        timeout=1.0,
        transport=httpx.MockTransport(fake),
        **kwargs,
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


def resp(status, location=None, cookie=None):
    headers = []
    if location is not None:
        headers.append(("location", location))
    if cookie is not None:
        headers.append(("set-cookie", cookie))
    return httpx.Response(status, headers=headers)


def test_login_succeeded_only_when_every_rule_holds():
    assert login_succeeded(resp(*SUCCESS, cookie=SESSION_COOKIE), LOGIN_URL) is True
    future = "JSESSIONID=ABC; Path=/sentimgr; Max-Age=1800; Expires=Fri, 01 Jan 2100 00:00:00 GMT"
    assert login_succeeded(resp(*SUCCESS, cookie=future), LOGIN_URL) is True
    # 다른 곳의 error 글자(경로 이름, 다른 키의 값)는 실패 표시가 아니다
    assert login_succeeded(resp(302, "/sentimgr/main.do?next=/x/err", cookie=SESSION_COOKIE), LOGIN_URL) is True
    assert login_succeeded(resp(302, "/sentimgr/errors/list.do?mode=errata", cookie=SESSION_COOKIE), LOGIN_URL) is True
    assert login_succeeded(resp(302, "https://company.invalid/sentimgr/", cookie=SESSION_COOKIE), LOGIN_URL) is True


@pytest.mark.parametrize(
    "response",
    [
        resp(*FAILURE),  # 관찰한 실제 실패
        resp(*FAILURE, cookie=SESSION_COOKIE),
        resp(302, cookie=SESSION_COOKIE),  # Location 없음
        resp(302, "", cookie=SESSION_COOKIE),  # 빈 Location
        resp(304, SUCCESS[1], cookie=SESSION_COOKIE),
        resp(300, SUCCESS[1], cookie=SESSION_COOKIE),
        resp(200, cookie=SESSION_COOKIE),
        resp(302, "/sentimgr/loginFail.do", cookie=SESSION_COOKIE),
        resp(302, "/sentimgr/login.jsp?err=44", cookie=SESSION_COOKIE),
        resp(302, "/sentimgr/login", cookie=SESSION_COOKIE),
        resp(302, "/sentimgr/login.do;jsessionid=ABC", cookie=SESSION_COOKIE),
        resp(302, "/sentimgr/login%2Edo", cookie=SESSION_COOKIE),
        resp(302, "/sentimgr/%6Cogin.do", cookie=SESSION_COOKIE),
        resp(302, "/sentimgr/password/expired.do"),  # 쿠키 없음
        resp(302, "https://evil.invalid/sentimgr/main.do", cookie=SESSION_COOKIE),  # 다른 호스트
        resp(302, "//evil.invalid/sentimgr/main.do", cookie=SESSION_COOKIE),
        resp(302, "http://company.invalid/sentimgr/main.do", cookie=SESSION_COOKIE),  # 다른 scheme
        resp(302, "/sentimgr/main.do?error=", cookie=SESSION_COOKIE),
        resp(302, "/sentimgr/main.do?ERR=1", cookie=SESSION_COOKIE),
        resp(302, SUCCESS[1]),  # 성공처럼 보이지만 세션 쿠키 없음
        resp(302, SUCCESS[1], cookie="OTHER=1; Path=/"),
        resp(302, SUCCESS[1], cookie="JSESSIONID=; Path=/sentimgr"),
        # 쿠키를 지우는 Set-Cookie는 세션을 받은 것이 아니다
        resp(302, SUCCESS[1], cookie="JSESSIONID=deleteMe; Path=/sentimgr; Max-Age=0"),
        resp(302, SUCCESS[1], cookie="JSESSIONID=ABC; Path=/sentimgr; Max-Age=0"),
        resp(302, SUCCESS[1], cookie="JSESSIONID=ABC; Path=/sentimgr; max-age=-1"),
        resp(302, SUCCESS[1], cookie="JSESSIONID=ABC; Expires=Thu, 01 Jan 1970 00:00:00 GMT"),
        resp(302, SUCCESS[1], cookie="JSESSIONID=ABC; Expires=not-a-date"),
        resp(302, SUCCESS[1], cookie='JSESSIONID=""; Path=/'),
        resp(302, SUCCESS[1], cookie="JSESSIONID=DELETEME"),
        # 경로 매개변수·인코딩된 error 표시
        resp(302, "/sentimgr/main.do;error=44", cookie=SESSION_COOKIE),
        resp(302, "/sentimgr/main.do;jsessionid=X;err", cookie=SESSION_COOKIE),
        resp(302, "/sentimgr/main.do?error%3D44", cookie=SESSION_COOKIE),
        resp(302, "/sentimgr/main.do?x=1%26error%3D44", cookie=SESSION_COOKIE),
        resp(302, "/sentimgr/main.do?x=1&ERROR", cookie=SESSION_COOKIE),
    ],
)
def test_login_succeeded_fails_closed(response):
    assert login_succeeded(response, LOGIN_URL) is False


def test_login_rejected_only_for_error_redirect_to_login_page():
    assert login_rejected(resp(*FAILURE), LOGIN_URL) is True
    assert login_rejected(resp(302, "/sentimgr/login.jsp?err=44"), LOGIN_URL) is True
    assert login_rejected(resp(302, "/sentimgr/login.do;error=44"), LOGIN_URL) is True
    assert login_rejected(resp(302, "/sentimgr/login.do?error%3D44"), LOGIN_URL) is True
    assert login_rejected(resp(302, "/sentimgr/loginFail.do"), LOGIN_URL) is False  # error 키 없음
    assert login_rejected(resp(302, "/sentimgr/password/expired.do"), LOGIN_URL) is False
    assert login_rejected(resp(302, "https://evil.invalid/sentimgr/login.do?error=44"), LOGIN_URL) is False
    assert login_rejected(resp(200), LOGIN_URL) is False
    assert login_rejected(resp(302, "/sentimgr/main.do?error=1"), LOGIN_URL) is False


def test_company_id_accepts_id_or_company_email():
    p = make_provider(FakeCompany())
    assert p.company_id(" name ") == "name"
    assert p.company_id("Na.me-1_x") == "Na.me-1_x"
    assert p.company_id("name@coolcheck.co.kr") == "name"
    assert p.company_id("Name@CoolCheck.CO.KR") == "Name"
    assert p.company_id("name@other.test") is None
    assert p.company_id("na me") is None
    assert p.company_id("") is None
    assert p.company_id("a" * 65) is None


def test_get_auth_provider_company_uses_default_domain():
    base = {"database_url": "x", "test_database_url": "x", "auth_provider": "company"}
    assert Settings.model_fields["company_email_domain"].default == "coolcheck.co.kr"
    p = get_auth_provider(Settings(**base, local_login_emails=" A@x.com , b@y.com "))
    assert isinstance(p, CompanyLoginProvider)
    assert p.email_domain == "coolcheck.co.kr"  # 따로 정하지 않아도 된다
    assert p.local_login_emails == frozenset({"a@x.com", "b@y.com"})
    assert p.login_url == Settings.model_fields["company_login_url"].default
    assert get_auth_provider(Settings(**base, company_email_domain="@Corp.Test")).email_domain == "corp.test"
    for bad in ("", "nodot", "a@b.c"):
        with pytest.raises(ValueError):
            get_auth_provider(Settings(**base, company_email_domain=bad))
    with pytest.raises(ValueError):
        get_auth_provider(Settings(**base, company_login_url="http://company.invalid/login"))


def test_local_login_emails_default_depends_on_environment():
    base = {"database_url": "x", "test_database_url": "x"}
    dev = Settings(**base, app_env="development", local_login_emails=None)
    assert dev.local_login_email_set() == frozenset({"admin@example.com", "hong@example.com"})
    assert Settings(**base, app_env="production", local_login_emails=None).local_login_email_set() == frozenset()
    explicit = Settings(**base, app_env="production", local_login_emails="hong@example.com")
    assert explicit.local_login_email_set() == frozenset({"hong@example.com"})
    assert Settings(**base, app_env="development", local_login_emails="").local_login_email_set() == frozenset()


# ── 로그인 흐름 ─────────────────────────────────────────────────


async def test_success_creates_account_keyed_by_company_id(client, db, use_auth_provider):
    fake = FakeCompany({"Park": GOOD_PASSWORD})
    use_auth_provider(make_provider(fake))
    first = await sign_in(client, "Park", GOOD_PASSWORD)
    assert first.status_code == 200 and first.json()["isNewUser"] is True
    assert "lit_session=" in first.headers["set-cookie"]
    assert fake.forms == [{"loginRedirect": [""], "id": ["Park"], "password": [GOOD_PASSWORD]}]  # 입력한 대소문자 그대로
    uid = first.json()["userId"]
    user = await find_company_user(db, "park")
    assert user.id == uid
    assert user.email == "park@coolcheck.co.kr" and user.name == "Park"  # 이메일은 자동, 이름은 처음에 아이디
    assert user.auth_source == "company" and user.external_id == "park"
    assert user.password_hash is None and user.is_admin is False
    data = (await call(client, "loadAccountData")).json()
    assert data["recordMap"]["lit_user"][uid]["value"]["value"]["email"] == "park@coolcheck.co.kr"
    assert data["recordMap"]["user_root"][uid]["value"]["value"]["space_views"] == []  # 워크스페이스에 넣지 않음

    await call(client, "signOut")
    again = await sign_in(client, "Park@coolcheck.co.kr", GOOD_PASSWORD)
    assert again.json() == {"userId": uid, "isNewUser": False}
    assert fake.ids == ["Park", "Park"]
    assert len((await db.scalars(select(User))).all()) == 1


async def test_success_links_existing_account_with_company_email(client, db, use_auth_provider):
    # 관리자가 미리 만든 로컬 계정 kim@coolcheck.co.kr: 같은 users.id로 사내 아이디 kim에 연결한다.
    existing_id = (await create_user(db, "kim@coolcheck.co.kr", "김철수", LOCAL_PASSWORD)).id
    fake = FakeCompany({"kim": GOOD_PASSWORD})
    use_auth_provider(make_provider(fake))
    res = await sign_in(client, "kim@CoolCheck.co.kr", GOOD_PASSWORD)
    assert res.status_code == 200 and res.json() == {"userId": existing_id, "isNewUser": False}
    user = await find_company_user(db, "kim")
    assert user.id == existing_id and user.name == "김철수"
    assert user.auth_source == "company" and user.external_id == "kim" and user.email == "kim@coolcheck.co.kr"
    assert len((await db.scalars(select(User))).all()) == 1
    await call(client, "signOut")
    assert (await sign_in(client, "kim", GOOD_PASSWORD)).json() == {"userId": existing_id, "isNewUser": False}


async def test_account_linked_to_other_company_id_is_refused(client, db, use_auth_provider):
    # 이메일 kim@coolcheck.co.kr 계정이 이미 다른 사내 아이디(kim2)에 연결돼 있으면 kim으로는 들어가지 못한다.
    await create_user(db, "kim@coolcheck.co.kr", "김철수", None, auth_source="company", external_id="kim2")
    fake = FakeCompany({"kim": GOOD_PASSWORD})
    use_auth_provider(make_provider(fake))
    assert_refused(await sign_in(client, "kim", GOOD_PASSWORD))
    assert await find_company_user(db, "kim") is None


async def test_emails_other_than_test_accounts_are_refused(client, db, use_auth_provider):
    fake = FakeCompany({"choi": GOOD_PASSWORD})
    use_auth_provider(make_provider(fake))
    assert_refused(await sign_in(client, "choi@other.test", GOOD_PASSWORD))
    assert fake.forms == []


async def test_company_failure_is_refused(client, db, use_auth_provider, caplog):
    fake = FakeCompany({"lee": GOOD_PASSWORD})
    use_auth_provider(make_provider(fake))
    with caplog.at_level(logging.DEBUG):
        assert_refused(await sign_in(client, "lee", "wrong-pw"))
        assert_refused(await sign_in(client, "ghost", "wrong-pw"))
    assert fake.ids == ["lee", "ghost"]
    assert "wrong-pw" not in caplog.text
    assert await find_company_user(db, "ghost") is None


async def test_bad_ids_never_reach_company(client, db, use_auth_provider):
    fake = FakeCompany()
    use_auth_provider(make_provider(fake))
    for login in ("name@other.test", "na me", "a" * 65):
        assert_refused(await sign_in(client, login, GOOD_PASSWORD))
    assert fake.forms == []


async def test_allowlisted_local_accounts_use_local_password(client, db, use_auth_provider):
    hong = (await create_user(db, "hong@example.com", "홍길동", LOCAL_PASSWORD)).id
    admin = (await create_user(db, "admin@example.com", "관리자", LOCAL_PASSWORD, is_admin=True)).id
    fake = FakeCompany()
    use_auth_provider(make_provider(fake))
    res = await sign_in(client, "HONG@example.com", LOCAL_PASSWORD)
    assert res.status_code == 200 and res.json() == {"userId": hong, "isNewUser": False}
    assert (await sign_in(client, "admin@example.com", LOCAL_PASSWORD)).json()["userId"] == admin
    assert_refused(await sign_in(client, "hong@example.com", "wrong-pw"))
    assert_refused(await sign_in(client, "admin@example.com", "wrong-pw"))
    assert fake.forms == []  # 허용된 테스트 계정은 사내 서버로 보내지 않는다


async def test_non_allowlisted_local_accounts_cannot_use_local_password(client, db, use_auth_provider):
    await create_user(db, "kim@example.com", "김철수", LOCAL_PASSWORD)
    await create_user(db, "lee@coolcheck.co.kr", "이순신", LOCAL_PASSWORD)
    fake = FakeCompany()
    use_auth_provider(make_provider(fake))
    assert_refused(await sign_in(client, "kim@example.com", LOCAL_PASSWORD))
    # 회사 이메일 계정은 로컬 비밀번호가 있어도 사내 서버로만 확인한다.
    assert_refused(await sign_in(client, "lee", LOCAL_PASSWORD))
    assert_refused(await sign_in(client, "lee@coolcheck.co.kr", LOCAL_PASSWORD))
    assert fake.ids == ["lee", "lee"]


@pytest.mark.parametrize(
    "error",
    [httpx.ConnectTimeout("timed out"), httpx.ReadTimeout("timed out"), httpx.ConnectError("refused")],
)
async def test_unreachable_company_server(client, db, use_auth_provider, caplog, error):
    use_auth_provider(make_provider(FakeCompany(error=error)))
    with caplog.at_level(logging.DEBUG):
        res = await sign_in(client, "lee", LOCAL_PASSWORD)
    assert res.status_code == 503
    assert res.json()["message"] == UNREACHABLE_MESSAGE
    assert "set-cookie" not in res.headers
    assert LOCAL_PASSWORD not in caplog.text  # 로컬 비밀번호로 대신 들여보내지도, 기록하지도 않는다


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(502),
        httpx.Response(500),
        httpx.Response(403),
        httpx.Response(404),
        httpx.Response(429),
        httpx.Response(200, text="<html>login</html>"),
        httpx.Response(204),
        httpx.Response(400),
        httpx.Response(302),  # Location 없음
        httpx.Response(302, headers={"location": "/sentimgr/loginFail.do"}),  # error 키 없는 로그인 화면
        httpx.Response(302, headers={"location": SUCCESS[1]}),  # 성공 모양인데 세션 쿠키 없음
        httpx.Response(302, headers=[("location", "https://evil.invalid/x"), ("set-cookie", SESSION_COOKIE)]),
    ],
)
async def test_unrecognized_company_responses_are_unreachable(client, use_auth_provider, caplog, response):
    p = make_provider(lambda request: response)
    use_auth_provider(p)
    with caplog.at_level(logging.WARNING):
        res = await sign_in(client, "someone", GOOD_PASSWORD)
    assert res.status_code == 503 and res.json()["message"] == UNREACHABLE_MESSAGE
    assert "set-cookie" not in res.headers
    assert f"status={response.status_code}" in caplog.text
    assert GOOD_PASSWORD not in caplog.text and "someone" not in caplog.text


async def test_db_transaction_is_released_during_company_call(client, db, use_auth_provider):
    seen: list[bool] = []
    fake = FakeCompany({"lee": GOOD_PASSWORD}, on_call=lambda: seen.append(db.in_transaction()))
    use_auth_provider(make_provider(fake))
    await db.scalar(select(User.id).limit(1))  # 요청 세션에 트랜잭션이 열려 있는 상태
    assert db.in_transaction()
    res = await sign_in(client, "lee", GOOD_PASSWORD)
    assert res.status_code == 200
    assert seen == [False]


class _NoDb:
    def in_transaction(self) -> bool:
        return False


async def test_whole_company_call_is_bounded_by_total_timeout():
    async def slow(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(5)
        return httpx.Response(FAILURE[0], headers={"location": FAILURE[1]})

    p = make_provider(slow, total_timeout=0.05)
    with pytest.raises(ServiceUnavailableError) as err:
        await p.authenticate(_NoDb(), "lee", GOOD_PASSWORD)
    assert err.value.message == UNREACHABLE_MESSAGE


async def test_concurrent_company_calls_are_capped():
    release = asyncio.Event()
    active = 0
    peak = 0

    async def held(request: httpx.Request) -> httpx.Response:
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        try:
            await release.wait()
        finally:
            active -= 1
        return httpx.Response(FAILURE[0], headers={"location": FAILURE[1]})

    p = make_provider(held, max_concurrent=2, total_timeout=0.3)
    tasks = [asyncio.create_task(p.authenticate(_NoDb(), f"user{i}", GOOD_PASSWORD)) for i in range(3)]
    await asyncio.sleep(0.1)
    assert peak == 2  # 세 번째는 빈 자리를 기다린다
    done = await asyncio.gather(*tasks, return_exceptions=True)
    # 앞의 둘은 전체 시간을 넘겨, 세 번째는 빈 자리를 얻지 못해 모두 503
    assert all(isinstance(r, ServiceUnavailableError) for r in done)
    assert peak == 2
    release.set()


# ── 로그인 시도 제한 ────────────────────────────────────────────


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def assert_limited(res):
    assert res.status_code == 429
    assert res.json()["message"] == RATE_LIMITED_MESSAGE
    assert "set-cookie" not in res.headers


async def test_failures_per_id_are_limited_before_company_call(client, use_auth_provider):
    clock = Clock()
    fake = FakeCompany({"lee": GOOD_PASSWORD})
    use_auth_provider(make_provider(fake, throttle=LoginThrottle(clock=clock)))
    for login in ("lee", "LEE", "lee@coolcheck.co.kr", "Lee@CoolCheck.co.kr", "lee"):
        assert_refused(await sign_in(client, login, "wrong-pw"))
    assert len(fake.forms) == 5
    assert_limited(await sign_in(client, "lee", GOOD_PASSWORD))  # 맞는 비밀번호여도 사내 서버에 보내지 않음
    assert_limited(await sign_in(client, "LEE", "wrong-pw"))
    assert len(fake.forms) == 5
    assert (await sign_in(client, "other", "wrong-pw")).status_code == 401  # 다른 아이디는 영향 없음
    clock.now += 15 * 60 + 1
    assert (await sign_in(client, "lee", GOOD_PASSWORD)).status_code == 200  # 15분이 지나면 다시 가능


async def test_success_clears_id_failures(client, use_auth_provider):
    fake = FakeCompany({"lee": GOOD_PASSWORD})
    use_auth_provider(make_provider(fake))
    for _ in range(4):
        assert_refused(await sign_in(client, "lee", "wrong-pw"))
    assert (await sign_in(client, "lee", GOOD_PASSWORD)).status_code == 200
    await call(client, "signOut")
    for _ in range(4):
        assert_refused(await sign_in(client, "lee", "wrong-pw"))
    assert (await sign_in(client, "lee", GOOD_PASSWORD)).status_code == 200


async def test_failures_per_ip_are_limited(client, use_auth_provider):
    fake = FakeCompany({"last": GOOD_PASSWORD})
    use_auth_provider(make_provider(fake))
    for i in range(20):
        assert_refused(await sign_in(client, f"user{i}", "wrong-pw"))
    assert len(fake.forms) == 20
    assert_limited(await sign_in(client, "last", GOOD_PASSWORD))
    assert len(fake.forms) == 20


async def test_allowlisted_local_logins_are_limited_too(client, db, use_auth_provider):
    await create_user(db, "hong@example.com", "홍길동", LOCAL_PASSWORD)
    fake = FakeCompany()
    use_auth_provider(make_provider(fake))
    for _ in range(5):
        assert_refused(await sign_in(client, "hong@example.com", "wrong-pw"))
    assert_limited(await sign_in(client, "HONG@example.com", LOCAL_PASSWORD))
    assert fake.forms == []


def test_throttle_ip_limit_and_window():
    clock = Clock()
    t = LoginThrottle(max_per_id=5, max_per_ip=20, clock=clock)
    for i in range(20):
        t.reserve(f"id{i}", "10.0.0.1")  # 확인 전에 적은 시도는 성공하지 않는 한 실패로 남는다
    with pytest.raises(RateLimitedError):
        t.reserve("fresh", "10.0.0.1")
    t.reserve("fresh", "10.0.0.2")  # 다른 IP는 영향 없음
    clock.now += 15 * 60 + 1
    t.reserve("fresh", "10.0.0.1")


def test_throttle_success_and_release():
    clock = Clock()
    t = LoginThrottle(max_per_id=2, max_per_ip=3, clock=clock)
    at = t.reserve("lee", "ip")
    t.succeeded("lee", "ip", at)  # 성공한 시도는 아이디·IP 어느 쪽에도 남지 않는다
    for _ in range(2):
        at = t.reserve("kim", "ip")
        t.release_id("kim", at)  # 확인 못 한 시도: 아이디에서는 빠지고 IP에는 남는다
    t.reserve("kim", "ip")
    with pytest.raises(RateLimitedError):
        t.reserve("other", "ip")  # IP 3회


def test_throttle_keys_are_bounded():
    t = LoginThrottle(max_per_id=5, max_per_ip=10_000_000)
    t.reserve("x" * 100_000, "ip")
    assert all(len(k) == 16 for k in t._by_id)  # 입력 길이와 상관없이 16바이트
    for i in range(10_050):
        t.reserve(f"id{i}", "ip")
    assert len(t._by_id) <= 10_000


async def test_concurrent_attempts_cannot_pass_the_id_limit():
    hits = 0

    async def slow(request: httpx.Request) -> httpx.Response:
        nonlocal hits
        hits += 1
        await asyncio.sleep(0.05)
        return httpx.Response(FAILURE[0], headers={"location": FAILURE[1]})

    p = make_provider(slow, max_concurrent=100)
    results = await asyncio.gather(
        *(p.authenticate(_NoDb(), "lee", f"guess-{i}", client_ip="10.0.0.9") for i in range(30)),
        return_exceptions=True,
    )
    assert hits == 5  # 동시에 30번 보내도 한도(5)만 사내 서버에 닿는다
    assert sum(r is None for r in results) == 5
    assert sum(isinstance(r, RateLimitedError) for r in results) == 25


async def test_concurrent_attempts_cannot_pass_the_ip_limit():
    hits = 0

    async def slow(request: httpx.Request) -> httpx.Response:
        nonlocal hits
        hits += 1
        await asyncio.sleep(0.05)
        return httpx.Response(FAILURE[0], headers={"location": FAILURE[1]})

    p = make_provider(slow, max_concurrent=100)
    await asyncio.gather(*(p.authenticate(_NoDb(), f"user{i}", "pw", client_ip="10.0.0.9") for i in range(40)), return_exceptions=True)
    assert hits == 20


async def test_unreachable_and_slot_timeouts_count_for_ip_only():
    async def slow(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(5)
        return httpx.Response(FAILURE[0], headers={"location": FAILURE[1]})

    p = make_provider(slow, max_concurrent=1, total_timeout=0.05, throttle=LoginThrottle(max_per_id=5, max_per_ip=3))
    results = await asyncio.gather(*(p.authenticate(_NoDb(), "lee", "pw", client_ip="10.0.0.9") for _ in range(3)), return_exceptions=True)
    # 한 건은 사내 서버 응답 시간 초과, 두 건은 빈자리를 기다리다 시간 초과 — 모두 503
    assert all(isinstance(r, ServiceUnavailableError) for r in results)
    with pytest.raises(RateLimitedError):  # IP 한도(3)에는 들어갔다
        await p.authenticate(_NoDb(), "other", "pw", client_ip="10.0.0.9")
    # 아이디 한도에는 들어가지 않았다(서버 장애로 사람이 잠기지 않게): 다른 IP에서는 바로 시도할 수 있다
    p._transport = httpx.MockTransport(lambda r: httpx.Response(FAILURE[0], headers={"location": FAILURE[1]}))
    assert await p.authenticate(_NoDb(), "lee", "pw", client_ip="10.0.0.10") is None


async def test_allowlisted_email_spellings_share_one_budget(client, db, use_auth_provider):
    await create_user(db, "hong@example.com", "홍길동", LOCAL_PASSWORD)
    use_auth_provider(make_provider(FakeCompany()))
    for login in ("hong@example.com", "HONG@example.com", " Hong@Example.COM ", "hong@EXAMPLE.com", "hONG@example.com"):
        assert_refused(await sign_in(client, login, "wrong-pw"))
    assert_limited(await sign_in(client, "hong@example.com", LOCAL_PASSWORD))


async def test_long_login_and_password_are_refused_before_checking(client, db, use_auth_provider):
    await create_user(db, "hong@example.com", "홍길동", LOCAL_PASSWORD)
    fake = FakeCompany()
    p = make_provider(fake)
    use_auth_provider(p)
    assert_refused(await sign_in(client, "a" * 255, GOOD_PASSWORD))
    assert_refused(await sign_in(client, "x" * 250 + "@example.com", GOOD_PASSWORD))
    assert_refused(await sign_in(client, "hong@example.com", "p" * 257))
    assert fake.forms == [] and p.throttle._by_id == {} and p.throttle._by_ip == {}  # 확인도 기록도 하지 않음
    assert (await sign_in(client, "hong@example.com", LOCAL_PASSWORD)).status_code == 200


async def test_allowlisted_local_path_caps_password_before_argon2(db):
    await create_user(db, "hong@example.com", "홍길동", LOCAL_PASSWORD)
    p = make_provider(FakeCompany())
    calls = []
    original = p._local.authenticate

    async def spy(*args, **kwargs):
        calls.append(args)
        return await original(*args, **kwargs)

    p._local.authenticate = spy
    assert await p.authenticate(db, "hong@example.com", "p" * 257) is None
    assert calls == []


# ── 기존 계정 연결: 로컬 비밀번호·세션 정리, 동시 충돌 ───────────────────


async def test_linking_clears_local_password_and_sessions(client, db, use_auth_provider):
    from app.auth.models import AuthSession
    from app.auth.sessions import create_session

    existing = await create_user(db, "kim@coolcheck.co.kr", "김철수", LOCAL_PASSWORD)
    existing_id = existing.id
    old_token = await create_session(db, existing_id)
    use_auth_provider(make_provider(FakeCompany({"kim": GOOD_PASSWORD})))
    res = await sign_in(client, "kim", GOOD_PASSWORD)
    assert res.json() == {"userId": existing_id, "isNewUser": False}
    user = await find_company_user(db, "kim")
    await db.refresh(user)
    assert user.password_hash is None
    sessions = (await db.scalars(select(AuthSession).where(AuthSession.user_id == existing_id))).all()
    assert len(sessions) == 1  # 예전 세션은 지우고 이번 로그인 세션만 남는다
    client.cookies.set("lit_session", old_token)
    assert (await call(client, "loadAccountData")).status_code == 401


async def test_linking_keeps_password_for_allowlisted_test_account(db):
    from app.auth.providers import Identity
    from app.auth.users import provision_external_user

    await create_user(db, "hong@coolcheck.co.kr", "홍길동", LOCAL_PASSWORD)
    ident = Identity(email="hong@coolcheck.co.kr", name="hong", external_id="hong")
    user = await provision_external_user(
        db, ident, "company", link_existing=True, keep_password_emails=frozenset({"hong@coolcheck.co.kr"})
    )
    assert user.password_hash is not None and user.external_id == "hong"


async def test_unique_conflict_on_link_retries_lookup_instead_of_500(db, monkeypatch):
    from app.auth import users as users_module
    from app.auth.providers import Identity

    await create_user(db, "kim@coolcheck.co.kr", "김철수", LOCAL_PASSWORD)
    # 다른 요청이 먼저 사내 아이디 kim으로 계정을 만든 상황을 흉내 낸다: 연결 커밋이 고유 제약에 걸린다.
    winner = await create_user(db, "kim2@coolcheck.co.kr", "kim", None, auth_source="company", external_id="kim")
    winner_id = winner.id
    calls = {"n": 0}
    original = users_module._by_external_id

    async def first_miss(db_, source, external_id):
        calls["n"] += 1
        return None if calls["n"] == 1 else await original(db_, source, external_id)

    monkeypatch.setattr(users_module, "_by_external_id", first_miss)
    ident = Identity(email="kim@coolcheck.co.kr", name="kim", external_id="kim")
    user = await users_module.provision_external_user(db, ident, "company", link_existing=True)
    assert user.id == winner_id
    monkeypatch.setattr(users_module, "_by_external_id", lambda *a: _none())
    with pytest.raises(ValueError):
        await users_module.provision_external_user(db, ident, "company", link_existing=True)


async def _none():
    return None


async def test_email_sync_conflict_keeps_signing_in(db, monkeypatch):
    from app.auth import users as users_module
    from app.auth.providers import Identity

    user = await create_user(db, "park@old.test", "park", None, auth_source="company", external_id="park")
    uid = user.id
    await create_user(db, "park@coolcheck.co.kr", "다른 사람", LOCAL_PASSWORD)  # 새 주소를 이미 다른 계정이 씀
    ident = Identity(email="park@coolcheck.co.kr", name="park", external_id="park")
    # 확인과 커밋 사이에 다른 요청이 그 주소를 가져간 상황: 확인은 비어 있다고 답하고 커밋이 고유 제약에 걸린다.
    original = users_module.find_user_by_email

    async def says_free(db_, email):
        return None if email == "park@coolcheck.co.kr" else await original(db_, email)

    monkeypatch.setattr(users_module, "find_user_by_email", says_free)
    got = await users_module.provision_external_user(db, ident, "company", link_existing=True)
    assert got.id == uid and got.email == "park@old.test"


async def test_check_sign_in_methods_with_company_provider(client, use_auth_provider):
    use_auth_provider(make_provider(FakeCompany()))
    r = await call(client, "checkSignInMethods", {"email": "anyone"})
    assert r.json() == {"hasAccount": True, "passwordSignIn": True, "mustReverify": False}


def test_page_name_reads_profile_box():
    page = ('<span class="name">아님</span><div class="profileBox">\n <span onclick="MyPage_exec();" '
            'class="name  st-pointer st-color-link"><i class="fas fa-user-circle fa-lg"></i> 강&amp;태현 </span></div>')
    assert page_name(page) == "강&태현"
    assert page_name("<html></html>") is None


async def test_name_comes_from_company_page_until_user_changes_it(client, db, use_auth_provider):
    from app.records.seed import save
    from app.records.store import get_record
    fake = FakeCompany({"Park": GOOD_PASSWORD, "kim": GOOD_PASSWORD}, names={"Park": "박영수"})
    use_auth_provider(make_provider(fake))
    # 새 계정: 처음부터 사내 시스템의 이름. 첫 화면은 로그인이 보낸 주소를 같은 세션으로 읽는다
    uid = (await sign_in(client, "Park", GOOD_PASSWORD)).json()["userId"]
    assert fake.pages == ["https://company.invalid" + SUCCESS[1]]
    data = (await call(client, "loadAccountData")).json()
    assert data["recordMap"]["lit_user"][uid]["value"]["value"]["name"] == "박영수"
    # 아이디 이름으로 이미 있던 계정: 다음 로그인 때 바뀐다(이름을 못 읽으면 그대로)
    kid = (await sign_in(client, "kim", GOOD_PASSWORD)).json()["userId"]
    await call(client, "loadAccountData")
    assert (await get_record(db, "lit_user", kid))["name"] == "kim"
    fake.names["kim"] = "김민지"
    await sign_in(client, "kim", GOOD_PASSWORD)
    lit = await get_record(db, "lit_user", kid)
    assert lit["name"] == "김민지" and lit["given_name"] == "김민지"
    # 사용자가 바꾼 이름은 그대로 둔다
    await save(db, "lit_user", {**lit, "name": "민지"})
    await db.commit()
    fake.names["kim"] = "김민지2"
    await sign_in(client, "kim", GOOD_PASSWORD)
    assert (await get_record(db, "lit_user", kid))["name"] == "민지"


def test_page_job_reads_department_and_position_from_login_comment():
    page = ("<html><!-- Login [seq=1, name=강태현, id=consult35, pwd=SECRETHASH, part=컨설팅팀, lv=5, "
            "display=Y, job_order=22, emp_color=#cd8886, emp_position=강태현 수습사원] --></html>")
    assert page_job(page, "강태현") == ("컨설팅팀", "수습사원")
    assert "SECRETHASH" not in str(page_job(page, None))
    assert page_job(page.replace("part=컨설팅팀", "part=null"), "강태현") == (None, "수습사원")
    assert page_job(page.replace("emp_position=강태현 수습사원", "emp_position="), "강태현") == ("컨설팅팀", None)
    assert page_job("<html></html>", "강태현") == (None, None)


async def test_department_and_job_title_come_from_company_page(client, db, use_auth_provider):
    from app.members.people import profile_of
    from app.records.permissions import Lookup as RecordLookup
    from app.records.store import get_record
    fake = FakeCompany({"Park": GOOD_PASSWORD}, names={"Park": "박영수"}, titles={"Park": ("컨설팅팀", "박영수 수습사원")})
    use_auth_provider(make_provider(fake))
    # 첫 로그인(새 계정)부터 팀명과 직급을 따로 저장한다
    uid = (await sign_in(client, "Park", GOOD_PASSWORD)).json()["userId"]
    settings = (await get_record(db, "user_settings", uid))["settings"]
    assert (settings["department"], settings["job_title"]) == ("컨설팅팀", "수습사원")
    assert settings["time_zone"] == "Asia/Seoul"  # 기본 설정은 그대로 만든다
    # 직급이 바뀌면 다음 로그인 때 따라간다
    fake.titles["Park"] = ("컨설팅팀", "박영수 사원")
    await sign_in(client, "Park", GOOD_PASSWORD)
    assert (await get_record(db, "user_settings", uid))["settings"]["job_title"] == "사원"
    # 주석이 사라지면 있던 값을 지우지 않는다
    del fake.titles["Park"]
    await sign_in(client, "Park", GOOD_PASSWORD)
    settings = (await get_record(db, "user_settings", uid))["settings"]
    assert (settings["department"], settings["job_title"]) == ("컨설팅팀", "사원")
    # 사람 카드의 직함은 '<팀명> <직급>'
    space = {"id": "s1", "permissions": [{"type": "user_permission", "role": "editor", "user_id": uid}]}
    assert (await profile_of(RecordLookup(db), space, uid, uid))["title"] == "컨설팅팀 사원"


async def test_name_page_failure_does_not_block_login(client, db, use_auth_provider):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            raise httpx.ConnectError("down")
        return httpx.Response(SUCCESS[0], headers=[("location", SUCCESS[1]), ("set-cookie", SESSION_COOKIE)])
    use_auth_provider(make_provider(handler))
    res = await sign_in(client, "Park", GOOD_PASSWORD)
    assert res.status_code == 200
    assert (await find_company_user(db, "park")).name == "Park"
