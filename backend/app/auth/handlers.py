from typing import Any

from sqlalchemy import select

from app.auth.models import User
from app.auth.sessions import clear_session_cookie, create_session, destroy_session, session_cookie
from app.auth.users import fill_company_job, fill_company_name, find_user_by_email, normalize_email, provision_external_user
from app.config import get_settings
from app.members.workspace import join_default_space
from app.rpc.errors import UnauthorizedError
from app.rpc.registry import RpcContext, rpc

SIGN_IN_FAILED = "아이디 또는 비밀번호가 올바르지 않습니다."
MAX_LOGIN_LENGTH = 254
MAX_PASSWORD_LENGTH = 256


def _text(body: dict[str, Any], key: str) -> str:
    value = body.get(key)
    return value if isinstance(value, str) else ""


@rpc("checkSignInMethods")
async def check_sign_in_methods(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    email = normalize_email(_text(body, "email"))
    if ctx.auth_provider.allows_provisioning:
        has_account = True
    else:
        has_account = bool(email) and await find_user_by_email(ctx.db, email) is not None
    return {"hasAccount": has_account, "passwordSignIn": has_account, "mustReverify": False}


@rpc("signInWithEmail")
async def sign_in_with_email(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    # 화면은 "email" 칸에 이메일 또는 사내 아이디를 보낸다. 사내 아이디는 대소문자를 그대로 넘기도록 소문자로 바꾸지 않는다
    # (로컬 계정 조회는 find_user_by_email이 따로 정규화한다).
    login = _text(body, "email").strip()
    password = body.get("password")
    # 길이 상한: 아이디·이메일 254자, 비밀번호 256자(시도 제한 기록과 argon2 계산이 커지지 않게)
    if (
        not login or len(login) > MAX_LOGIN_LENGTH
        or not isinstance(password, str) or not password or len(password) > MAX_PASSWORD_LENGTH
    ):
        raise UnauthorizedError(SIGN_IN_FAILED)

    provider = ctx.auth_provider
    identity = await provider.authenticate(ctx.db, login, password, client_ip=ctx.ip)
    if identity is None:
        raise UnauthorizedError(SIGN_IN_FAILED)

    is_new = False
    if identity.user_id is not None:  # 로컬 비밀번호로 확인한 기존 계정
        user = await ctx.db.get(User, identity.user_id)
    elif provider.allows_provisioning:
        is_new = not await _user_exists(ctx, identity.email, provider.name, identity.external_id)
        try:
            user = await provision_external_user(
                ctx.db,
                identity,
                provider.name,
                link_existing=provider.links_existing_accounts,
                keep_password_emails=get_settings().local_login_email_set(),
            )
        except ValueError:
            raise UnauthorizedError(SIGN_IN_FAILED) from None
    else:
        user = await find_user_by_email(ctx.db, identity.email)
    if user is None:
        raise UnauthorizedError(SIGN_IN_FAILED)

    await fill_company_name(ctx.db, user, identity.name)
    await fill_company_job(ctx.db, user, identity.department, identity.job_title)
    user_id = user.id
    if is_new:
        await join_default_space(ctx.db, user)
    token = await create_session(ctx.db, user_id)
    ctx.cookies.append(session_cookie(token, ctx.secure))
    return {"userId": user_id, "isNewUser": is_new}


async def _user_exists(ctx: RpcContext, email: str | None, source: str, external_id: str | None) -> bool:
    if await find_user_by_email(ctx.db, email) is not None:
        return True
    if external_id is None:
        return False
    found = await ctx.db.scalar(
        select(User.id).where(User.auth_source == source, User.external_id == external_id)
    )
    return found is not None


@rpc("signOut")
async def sign_out(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    await destroy_session(ctx.db, ctx.token)
    ctx.cookies.append(clear_session_cookie(ctx.secure))
    return {}

