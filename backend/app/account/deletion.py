"""워크스페이스 삭제(원본 workspace.ts deleteWorkspace)와 계정 삭제(원본 account.ts getAccountDeletionPreview·deleteAccount).

원본과 다른 점(계획 문서의 결정): 워크스페이스 삭제는 데이터를 영구히 지우고(app.account.purge), 서버 설정의
기본 워크스페이스(`DEFAULT_SPACE_ID`)는 지우지 않는다.

사용자 결정(2026-12-03): 계정이 사내 계정과 연동되므로 워크스페이스 삭제·계정 삭제는 막는다(`DELETION_ENABLED`).
삭제 경로는 나중에 다시 열 수 있게 남겨 두고 테스트는 이 값을 켜서 돌린다.
"""
from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.account.common import ConflictError, login_user, require_user
from app.account.password import password_login_enabled
from app.account.purge import purge_space, purge_user_records
from app.auth.models import AuthSession, User
from app.auth.sessions import clear_session_cookie
from app.config import get_settings
from app.files.purge import remove_disk_files
from app.members.common import detach_member, role_of
from app.realtime.endpoint import hub
from app.records.permissions import is_space_member
from app.records.serverwrite import ServerWrite
from app.records.store import now_ms, records
from app.rpc.errors import NotFoundError, PermissionDenied, ValidationError
from app.rpc.registry import RpcContext, rpc

SPACE_NOT_FOUND = "워크스페이스를 찾을 수 없습니다."
OWNERS_ONLY = "워크스페이스 소유자만 워크스페이스를 지울 수 있습니다."
NAME_MISMATCH = "워크스페이스 이름이 일치하지 않습니다."
DEFAULT_SPACE = "기본 워크스페이스는 지울 수 없습니다. 서버 설정 DEFAULT_SPACE_ID를 먼저 바꾸세요."
TYPE_EMAIL = "확인하려면 이메일 주소를 입력하세요."
UNCONFIRMED = "계정과 함께 삭제되는 워크스페이스를 확인하세요: "
DEFAULT_SPACE_WITH_ACCOUNT = (
    "기본 워크스페이스 “{name}”은(는) 계정과 함께 지울 수 없습니다. 다른 멤버를 소유자로 지정한 뒤 다시 시도하세요."
)
DELETED_USER_NAME = "삭제된 사용자"
DELETION_ENABLED = False
DELETION_DISABLED = "사내 계정과 연동되어 있어 워크스페이스와 계정은 삭제할 수 없습니다. 관리자에게 문의하세요."


def _require_deletion_enabled() -> None:
    if not DELETION_ENABLED:
        raise PermissionDenied(DELETION_DISABLED)


def is_default_space(space_id: str) -> bool:
    return bool(get_settings().default_space_id) and space_id == get_settings().default_space_id


async def delete_space(w: ServerWrite, space: dict) -> list[str]:
    """멤버를 모두 떼어 내고(원본 deleteWorkspace) 그 공간의 줄을 지운다. 디스크에서 지울 파일 ID를 돌려준다."""
    current = space
    members = [
        p["user_id"] for p in space.get("permissions") or []
        if isinstance(p, dict) and p.get("type") == "user_permission" and p.get("user_id")
    ]
    for uid in members:
        current = await detach_member(w, current, uid)
    return await purge_space(w.db, space["id"])


