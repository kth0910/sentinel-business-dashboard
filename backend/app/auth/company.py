"""사내 업무관리시스템 로그인으로 사람을 확인하는 인증 공급자.

사내 시스템(`COMPANY_LOGIN_URL`, 기본 work.coolcheck.co.kr/sentimgr/login)에 로그인 폼과 같은 값
(loginRedirect, id, password)을 보내고, 응답으로 성공 여부만 판단한다. 비밀번호는 저장하거나 기록하지 않는다.

계정은 사내 아이디로 구분한다(users.auth_source="company", users.external_id=<아이디 소문자>). 계정 이메일은
자동으로 `<아이디 소문자>@<COMPANY_EMAIL_DOMAIN>`(기본 coolcheck.co.kr)이고 사용자가 바꾸지 않는다. 그 이메일로
관리자가 미리 만든 계정이 있으면 같은 users.id로 연결한다. `LOCAL_LOGIN_EMAILS`에 있는 테스트 계정만 이메일을
입력해 사내 시스템 대신 로컬 비밀번호로 확인한다.
"""

import asyncio
import logging
from urllib.parse import SplitResult, parse_qs, unquote, urlsplit

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.providers import Identity, LocalPasswordProvider
from app.auth.throttle import LoginThrottle
from app.auth.users import COMPANY_ID_RE, COMPANY_SOURCE, company_email, normalize_company_id, normalize_email
from app.config import Settings
from app.rpc.errors import ServiceUnavailableError

logger = logging.getLogger(__name__)

UNREACHABLE_MESSAGE = "사내 로그인 서버에 연결할 수 없습니다. 잠시 뒤에 다시 시도해 주세요."

_MAX_PASSWORD_LENGTH = 256

# ── 사내 로그인 응답 판단 규칙 (이 블록 한 곳에만 둔다) ─────────────────────────────
# 2026-12-01 가짜 아이디로 확인한 실패 응답:
#   302, Location: /sentimgr/login.do?error=44&loginRedirect=/sentimgr/login, Set-Cookie 없음, 본문 없음
# 성공 응답은 아직 보지 못했다. 아래 성공 규칙은 실제 로그인으로 확인해야 하는 가정이다.
_ERROR_QUERY_KEYS = ("error", "err")
_LOGIN_SEGMENT_PREFIX = "login"  # login, login.do, login.jsp, loginFail.do … 모두 로그인 화면으로 본다
_SESSION_COOKIE = "JSESSIONID"


def _location(response: httpx.Response) -> SplitResult | None:
    """3xx 리다이렉트이고 Location이 비어 있지 않으면 그 주소. 아니면 None."""
    if not response.has_redirect_location:
        return None
    raw = response.headers.get("location", "").strip()
    if not raw or "\\" in raw or any(ord(c) < 0x20 for c in raw):
        return None
    try:
        return urlsplit(raw)
    except ValueError:
        return None


def _same_origin(location: SplitResult, login_url: str) -> bool:
    """상대 주소이거나, 로그인 주소와 scheme·host·port가 같아야 한다."""
    if not location.scheme and not location.netloc:
        return True
    base = urlsplit(login_url)
    try:
        return (
            location.scheme.lower() == base.scheme.lower()
            and (location.hostname or "") == (base.hostname or "")
            and location.port == base.port
        )
    except ValueError:  # 잘못된 port
        return False


def _path_segments(location: SplitResult) -> list[str]:
    path = location.path
    for _ in range(3):  # %2E, %252E 같은 인코딩을 풀어서 비교한다
        decoded = unquote(path)
        if decoded == path:
            break
        path = decoded
    return [seg.split(";", 1)[0].lower() for seg in path.split("/") if seg]


def _is_login_page(location: SplitResult) -> bool:
    return any(seg.startswith(_LOGIN_SEGMENT_PREFIX) for seg in _path_segments(location))


def _has_error_key(location: SplitResult) -> bool:
    query = parse_qs(location.query, keep_blank_values=True)
    return any(key.lower() in _ERROR_QUERY_KEYS for key in query)


def _sets_session_cookie(response: httpx.Response) -> bool:
    for header in response.headers.get_list("set-cookie"):
        name, _, rest = header.partition("=")
        if name.strip() == _SESSION_COOKIE and rest.split(";", 1)[0].strip():
            return True
    return False


def login_succeeded(response: httpx.Response, login_url: str) -> bool:
    """사내 로그인 성공. 아래를 모두 만족할 때만 True(나머지는 모두 성공이 아님 — fail-closed).

    1. 3xx 리다이렉트이고 Location이 비어 있지 않다.
    2. Location이 로그인 주소와 같은 출처(상대 주소 또는 같은 scheme·host·port)다.
    3. 경로(인코딩을 푼 뒤)의 어느 부분도 login으로 시작하지 않는다(로그인 화면·실패 화면이 아님).
    4. 쿼리에 error/err 키가 없다(값이 비어 있어도).
    5. Set-Cookie로 JSESSIONID를 새로 받는다(관찰한 실패 응답에는 쿠키가 없었다).
    """
    location = _location(response)
    return (
        location is not None
        and _same_origin(location, login_url)
        and not _is_login_page(location)
        and not _has_error_key(location)
        and _sets_session_cookie(response)
    )


def login_rejected(response: httpx.Response, login_url: str) -> bool:
    """알아본 실패 모양: 같은 출처의 로그인 화면으로, error/err 키를 붙여 돌려보낸다. 이때만 "아이디·비밀번호 틀림"."""
    location = _location(response)
    return (
        location is not None
        and _same_origin(location, login_url)
        and _is_login_page(location)
        and _has_error_key(location)
    )


