"""사내 업무관리시스템 로그인으로 사람을 확인하는 인증 공급자.

사내 시스템(`COMPANY_LOGIN_URL`, 기본 work.coolcheck.co.kr/sentimgr/login)에 로그인 폼과 같은 값
(loginRedirect, id, password)을 보내고, 응답으로 성공 여부만 판단한다. 비밀번호는 저장하거나 기록하지 않는다.

계정은 사내 아이디로 구분한다(users.auth_source="company", users.external_id=<아이디 소문자>). 계정 이메일은
자동으로 `<아이디 소문자>@<COMPANY_EMAIL_DOMAIN>`(기본 coolcheck.co.kr)이고 사용자가 바꾸지 않는다. 그 이메일로
관리자가 미리 만든 계정이 있으면 같은 users.id로 연결한다. `LOCAL_LOGIN_EMAILS`에 있는 테스트 계정만 이메일을
입력해 사내 시스템 대신 로컬 비밀번호로 확인한다.
"""

import asyncio
import html
import logging
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import SplitResult, unquote, urlsplit

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.providers import Identity, LocalPasswordProvider
from app.auth.throttle import LoginThrottle
from app.auth.users import COMPANY_ID_RE, COMPANY_SOURCE, company_email, normalize_company_id, normalize_email
from app.config import Settings
from app.rpc.errors import ServiceUnavailableError

logger = logging.getLogger(__name__)

UNREACHABLE_MESSAGE = "사내 로그인 서버에 연결할 수 없습니다. 잠시 뒤에 다시 시도해 주세요."

MAX_PASSWORD_LENGTH = 256

# ── 사내 로그인 응답 판단 규칙 (이 블록 한 곳에만 둔다) ─────────────────────────────
# 2026-12-01 가짜 아이디로 확인한 실패 응답:
#   302, Location: /sentimgr/login.do?error=44&loginRedirect=/sentimgr/login, Set-Cookie 없음, 본문 없음
# 성공 응답은 아직 보지 못했다. 아래 성공 규칙은 실제 로그인으로 확인해야 하는 가정이다.
# 쿼리(`?error=`, `?err`, 인코딩된 `error%3D`)나 경로 매개변수(`;error=`)에 error/err 키가 있으면 실패 표시로 본다.
_ERROR_MARK_RE = re.compile(r"(?:^|[;&?])\s*(?:error|err)\s*(?:=|&|;|$)", re.IGNORECASE)
_DELETED_COOKIE_VALUES = ("", "deleteme")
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


def _decoded(text: str) -> str:
    for _ in range(3):  # %2E, %252E 같은 인코딩을 풀어서 비교한다
        decoded = unquote(text)
        if decoded == text:
            break
        text = decoded
    return text


def _path_segments(location: SplitResult) -> list[str]:
    return [seg.split(";", 1)[0].lower() for seg in _decoded(location.path).split("/") if seg]


def _is_login_page(location: SplitResult) -> bool:
    return any(seg.startswith(_LOGIN_SEGMENT_PREFIX) for seg in _path_segments(location))


def _has_error_key(location: SplitResult) -> bool:
    params = ";".join(seg.split(";", 1)[1] for seg in _decoded(location.path).split("/") if ";" in seg)
    return bool(_ERROR_MARK_RE.search(_decoded(location.query)) or _ERROR_MARK_RE.search(params))


def _deletes_cookie(value: str, attrs: list[str]) -> bool:
    """값이 비었거나 deleteMe, Max-Age<=0, 지난 Expires면 쿠키를 지우는 응답이다(읽을 수 없는 값도 지우는 것으로 본다)."""
    if value.strip().strip('"').lower() in _DELETED_COOKIE_VALUES:
        return True
    for attr in attrs:
        key, _, val = attr.partition("=")
        key, val = key.strip().lower(), val.strip()
        if key == "max-age":
            try:
                if int(val) <= 0:
                    return True
            except ValueError:
                return True
        elif key == "expires":
            try:
                when = parsedate_to_datetime(val)
            except (TypeError, ValueError, IndexError):
                return True
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
            if when <= datetime.now(timezone.utc):
                return True
    return False


