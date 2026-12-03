from dataclasses import dataclass
from typing import Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.passwords import hash_password, verify_password
from app.auth.users import find_user_by_email
from app.config import Settings

# 없는 계정에도 같은 시간이 걸리게 하는 더미 해시(계정 존재 여부가 응답 시간으로 드러나지 않게)
_DUMMY_HASH = hash_password("dummy-password-for-timing")


@dataclass(frozen=True)
class Identity:
    # 계정 이메일(사내 로그인은 `<아이디>@<회사 도메인>`). 없으면 None.
    email: str | None
    name: str
    external_id: str | None = None
    # 이미 있는 계정을 로컬 비밀번호로 확인했으면 그 계정 ID. 계정을 새로 만들거나 연결하지 않고 그 계정으로 로그인한다.
    user_id: str | None = None
    # 사내 시스템이 알려 준 팀명(예: 컨설팅팀)과 직급(예: 수습사원). 모르면 None.
    department: str | None = None
    job_title: str | None = None


class AuthProvider(Protocol):
    name: str
    # True: 외부 인증에 성공하면 계정이 없을 때 새로 만든다.
    allows_provisioning: bool
    # True: 외부 인증 이메일과 같은 기존 계정이 다른 출처(로컬 등)여도 그 계정에 연결해 같은 users.id로 로그인한다.
    links_existing_accounts: bool

    async def authenticate(
        self, db: AsyncSession, email: str, password: str, client_ip: str = ""
    ) -> Identity | None: ...


class LocalPasswordProvider:
    name = "local"
    allows_provisioning = False
    links_existing_accounts = False

    async def authenticate(
        self, db: AsyncSession, email: str, password: str, client_ip: str = ""
    ) -> Identity | None:
        user = await find_user_by_email(db, email)
        if user is None or user.password_hash is None:
            verify_password(_DUMMY_HASH, password)
            return None
        if not verify_password(user.password_hash, password):
            return None
        return Identity(email=user.email, name=user.name, external_id=user.external_id, user_id=user.id)


def get_auth_provider(settings: Settings) -> AuthProvider:
    if settings.auth_provider == "local":
        return LocalPasswordProvider()
    if settings.auth_provider == "company":
        from app.auth.company import CompanyLoginProvider

        return CompanyLoginProvider.from_settings(settings)
    raise ValueError(f"지원하지 않는 인증 공급자: {settings.auth_provider}")