# ───────────────────────────────────────────────────────────────────────────


class CompanyLoginProvider:
    name = COMPANY_SOURCE
    allows_provisioning = True
    links_existing_accounts = True

    def __init__(
        self,
        login_url: str,
        local_login_emails: frozenset[str],
        timeout: float = 5.0,
        email_domain: str = "coolcheck.co.kr",
        total_timeout: float = 8.0,
        max_concurrent: int = 4,
        transport: httpx.AsyncBaseTransport | None = None,
        throttle: LoginThrottle | None = None,
    ) -> None:
        parsed = urlsplit(login_url)
        if parsed.scheme.lower() != "https" or not parsed.hostname:
            raise ValueError("COMPANY_LOGIN_URL은 https 주소여야 합니다.")
        domain = email_domain.strip().lstrip("@").lower()
        if not domain or "@" in domain or "." not in domain:
            raise ValueError("COMPANY_EMAIL_DOMAIN이 올바른 도메인이 아닙니다.")
        self.login_url = login_url
        self.email_domain = domain
        self.local_login_emails = frozenset(normalize_email(e) for e in local_login_emails)
        self.timeout = timeout
        self.total_timeout = total_timeout
        self._slots = asyncio.Semaphore(max_concurrent)
        self._transport = transport  # 테스트에서 사내 서버 대신 가짜 응답을 끼우는 자리
        self.throttle = throttle or LoginThrottle()
        self._local = LocalPasswordProvider()

    @classmethod
    def from_settings(cls, settings: Settings) -> "CompanyLoginProvider":
        return cls(
            login_url=settings.company_login_url,
            local_login_emails=settings.local_login_email_set(),
            timeout=settings.company_login_timeout,
            email_domain=settings.company_email_domain,
            total_timeout=settings.company_login_total_timeout,
            max_concurrent=settings.company_login_max_concurrent,
        )

    def company_id(self, login: str) -> str | None:
        """입력값(`name` 또는 `name@<회사 도메인>`)에서 사내 아이디를 꺼낸다(입력한 대소문자 그대로). 아니면 None."""
        login = login.strip()
        if "@" in login:
            local_part, _, domain = login.rpartition("@")
            if domain.lower() != self.email_domain:
                return None
            login = local_part
        return login if COMPANY_ID_RE.fullmatch(login) else None

    @staticmethod
    def _throttle_key(login: str, company_id: str | None) -> str:
        # name, NAME, name@<회사 도메인>을 같은 아이디로 센다. 테스트 계정 이메일은 소문자 이메일로 센다.
        return normalize_company_id(company_id) if company_id else normalize_email(login)

    async def authenticate(
        self, db: AsyncSession, email: str, password: str, client_ip: str = ""
    ) -> Identity | None:
        login = email.strip()
        company_id = self.company_id(login)
        key = self._throttle_key(login, company_id)
        self.throttle.check(key, client_ip)  # 한도를 넘으면 사내 서버·비밀번호 확인 전에 429
        identity = await self._authenticate(db, login, company_id, password)
        if identity is None:
            self.throttle.record_failure(key, client_ip)
        else:
            self.throttle.record_success(key)
        return identity

    async def _authenticate(
        self, db: AsyncSession, login: str, company_id: str | None, password: str
    ) -> Identity | None:
        # 허용된 테스트 계정만 로컬 비밀번호로 확인한다(사내 서버에 보내지 않음).
        candidate = normalize_email(login) if "@" in login else (
            company_email(company_id, self.email_domain) if company_id else None
        )
        if candidate is not None and candidate in self.local_login_emails:
            return await self._local.authenticate(db, candidate, password)
        if company_id is None or not password or len(password) > _MAX_PASSWORD_LENGTH:
            return None
        # 사내 서버를 기다리는 동안 DB 연결을 쥐고 있지 않게 요청의 트랜잭션을 끝낸다(이후 조회는 새로 연결).
        if db.in_transaction():
            await db.rollback()
        if not await self._check_company_login(company_id, password):
            return None
        # 이름은 처음에 아이디로 둔다(사용자가 설정에서 바꿀 수 있다).
        return Identity(
            email=company_email(company_id, self.email_domain),
            name=company_id,
            external_id=normalize_company_id(company_id),
        )

    async def _check_company_login(self, company_id: str, password: str) -> bool:
        form = {"loginRedirect": "", "id": company_id, "password": password}
        try:
            async with asyncio.timeout(self.total_timeout):
                async with self._slots:  # 동시 요청 상한. 빈 자리를 기다리는 시간도 전체 시간에 들어간다
                    async with httpx.AsyncClient(
                        timeout=self.timeout,
                        follow_redirects=False,
                        trust_env=False,
                        transport=self._transport,
                    ) as client:
                        response = await client.post(self.login_url, data=form)
        except (httpx.HTTPError, TimeoutError) as exc:
            # 예외 문자열에는 요청 정보가 섞일 수 있어 종류만 남긴다.
            logger.warning("사내 로그인 서버 요청 실패: %s", type(exc).__name__)
            raise ServiceUnavailableError(UNREACHABLE_MESSAGE) from None
        if login_succeeded(response, self.login_url):
            return True
        if login_rejected(response, self.login_url):
            return False
        # 알아보지 못한 응답(5xx, 403·404·429, 2xx, 다른 출처, 쿠키 없는 성공 모양 등)은 틀림이 아니라 서버 문제로 본다.
        location = _location(response)
        logger.warning(
            "사내 로그인 서버가 예상하지 못한 응답을 보냄: status=%s path=%s",
            response.status_code,
            (location.path if location else "") or "-",
        )
        raise ServiceUnavailableError(UNREACHABLE_MESSAGE)
