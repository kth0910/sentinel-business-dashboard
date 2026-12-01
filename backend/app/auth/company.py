"""사내 업무관리시스템 로그인으로 사람을 확인하는 인증 공급자.

사내 시스템(`COMPANY_LOGIN_URL`, 기본 work.coolcheck.co.kr/sentimgr/login)에 로그인 폼과 같은 값
(loginRedirect, id, password)을 보내고, 응답으로 성공 여부만 판단한다. 비밀번호는 저장하거나 기록하지 않는다.

계정은 `<사내 아이디>@<COMPANY_EMAIL_DOMAIN>` 이메일로 찾는다. `LOCAL_LOGIN_EMAILS`에 있는 테스트 계정만
사내 시스템 대신 로컬 비밀번호로 확인한다.
"""

import logging
import re
from urllib.parse import parse_qs, urlsplit

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.providers import Identity, LocalPasswordProvider
from app.auth.users import normalize_email
from app.config import Settings
from app.rpc.errors import ServiceUnavailableError

logger = logging.getLogger(__name__)

COMPANY_SOURCE = "company"
UNREACHABLE_MESSAGE = "사내 로그인 서버에 연결할 수 없습니다. 잠시 뒤에 다시 시도해 주세요."

# 사내 아이디로 받는 글자. 이메일 앞부분이 되므로 공백·@ 같은 글자는 받지 않는다.
_COMPANY_ID_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")
_MAX_PASSWORD_LENGTH = 256

# 실패 응답 표시 (2026-12-01 가짜 아이디로 확인한 실패 응답:
#   302, Location: /sentimgr/login.do?error=44&loginRedirect=/sentimgr/login, Set-Cookie 없음, 본문 없음)
_FAILURE_PATH_SUFFIXES = ("/login.do", "/login")
_FAILURE_QUERY_KEYS = ("error",)


def login_succeeded(response: httpx.Response) -> bool:
    """사내 로그인 응답이 성공인지 판단한다. 판단 규칙은 이 함수 한 곳에만 둔다.

    확인됨: 실패하면 302로 `login.do?error=44...`(로그인 화면)로 돌려보낸다.
    가정함: 성공하면 302로 로그인 화면이 아닌 곳(loginRedirect 또는 기본 첫 화면)으로 보낸다.
    리다이렉트가 아닌 응답(200 등)은 모르는 모양이므로 실패로 본다.
    """
    if not response.is_redirect:
        return False
    location = urlsplit(response.headers.get("location", ""))
    if any(key in parse_qs(location.query) for key in _FAILURE_QUERY_KEYS):
        return False
    path = location.path.split(";", 1)[0].rstrip("/").lower()
    if path.endswith(_FAILURE_PATH_SUFFIXES):
        return False
    return True


class CompanyLoginProvider:
    name = COMPANY_SOURCE
    allows_provisioning = True
    links_existing_accounts = True

    def __init__(
        self,
        login_url: str,
        email_domain: str | None,
        local_login_emails: frozenset[str],
        timeout: float = 5.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        domain = (email_domain or "").strip().lstrip("@").lower()
        if not domain:
            raise ValueError("AUTH_PROVIDER=company 에는 COMPANY_EMAIL_DOMAIN 설정이 필요합니다.")
        self.login_url = login_url
        self.email_domain = domain
        self.local_login_emails = frozenset(normalize_email(e) for e in local_login_emails)
        self.timeout = timeout
        self._transport = transport  # 테스트에서 사내 서버 대신 가짜 응답을 끼우는 자리
        self._local = LocalPasswordProvider()

    @classmethod
    def from_settings(cls, settings: Settings) -> "CompanyLoginProvider":
        return cls(
            login_url=settings.company_login_url,
            email_domain=settings.company_email_domain,
            local_login_emails=settings.local_login_email_set(),
            timeout=settings.company_login_timeout,
        )

    def company_id(self, login: str) -> str | None:
        """입력값(`name` 또는 `name@<회사 도메인>`)에서 사내 아이디를 꺼낸다. 받을 수 없는 입력이면 None."""
        login = login.strip()
        if "@" in login:
            local_part, _, domain = login.rpartition("@")
            if domain.lower() != self.email_domain:
                return None
            login = local_part
        return login if _COMPANY_ID_RE.fullmatch(login) else None

    async def authenticate(self, db: AsyncSession, email: str, password: str) -> Identity | None:
        login = email.strip()
        company_id = self.company_id(login)
        candidate = normalize_email(login) if "@" in login else (
            f"{company_id.lower()}@{self.email_domain}" if company_id else None
        )
        if candidate is not None and candidate in self.local_login_emails:
            return await self._local.authenticate(db, candidate, password)
        if company_id is None or not password or len(password) > _MAX_PASSWORD_LENGTH:
            return None
        if not await self._check_company_login(company_id, password):
            return None
        key = company_id.lower()
        return Identity(email=f"{key}@{self.email_domain}", name=company_id, external_id=key)

    async def _check_company_login(self, company_id: str, password: str) -> bool:
        form = {"loginRedirect": "", "id": company_id, "password": password}
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout, follow_redirects=False, transport=self._transport
            ) as client:
                response = await client.post(self.login_url, data=form)
        except httpx.HTTPError as exc:
            # 예외 문자열에는 요청 정보가 섞일 수 있어 종류만 남긴다.
            logger.warning("사내 로그인 서버 요청 실패: %s", type(exc).__name__)
            raise ServiceUnavailableError(UNREACHABLE_MESSAGE) from None
        if response.status_code >= 500:
            logger.warning("사내 로그인 서버 오류 응답: %s", response.status_code)
            raise ServiceUnavailableError(UNREACHABLE_MESSAGE)
        if not response.is_redirect:
            logger.warning("사내 로그인 서버가 예상하지 못한 응답을 보냄: %s", response.status_code)
        return login_succeeded(response)
