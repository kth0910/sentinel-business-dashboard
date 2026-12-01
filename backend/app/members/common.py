"""멤버 관리 RPC가 함께 쓰는 도우미(원본 litpage-ref apps/server/src/api/modules/workspace.ts 주변)."""
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import User
from app.auth.users import COMPANY_ID_RE, EMAIL_RE, login_to_email
from app.config import get_settings
from app.records.permissions import WORKSPACE_ROLES, is_space_admin, is_space_member
from app.records.seed import space_view_of
from app.records.serverwrite import ServerWrite
from app.records.store import get_record, records_in_space
from app.rpc.errors import NotFoundError, PermissionDenied, UnauthorizedError, ValidationError
from app.rpc.registry import RpcContext

NOT_REGISTERED = "등록되지 않은 아이디 또는 이메일입니다: "


def require_user(ctx: RpcContext) -> str:
    if not ctx.user_id:
        raise UnauthorizedError("로그인이 필요합니다.")
    return ctx.user_id


async def load_space(db: AsyncSession, space_id: Any) -> dict:
    space = await get_record(db, "space", space_id) if isinstance(space_id, str) and space_id else None
    if space is None:
        raise NotFoundError("워크스페이스를 찾을 수 없습니다.")
    return space


def _user_perms(space: dict) -> list[dict]:
    return [
        p for p in space.get("permissions") or []
        if isinstance(p, dict) and p.get("type") == "user_permission" and p.get("user_id")
    ]


def role_of(space: dict, user_id: str) -> str:
    for p in _user_perms(space):
        if p["user_id"] == user_id:
            return p.get("role") or "none"
    return "none"


def owners(space: dict) -> list[str]:
    return [p["user_id"] for p in _user_perms(space) if p.get("role") == "owner"]


def space_admins(space: dict) -> list[str]:
    """소유자와 멤버 관리자(멤버 추가 요청을 승인할 수 있는 사람)."""
    return [p["user_id"] for p in _user_perms(space) if p.get("role") in ("owner", "membership_admin")]


def member_ids(space: dict) -> list[str]:
    return [p["user_id"] for p in _user_perms(space) if p.get("role") != "none"]


def require_admin(space: dict, user_id: str) -> None:
    if not is_space_admin(space, user_id):
        raise PermissionDenied("워크스페이스 소유자와 멤버 관리자만 할 수 있습니다.")


def require_member(space: dict, user_id: str) -> None:
    if not is_space_member(space, user_id):
        raise PermissionDenied("이 워크스페이스의 멤버가 아닙니다.")


def check_role(role: Any) -> str:
    if role == "restricted_member":
        raise ValidationError("제한 멤버는 지원하지 않습니다.")
    if role not in WORKSPACE_ROLES:
        raise ValidationError("알 수 없는 역할입니다.")
    return role


def is_invitee(value: str) -> bool:
    """초대 입력 한 항목: `@`가 있으면 이메일, 없으면 사내 아이디 모양이어야 한다(소문자로 정규화한 값)."""
    if "@" in value:
        return len(value) <= 254 and bool(EMAIL_RE.match(value))
    return bool(COMPANY_ID_RE.fullmatch(value))


def parse_invitees(raw: Any, limit: int = 100) -> list[str]:
    """초대 입력(사내 아이디 또는 이메일 목록)을 소문자로 정리한다. 형식이 틀린 항목이 있으면 ValidationError."""
    if not isinstance(raw, list):
        return []
    result: list[str] = []
    seen: set[str] = set()
    for item in raw:
        value = str(item).strip().lower()
        if not value or value in seen:
            continue
        seen.add(value)
        result.append(value)
    result = result[:limit]
    for value in result:
        if not is_invitee(value):
            raise ValidationError(f"“{value}”은(는) 올바른 아이디나 이메일 주소가 아닙니다.")
    return result


async def users_by_invitee(db: AsyncSession, invitees: list[str]) -> list[User]:
    """각 항목을 `@`가 있으면 이메일, 없으면 사내 아이디(= `<아이디>@<회사 도메인>` 이메일)로 찾는다.

    하나라도 없으면 ValidationError(계정을 만들지 않는다). 같은 사람을 아이디와 이메일로 두 번 적었으면 한 번만 돌려준다.
    """
    if not invitees:
        return []
    domain = get_settings().company_email_domain
    emails = {v: login_to_email(v, domain) for v in invitees}
    rows = (await db.scalars(select(User).where(User.email.in_(set(emails.values()))))).all()
    by_email = {u.email.lower(): u for u in rows}
    missing = [v for v in invitees if emails[v] not in by_email]
    if missing:
        raise ValidationError(NOT_REGISTERED + ", ".join(missing))
    out: list[User] = []
    for v in invitees:
        user = by_email[emails[v]]
        if user not in out:
            out.append(user)
    return out


async def detach_member(w: ServerWrite, space: dict, user_id: str) -> dict:
    """사람을 워크스페이스에서 뺀다(원본 detachMember): 권한 제거, space_view 죽이기, user_root 정리, 팀 멤버십 제거."""
    current = await w.get("space", space["id"]) or space
    perms = [
        p for p in current.get("permissions") or []
        if not (p.get("type") == "user_permission" and p.get("user_id") == user_id)
    ]
    saved = await w.save("space", {**current, "permissions": perms})
    sv = await space_view_of(w.db, user_id, space["id"])
    if sv:
        await w.save("space_view", {**sv, "alive": False})
    root = await w.get("user_root", user_id)
    if root and sv:
        await w.save("user_root", {
            **root,
            "space_views": [i for i in root.get("space_views") or [] if i != sv["id"]],
            "left_spaces": [*(root.get("left_spaces") or []), space["id"]],
        })
    for team in await records_in_space(w.db, "team", space["id"]):
        team = await w.get("team", team["id"]) or team
        if any(m.get("user_id") == user_id for m in team.get("membership") or []):
            await w.save("team", {**team, "membership": [m for m in team["membership"] if m.get("user_id") != user_id]})
    return saved