def _sets_session_cookie(response: httpx.Response) -> bool:
    for header in response.headers.get_list("set-cookie"):
        first, *attrs = header.split(";")
        name, _, value = first.partition("=")
        if name.strip() == _SESSION_COOKIE and not _deletes_cookie(value, attrs):
            return True
    return False


def login_succeeded(response: httpx.Response, login_url: str) -> bool:
    """사내 로그인 성공. 아래를 모두 만족할 때만 True(나머지는 모두 성공이 아님 — fail-closed).

    1. 3xx 리다이렉트이고 Location이 비어 있지 않다.
    2. Location이 로그인 주소와 같은 출처(상대 주소 또는 같은 scheme·host·port)다.
    3. 경로(인코딩을 푼 뒤)의 어느 부분도 login으로 시작하지 않는다(로그인 화면·실패 화면이 아님).
    4. 쿼리·경로 매개변수에 error/err 키가 없다(값이 비어 있거나 인코딩돼 있어도).
    5. Set-Cookie로 JSESSIONID를 새로 받는다(관찰한 실패 응답에는 쿠키가 없었다). 쿠키를 지우는 Set-Cookie
       (빈 값·deleteMe·Max-Age<=0·지난 Expires)는 해당하지 않는다.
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


# 로그인 뒤 화면 머리글의 이름(2026-12-03 확인): <div class="profileBox"><span ... class="name ..."><i ...></i> 강태현</span>
_NAME_RE = re.compile(r'class="profileBox".*?<span[^>]*class="name\b[^"]*"[^>]*>(.*?)</span>', re.DOTALL)


def page_name(page: str) -> str | None:
    """사내 시스템 화면 HTML에서 로그인한 사람의 이름. 없으면 None."""
    m = _NAME_RE.search(page)
    name = html.unescape(re.sub(r"<[^>]+>", "", m[1])).strip() if m else ""
    return name[:100] or None


# 로그인 뒤 화면 HTML 주석의 로그인 정보(2026-12-03 확인): <!-- Login [seq=…, name=…, pwd=…, part=컨설팅팀, …,
# emp_position=강태현 수습사원] -->. 직급을 주는 API가 없어 여기서 part·emp_position만 읽는다(pwd 등은 읽지 않음).
# shortcut: 사내 시스템이 이 주석을 지우면 직급은 못 읽는다(로그인은 그대로), 그때는 직급을 주는 다른 곳을 찾는다.
_LOGIN_INFO_RE = re.compile(r"Login \[(.*?)\]", re.DOTALL)
_TITLE_FIELD_RE = re.compile(r"(?:^|,)\s*(part|emp_position)=([^,]*)")


def page_job(page: str, name: str | None) -> tuple[str | None, str | None]:
    """사내 시스템 화면 HTML에서 (팀명, 직급). 예: ("컨설팅팀", "수습사원"). 없는 값은 None."""
    m = _LOGIN_INFO_RE.search(page)
    if not m:
        return None, None
    fields = {k: html.unescape(v).strip() for k, v in _TITLE_FIELD_RE.findall(m[1])}
    fields = {k: v for k, v in fields.items() if v and v != "null"}
    position = fields.get("emp_position", "")
    if name and position.startswith(name):  # emp_position은 '이름 직급' 모양
        position = position[len(name):].strip()
    return (fields.get("part") or "")[:60] or None, position[:60] or None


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

    async def authenticate(
        self, db: AsyncSession, email: str, password: str, client_ip: str = ""
    ) -> Identity | None:
        login = email.strip()
        company_id = self.company_id(login)
        candidate = normalize_email(login) if "@" in login else (
            company_email(company_id, self.email_domain) if company_id else None
        )
        local = candidate is not None and candidate in self.local_login_emails
        # 같은 계정은 입력 모양과 상관없이 한 몫으로 센다: 테스트 계정은 정규화한 이메일, 사내 계정은 소문자 아이디.
        key = candidate if local else (normalize_company_id(company_id) if company_id else normalize_email(login))
        at = self.throttle.reserve(key, client_ip)  # 확인 전에 시도를 미리 적는다(한도를 넘으면 429)
        try:
            identity = await self._authenticate(db, company_id, candidate if local else None, password)
        except BaseException:
            # 확인하지 못한 시도(사내 서버 장애·시간 초과·빈자리 없음 등)는 아이디 한도에서 빼고 IP 한도에는 남긴다.
            self.throttle.release_id(key, at)
            raise
        if identity is not None:
            self.throttle.succeeded(key, client_ip, at)
        return identity

    async def _authenticate(
        self, db: AsyncSession, company_id: str | None, local_email: str | None, password: str
    ) -> Identity | None:
        if not password or len(password) > MAX_PASSWORD_LENGTH:
            return None
        if local_email is not None:
            # 허용된 테스트 계정만 로컬 비밀번호로 확인한다(사내 서버에 보내지 않음).
            return await self._local.authenticate(db, local_email, password)
        if company_id is None:
            return None
        # 사내 서버를 기다리는 동안 DB 연결을 쥐고 있지 않게 요청의 트랜잭션을 끝낸다(이후 조회는 새로 연결).
        if db.in_transaction():
            await db.rollback()
        ok, name, department, job_title = await self._check_company_login(company_id, password)
        if not ok:
            return None
        # 이름은 사내 시스템 머리글의 이름, 읽지 못하면 아이디(사용자가 설정에서 바꿀 수 있다).
        return Identity(
            email=company_email(company_id, self.email_domain),
            name=name or company_id,
            external_id=normalize_company_id(company_id),
            department=department,
            job_title=job_title,
        )

    async def _check_company_login(
        self, company_id: str, password: str
    ) -> tuple[bool, str | None, str | None, str | None]:
        """(성공 여부, 이름, 팀명, 직급). 이름·팀명·직급은 사내 시스템 첫 화면에서 읽고, 못 읽으면 None."""
        form = {"loginRedirect": "", "id": company_id, "password": password}
        async with httpx.AsyncClient(
            timeout=self.timeout,
            follow_redirects=False,
            trust_env=False,
            transport=self._transport,
        ) as client:  # 로그인으로 받은 세션 쿠키를 이름 읽기에 그대로 쓴다
            try:
                async with asyncio.timeout(self.total_timeout):
                    async with self._slots:  # 동시 요청 상한. 빈 자리를 기다리는 시간도 전체 시간에 들어간다
                        response = await client.post(self.login_url, data=form)
            except (httpx.HTTPError, TimeoutError) as exc:
                # 예외 문자열에는 요청 정보가 섞일 수 있어 종류만 남긴다.
                logger.warning("사내 로그인 서버 요청 실패: %s", type(exc).__name__)
                raise ServiceUnavailableError(UNREACHABLE_MESSAGE) from None
            if login_succeeded(response, self.login_url):
                return True, *await self._read_profile(client, response)
        if login_rejected(response, self.login_url):
            return False, None, None, None
        # 알아보지 못한 응답(5xx, 403·404·429, 2xx, 다른 출처, 쿠키 없는 성공 모양 등)은 틀림이 아니라 서버 문제로 본다.
        location = _location(response)
        logger.warning(
            "사내 로그인 서버가 예상하지 못한 응답을 보냄: status=%s path=%s",
            response.status_code,
            (location.path if location else "") or "-",
        )
        raise ServiceUnavailableError(UNREACHABLE_MESSAGE)

    async def _read_profile(
        self, client: httpx.AsyncClient, response: httpx.Response
    ) -> tuple[str | None, str | None, str | None]:
        """로그인 성공 뒤 같은 세션으로 첫 화면을 읽어 (이름, 팀명, 직급)을 꺼낸다. 못 읽으면 None(로그인은 그대로 성공)."""
        location = _location(response)
        if location is None:
            return None, None, None
        try:
            async with asyncio.timeout(self.timeout):
                page = await client.get(str(httpx.URL(self.login_url).join(location.geturl())), follow_redirects=True)
        except (httpx.HTTPError, TimeoutError) as exc:
            logger.warning("사내 시스템 이름 읽기 실패: %s", type(exc).__name__)
            return None, None, None
        if page.status_code != 200 or not _same_origin(urlsplit(str(page.url)), self.login_url):
            return None, None, None
        name = page_name(page.text)
        return name, *page_job(page.text, name)
