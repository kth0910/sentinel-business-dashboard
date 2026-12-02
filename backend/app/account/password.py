"""비밀번호 바꾸기(원본 handlers.ts changePassword, 규칙은 policy.ts passwordProblem)와 계정 보안 정보(getAccountSecurity).

로그인은 사내 로그인이 기본이고, 로컬 비밀번호는 테스트 계정(`LOCAL_LOGIN_EMAILS`)만 쓴다(스펙 0.3). 그래서 비밀번호는
"지금 쓰는 인증 공급자에서 로컬 비밀번호로 실제로 로그인하는 계정"만 바꿀 수 있다. 비밀번호가 없는 계정(사내 계정)이
새로 만드는 것도 막는다(원본은 허용) — 사내 계정에 로컬 비밀번호가 생기면 로그인 수단이 둘이 된다.
바꾸면 지금 세션만 남기고 다른 세션을 모두 끝낸다(원본은 그대로 둠).
"""
from typing import Any

from sqlalchemy import delete

from app.account.common import PerUserLimit, login_user
from app.account.sessions import token_hash
from app.auth.models import AuthSession, User
from app.auth.passwords import hash_password, verify_password
from app.auth.providers import AuthProvider
from app.realtime.endpoint import hub
from app.rpc.errors import UnauthorizedError, ValidationError
from app.rpc.registry import RpcContext, rpc

MAX_PASSWORD_LENGTH = 256
COMPANY_PASSWORD = "사내 계정의 비밀번호는 사내 시스템에서 바꿉니다."
WRONG_CURRENT = "현재 비밀번호가 올바르지 않습니다."
TOO_MANY = "비밀번호 확인 시도가 너무 많습니다. 잠시 뒤에 다시 시도해 주세요."

# 원본 hit(`pw-check:user:${uid}`, 10, 15분)
PASSWORD_CHECKS = PerUserLimit(10, 15 * 60)


def password_login_enabled(user: User, provider: AuthProvider) -> bool:
    """이 계정이 지금 인증 공급자에서 로컬 비밀번호로 로그인하나."""
    if not user.password_hash:
        return False
    if provider.name == "local":
        return True
    # 사내 로그인 공급자: 허용한 테스트 계정만 로컬 비밀번호로 확인한다
    allowed = getattr(provider, "local_login_emails", frozenset())
    return user.email.lower() in allowed


def password_problem(pw: str) -> str | None:
    """원본 passwordProblem과 같은 규칙(문구는 한국어)."""
    if len(pw) < 8:
        return "비밀번호를 더 길게 정하세요."
    if len(pw) > MAX_PASSWORD_LENGTH:
        return "비밀번호가 너무 깁니다."
    if len(set(pw)) < 4:
        return "서로 다른 글자를 4개 이상 쓰세요."
    if len(pw) < 15 and not (any(c.isalpha() for c in pw) and any(c.isdigit() for c in pw)):
        return "15자보다 짧은 비밀번호에는 글자와 숫자를 모두 넣으세요."
    return None


@rpc("getAccountSecurity")
async def get_account_security(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    user = await login_user(ctx)
    return {
        # 화면은 이 값이 거짓이면 비밀번호 버튼 대신 사내 계정 안내를 보인다
        "hasPassword": password_login_enabled(user, ctx.auth_provider),
        # 2단계 인증과 보조 이메일은 만들지 않는다(원본 상한값: 인증 앱 2개, 이메일 5개)
        "mfa": {"enabled": False, "factors": [], "backupCodesRemaining": 0, "maxAuthenticators": 2},
        "emails": [{"email": user.email.lower(), "primary": True}],
        "maxEmails": 5,
    }


@rpc("changePassword")
async def change_password(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    user = await login_user(ctx)
    if not password_login_enabled(user, ctx.auth_provider):
        raise ValidationError(COMPANY_PASSWORD)
    new = body.get("password")
    new = new if isinstance(new, str) else ""
    problem = password_problem(new)
    if problem:
        raise ValidationError(problem)
    # 지금 비밀번호가 있어야 바꾼다(훔친 세션으로 주인을 쫓아내지 못하게)
    PASSWORD_CHECKS.hit(user.id, TOO_MANY)
    current = body.get("currentPassword")
    if not isinstance(current, str) or not current or len(current) > MAX_PASSWORD_LENGTH \
            or not verify_password(user.password_hash or "", current):
        raise UnauthorizedError(WRONG_CURRENT)
    user.password_hash = hash_password(new)
    await ctx.db.execute(
        delete(AuthSession).where(AuthSession.user_id == user.id, AuthSession.token_hash != token_hash(ctx.token))
    )
    await ctx.db.commit()
    hub.end_sessions(user.id, keep=token_hash(ctx.token))
    return {}
