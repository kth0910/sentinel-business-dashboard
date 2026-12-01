import re
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import User
from app.auth.passwords import hash_password

if TYPE_CHECKING:
    from app.auth.providers import Identity

# 사내 로그인 계정의 출처 이름(users.auth_source). 계정은 (COMPANY_SOURCE, 사내 아이디 소문자)로 구분한다.
COMPANY_SOURCE = "company"
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
# 사내 아이디로 받는 글자(공백·@ 같은 글자는 받지 않는다)
COMPANY_ID_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")


def normalize_email(email: str) -> str:
    return email.strip().lower()


def normalize_company_id(company_id: str) -> str:
    return company_id.strip().lower()


def company_email(company_id: str, domain: str) -> str:
    """사내 아이디의 이메일: `<아이디 소문자>@<회사 도메인>`(사용자가 정하거나 바꾸지 않는다)."""
    return f"{normalize_company_id(company_id)}@{domain.strip().lstrip('@').lower()}"


async def find_user_by_email(db: AsyncSession, email: str | None) -> User | None:
    email = normalize_email(email or "")
    if not email:
        return None
    return await db.scalar(select(User).where(User.email == email))


async def find_company_user(db: AsyncSession, company_id: str) -> User | None:
    """사내 아이디로 연결된 계정(대소문자 무시)."""
    key = normalize_company_id(company_id)
    if not key:
        return None
    return await db.scalar(select(User).where(User.auth_source == COMPANY_SOURCE, User.external_id == key))


def login_to_email(login: str, domain: str) -> str:
    """초대 입력 한 항목을 찾을 이메일로: `@`가 있으면 그 이메일, 없으면 `<아이디>@<회사 도메인>`."""
    login = login.strip()
    return normalize_email(login) if "@" in login else company_email(login, domain)


async def find_user_by_login(db: AsyncSession, login: str, domain: str) -> User | None:
    """`@`가 있으면 이메일, 없으면 사내 아이디(= `<아이디>@<회사 도메인>` 이메일)로 찾는다."""
    if not login.strip():
        return None
    return await find_user_by_email(db, login_to_email(login, domain))


async def create_user(
    db: AsyncSession,
    email: str,
    name: str,
    password: str | None,
    is_admin: bool = False,
    auth_source: str = "local",
    external_id: str | None = None,
) -> User:
    email = normalize_email(email)
    if await find_user_by_email(db, email) is not None:
        raise ValueError("이미 등록된 이메일입니다.")
    user = User(
        email=email,
        name=name,
        password_hash=hash_password(password) if password is not None else None,
        auth_source=auth_source,
        external_id=external_id,
        is_admin=is_admin,
    )
    db.add(user)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise ValueError("이미 등록된 이메일입니다.") from None
    return user


async def provision_external_user(
    db: AsyncSession, identity: "Identity", source: str, link_existing: bool = False
) -> User:
    """외부 인증으로 확인된 사람의 계정. (출처, external_id)로 먼저 찾고, 없으면 이메일로 찾고, 그래도 없으면 만든다.

    link_existing=False(일반 공급자): 이메일이 같아도 출처가 다른 계정과는 합치지 않는다.
    link_existing=True(사내 로그인): 이메일 `<아이디>@<회사 도메인>`이 같은 기존 계정(관리자가 발급한 로컬 계정 등)을
    이 사내 아이디에 연결해 같은 users.id로 쓴다(출처를 company로, external_id를 아이디로). 그 계정이 이미 다른 사내
    아이디에 연결돼 있으면 거절한다.
    """
    if identity.external_id is not None:
        user = await db.scalar(
            select(User).where(User.auth_source == source, User.external_id == identity.external_id)
        )
        if user is not None:
            if link_existing and identity.email and user.email != normalize_email(identity.email):
                # 회사 도메인 설정이 바뀐 경우 등: 비어 있는 주소면 맞춰 둔다(다른 계정이 쓰면 그대로 둔다)
                if await find_user_by_email(db, identity.email) is None:
                    user.email = normalize_email(identity.email)
                    await db.commit()
            return user
    user = await find_user_by_email(db, identity.email)
    if user is not None:
        if user.auth_source != source:
            if not link_existing:
                # 다른 출처 계정(로컬·샘플 관리자 등)과는 이메일이 같아도 합치지 않는다.
                raise ValueError("이미 다른 방식으로 등록된 이메일입니다.")
            if user.external_id is not None and user.external_id != identity.external_id:
                raise ValueError("이미 다른 아이디에 연결된 계정입니다.")
            user.auth_source = source
            user.external_id = identity.external_id
            await db.commit()
            return user
        if user.external_id is not None and user.external_id != identity.external_id:
            raise ValueError("이미 다른 아이디에 연결된 계정입니다.")
        if user.external_id is None and identity.external_id is not None:
            user.external_id = identity.external_id
            await db.commit()
        return user
    return await create_user(
        db, identity.email or "", identity.name, None, auth_source=source, external_id=identity.external_id
    )
