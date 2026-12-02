"""설정 › 계정 › 기기(원본 workspace.ts getMySessions·logoutOtherSessions·revokeSession).

세션 표는 토큰의 SHA-256만 저장한다. 화면에 주는 세션 ID는 원본처럼 토큰 SHA-256 앞 24자(= token_hash[:24])라
토큰도 해시 전체도 내보내지 않는다. 끝낸 세션의 열린 실시간 연결은 닫는다(원본 endUserSessions, 허브 end_sessions).
"""
import hashlib
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import delete, select

from app.account.common import require_user
from app.auth.models import AuthSession
from app.realtime.endpoint import hub
from app.rpc.errors import NotFoundError, ValidationError
from app.rpc.registry import RpcContext, rpc

SESSION_ID_LENGTH = 24
MAX_LISTED = 200
SESSION_NOT_FOUND = "세션을 찾을 수 없습니다."


def token_hash(token: str | None) -> str:
    return hashlib.sha256(token.encode()).hexdigest() if token else ""


def session_id(hash_: str) -> str:
    return hash_[:SESSION_ID_LENGTH]


def _ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


@rpc("getMySessions")
async def get_my_sessions(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    current = token_hash(ctx.token)
    rows = (await ctx.db.execute(
        select(AuthSession.token_hash, AuthSession.created_at)
        .where(AuthSession.user_id == uid, AuthSession.expires_at > datetime.now(timezone.utc))
        .order_by(AuthSession.created_at.desc())
        .limit(MAX_LISTED)
    )).all()
    return {
        "sessions": [
            {"id": session_id(r.token_hash), "createdTime": _ms(r.created_at), "current": r.token_hash == current}
            for r in rows
        ],
    }


@rpc("logoutOtherSessions")
async def logout_other_sessions(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """"모든 기기에서 로그아웃": 지금 세션만 남기고 그 사람의 세션을 모두 끝낸다."""
    uid = require_user(ctx)
    res = await ctx.db.execute(
        delete(AuthSession).where(AuthSession.user_id == uid, AuthSession.token_hash != token_hash(ctx.token))
    )
    await ctx.db.commit()
    hub.end_sessions(uid, keep=token_hash(ctx.token))
    return {"count": res.rowcount or 0}


@rpc("revokeSession")
async def revoke_session(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    sid = body.get("id")
    if not isinstance(sid, str) or len(sid) != SESSION_ID_LENGTH:
        raise NotFoundError(SESSION_NOT_FOUND)
    hashes = (await ctx.db.scalars(select(AuthSession.token_hash).where(AuthSession.user_id == uid))).all()
    target = next((h for h in hashes if session_id(h) == sid), None)
    if target is None:
        raise NotFoundError(SESSION_NOT_FOUND)
    if target == token_hash(ctx.token):
        raise ValidationError("지금 쓰는 세션은 로그아웃으로 끝내세요.")
    await ctx.db.execute(delete(AuthSession).where(AuthSession.token_hash == target, AuthSession.user_id == uid))
    await ctx.db.commit()
    hub.end_sessions(uid, only=target)
    return {}
