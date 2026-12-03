import re
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import User
from app.auth.passwords import hash_password
from app.records.seed import ensure_user_records
from app.records.serverwrite import ServerWrite
from app.records.store import get_record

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


async def _commit(db: AsyncSession) -> bool:
    """커밋하고, 고유 제약에 걸리면(동시 로그인 등) 롤백한 뒤 False."""
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        return False
    return True


async def _by_external_id(db: AsyncSession, source: str, external_id: str | None) -> User | None:
    if external_id is None:
        return None
    return await db.scalar(select(User).where(User.auth_source == source, User.external_id == external_id))


async def provision_external_user(
    db: AsyncSession,
    identity: "Identity",
    source: str,
    link_existing: bool = False,
    keep_password_emails: frozenset[str] = frozenset(),
) -> User:
    """외부 인증으로 확인된 사람의 계정. (출처, external_id)로 먼저 찾고, 없으면 이메일로 찾고, 그래도 없으면 만든다.

    link_existing=False(일반 공급자): 이메일이 같아도 출처가 다른 계정과는 합치지 않는다.
    link_existing=True(사내 로그인): 이메일 `<아이디>@<회사 도메인>`이 같은 기존 계정(관리자가 발급한 로컬 계정 등)을
    이 사내 아이디에 연결해 같은 users.id로 쓴다(출처를 company로, external_id를 아이디로). 그 계정이 이미 다른 사내
    아이디에 연결돼 있으면 거절한다. 연결하면 로컬 비밀번호를 지우고 기존 세션을 모두 끝낸다
    (`keep_password_emails`에 있는 로컬 로그인용 테스트 계정은 그대로 둔다).
    고유 제약 충돌(동시 로그인 등)은 롤백하고 한 번 다시 찾는다. 그래도 없으면 ValueError.
    """
    user = await _by_external_id(db, source, identity.external_id)
    if user is not None:
        if link_existing and identity.email and user.email != normalize_email(identity.email):
            # 회사 도메인 설정이 바뀐 경우 등: 비어 있는 주소면 맞춰 둔다(다른 계정이 쓰면 그대로 둔다)
            if await find_user_by_email(db, identity.email) is None:
                user.email = normalize_email(identity.email)
                if not await _commit(db):
                    user = await _by_external_id(db, source, identity.external_id)
        if user is None:
            raise ValueError("계정을 찾을 수 없습니다.")
        return user
    user = await find_user_by_email(db, identity.email)
    if user is not None:
        if user.auth_source != source:
            if not link_existing:
                # 다른 출처 계정(로컬·샘플 관리자 등)과는 이메일이 같아도 합치지 않는다.
                raise ValueError("이미 다른 방식으로 등록된 이메일입니다.")
            if user.external_id is not None and user.external_id != identity.external_id:
                raise ValueError("이미 다른 아이디에 연결된 계정입니다.")
            if user.email not in keep_password_emails:
                # 이제 사내 로그인으로만 들어온다: 남은 로컬 비밀번호와 그 비밀번호로 연 세션을 없앤다.
                # (세션 삭제를 먼저 해야 아래 변경이 autoflush로 커밋 전에 나가지 않는다 — 충돌은 커밋에서 잡는다)
                from app.auth.sessions import delete_user_sessions

                await delete_user_sessions(db, user.id)
                user.password_hash = None
            user.auth_source = source
            user.external_id = identity.external_id
        elif user.external_id is not None and user.external_id != identity.external_id:
            raise ValueError("이미 다른 아이디에 연결된 계정입니다.")
        elif user.external_id is None and identity.external_id is not None:
            user.external_id = identity.external_id
        else:
            return user
        if await _commit(db):
            return user
    else:
        try:
            return await create_user(
                db, identity.email or "", identity.name, None, auth_source=source, external_id=identity.external_id
            )
        except ValueError:
            pass
    # 동시에 같은 계정을 만들거나 연결한 요청이 먼저 끝났다: 한 번 다시 찾는다.
    user = await _by_external_id(db, source, identity.external_id)
    if user is None:
        raise ValueError("이미 등록된 계정입니다.")
    return user


async def fill_company_name(db: AsyncSession, user: User, name: str) -> None:
    """사내 계정의 표시 이름이 아직 아이디 그대로면 사내 시스템에서 읽은 이름으로 바꾼다(사용자가 바꾼 이름은 그대로)."""
    if user.auth_source != COMPANY_SOURCE or not user.external_id or not name or name.lower() == user.external_id.lower():
        return
    lit = await get_record(db, "lit_user", user.id)
    if str((lit or {}).get("name") or user.name).lower() != user.external_id.lower():
        return
    user.name = name
    if lit is None:
        await db.commit()  # lit_user는 아직 없다: 나중에 users.name으로 만들어진다
        return
    async with ServerWrite(db) as w:  # 다른 멤버 화면에도 바뀐 이름이 바로 보이게 방송한다
        await w.save("lit_user", {**lit, "name": name, "given_name": name})


async def fill_company_job(db: AsyncSession, user: User, department: str | None, job_title: str | None) -> None:
    """사내 계정의 팀명·직급을 user_settings.settings의 department·job_title에 따로 저장한다.
    화면에서 고치는 곳이 없어 로그인 때마다 사내 시스템 값으로 덮어쓴다. 못 읽은 값(None)은 있던 값을 그대로 둔다."""
    found = {k: v for k, v in (("department", department), ("job_title", job_title)) if v}
    if user.auth_source != COMPANY_SOURCE or not found:
        return
    async with ServerWrite(db) as w:
        await ensure_user_records(w.db, user)  # 첫 로그인이면 기본 설정과 함께 만든다
        rec = await w.get("user_settings", user.id) or {"id": user.id}
        prefs = rec.get("settings") if isinstance(rec.get("settings"), dict) else {}
        if any(prefs.get(k) != v for k, v in found.items()):
            await w.save("user_settings", {**rec, "settings": {**prefs, **found}})