@rpc("deleteWorkspace")
async def delete_workspace(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    _require_deletion_enabled()
    space_id = body.get("spaceId")
    confirm = body.get("confirmName")
    async with ServerWrite(ctx.db) as w:
        space = await w.get("space", space_id) if isinstance(space_id, str) and space_id else None
        if space is None:
            raise NotFoundError(SPACE_NOT_FOUND)
        if role_of(space, uid) != "owner":
            raise PermissionDenied(OWNERS_ONLY)
        if is_default_space(space["id"]):
            raise ValidationError(DEFAULT_SPACE)
        # 원본처럼 서버도 이름을 확인한다(앞뒤 공백 무시)
        if not isinstance(confirm, str) or confirm.strip() != str(space.get("name") or "").strip():
            raise ValidationError(NAME_MISMATCH)
        removed = await delete_space(w, space)
    remove_disk_files(removed)
    return {}


# ---------- 계정 삭제 ----------

@dataclass
class Impact:
    to_delete: list[tuple[dict, int]]  # (공간, 나 말고 멤버 수)
    to_leave: list[dict]


async def deletion_impact(db: AsyncSession, user_id: str) -> Impact:
    """원본 deletionImpact: 내가 멤버인 워크스페이스 중 혼자이거나 유일한 소유자인 곳은 계정과 함께 지우고, 나머지는 나간다.
    원본은 user_root.space_views에서 찾지만, space_view가 어긋나도 권한이 남지 않게 공간 권한 목록에서 찾는다."""
    rows = (await db.execute(
        select(records.c.data)
        .where(records.c.tbl == "space", records.c.data["permissions"].contains([{"user_id": user_id}]))
        .order_by(records.c.id)
    )).scalars().all()
    impact = Impact([], [])
    for space in rows:
        if not is_space_member(space, user_id):
            continue
        members = [
            p for p in space.get("permissions") or []
            if isinstance(p, dict) and p.get("type") == "user_permission" and p.get("user_id") and p.get("role") != "none"
        ]
        others = {p["user_id"] for p in members} - {user_id}
        owners = {p["user_id"] for p in members if p.get("role") == "owner"}
        if not others or owners == {user_id}:
            impact.to_delete.append((space, len(others)))
        else:
            impact.to_leave.append(space)
    return impact


def _pick(space: dict) -> dict:
    return {"id": space["id"], "name": space.get("name") or "", "icon": space.get("icon") or ""}


@rpc("getAccountDeletionPreview")
async def get_account_deletion_preview(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    user = await login_user(ctx)
    impact = await deletion_impact(ctx.db, user.id)
    return {
        "toDelete": [{**_pick(s), "otherMembers": n} for s, n in impact.to_delete],
        "toLeave": [_pick(s) for s in impact.to_leave],
        "affectedMembers": sum(n for _, n in impact.to_delete),
        # 2단계 인증·패스키는 만들지 않는다
        "mfa": False,
        "hasPassword": password_login_enabled(user, ctx.auth_provider),
        "factors": [],
    }


@rpc("deleteAccount")
async def delete_account(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """원본 deleteAccount. 다른 점: users 줄을 지운다(같은 사내 아이디로 다시 로그인하면 새 계정 ID). 계획 문서 결정 참고."""
    user = await login_user(ctx)
    _require_deletion_enabled()
    uid = user.id
    email = body.get("email")
    if not isinstance(email, str) or email.strip().lower() != user.email.lower():
        raise ValidationError(TYPE_EMAIL)
    raw = body.get("confirmWorkspaceIds")
    confirmed = {str(i) for i in raw[:1000]} if isinstance(raw, list) else set()
    removed: list[str] = []
    async with ServerWrite(ctx.db) as w:
        impact = await deletion_impact(w.db, uid)
        defaults = [s for s, _ in impact.to_delete if is_default_space(s["id"])]
        if defaults:
            raise ValidationError(DEFAULT_SPACE_WITH_ACCOUNT.format(name=defaults[0].get("name") or ""))
        unconfirmed = [s for s, n in impact.to_delete if n > 0 and s["id"] not in confirmed]
        if unconfirmed:
            raise ConflictError(UNCONFIRMED + ", ".join(f"“{s.get('name') or ''}”" for s in unconfirmed))
        for space, _ in impact.to_delete:
            removed += await delete_space(w, await w.get("space", space["id"]) or space)
        for space in impact.to_leave:
            await detach_member(w, await w.get("space", space["id"]) or space, uid)
        profile = await w.get("lit_user", uid)
        if profile:
            anon = {k: v for k, v in profile.items() if k != "profile_photo"}
            await w.save("lit_user", {
                **anon, "email": "", "name": DELETED_USER_NAME, "given_name": "", "family_name": "",
                "deleted_time": now_ms(),
            })
        # 익명화한 뒤에 부른다: 프로필 사진 등 계정 레코드의 파일 참조도 지운다
        removed += await purge_user_records(w.db, uid)
        await w.db.execute(delete(AuthSession).where(AuthSession.user_id == uid))
        await w.db.execute(delete(User).where(User.id == uid))
    remove_disk_files(removed)
    hub.end_sessions(uid)
    ctx.cookies.append(clear_session_cookie(ctx.secure))
    return {"deletedWorkspaces": len(impact.to_delete)}
