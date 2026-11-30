"""워크스페이스 초대 링크 RPC(원본 api/modules/workspace.ts resetInviteLink, setInviteLinkEnabled, joinSpaceByInviteLink).
링크로 들어온 사람은 기존 계정이며 editor로 추가된다. 계정은 새로 만들지 않는다."""
import re
import secrets
from typing import Any

from sqlalchemy import select

from app.auth.models import User
from app.members.common import load_space, require_admin, require_user
from app.records.permissions import is_space_member
from app.records.seed import add_member, ensure_user_records
from app.records.serverwrite import ServerWrite
from app.records.store import records
from app.rpc.errors import NotFoundError, PermissionDenied
from app.rpc.registry import RpcContext, rpc

INVITE_CODE_RE = re.compile(r"^[\w-]{10,64}$")
BAD_CODE = "초대 링크가 올바르지 않거나 재설정되었습니다."


def _new_code() -> str:
    return secrets.token_urlsafe(15)


@rpc("resetInviteLink")
async def reset_invite_link(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    async with ServerWrite(ctx.db) as w:
        space = await load_space(w.db, body.get("spaceId"))
        require_admin(space, uid)
        code = _new_code()
        await w.save("space", {**space, "invite_link_code": code})
    return {"code": code, "recordMap": await w.record_map(uid)}


@rpc("setInviteLinkEnabled")
async def set_invite_link_enabled(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    async with ServerWrite(ctx.db) as w:
        space = await load_space(w.db, body.get("spaceId"))
        require_admin(space, uid)
        settings = space.get("settings")
        settings = {**(settings if isinstance(settings, dict) else {}), "invite_link_enabled": bool(body.get("enabled"))}
        await w.save("space", {**space, "settings": settings, "invite_link_code": space.get("invite_link_code") or _new_code()})
    return {"recordMap": await w.record_map(uid)}


@rpc("joinSpaceByInviteLink")
async def join_space_by_invite_link(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    code = body.get("code")
    if not isinstance(code, str) or not INVITE_CODE_RE.match(code):
        raise NotFoundError(BAD_CODE)
    async with ServerWrite(ctx.db) as w:
        # 잠근 뒤에 찾아서, 그 사이에 재설정·꺼짐이 있었어도 최신 값으로 판단한다
        row = (await w.db.execute(
            select(records.c.data).where(records.c.tbl == "space", records.c.data["invite_link_code"].astext == code)
        )).scalars().first()
        if row is None:
            raise NotFoundError(BAD_CODE)
        space = row
        if (space.get("settings") or {}).get("invite_link_enabled") is False:
            raise PermissionDenied("초대 링크가 꺼져 있습니다. 워크스페이스 관리자에게 직접 추가를 요청하세요.")
        if not is_space_member(space, uid):
            if uid in ((space.get("settings") or {}).get("removed_user_ids") or []):
                raise PermissionDenied("워크스페이스에서 내보낸 계정은 초대 링크로 다시 참여할 수 없습니다. 워크스페이스 관리자에게 다시 추가를 요청하세요.")
            user = await w.db.get(User, uid)
            await ensure_user_records(w.db, user)
            await add_member(w, space["id"], uid, "editor")
    return {"spaceId": space["id"], "domain": space.get("domain")}
