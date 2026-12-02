"""게스트(멤버가 아닌데 페이지를 공유받은 사람) RPC(원본 api/modules/workspace.ts getWorkspaceGuests·removeGuest·
upgradeGuests, membership.ts getMembershipRequestState·requestWorkspaceMembership).

설정 › 사람 › 게스트에서 관리자가 게스트를 보고 빼거나 멤버로 올리고, 게스트는 배너에서 멤버가 되기를 요청한다.
요청은 `space.settings.member_requests`에 `self` 요청으로 쌓이고 승인은 기존 `resolveMemberRequest`가 한다.
"""
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import User
from app.members.common import load_space, require_admin, require_user, space_admins
from app.members.requests import _requests_of, _with_requests
from app.members.workspace import clear_removed
from app.notifications.notify import push_notification
from app.records.permissions import Lookup, effective_role, is_space_member
from app.records.recordmap import RecordMapBuilder
from app.records.seed import add_member, ensure_user_records
from app.records.serverwrite import ServerWrite
from app.records.store import get_record, new_id, now_ms, records
from app.rpc.errors import NotFoundError, PermissionDenied, ValidationError
from app.rpc.registry import RpcContext, rpc

MAX_MESSAGE = 500


def _guest_perms(perms: Any, space: dict) -> list[dict]:
    return [
        p for p in (perms if isinstance(perms, list) else [])
        if isinstance(p, dict) and p.get("type") == "user_permission" and p.get("user_id")
        and p.get("role") != "none" and not is_space_member(space, p["user_id"])
    ]


async def guest_pages(db: AsyncSession, space_id: str) -> dict[str, list[dict]]:
    """게스트마다 그 사람이 권한 항목으로 들어 있는 살아 있는 블록들."""
    space = await get_record(db, "space", space_id) or {"id": space_id}
    rows = (await db.execute(
        select(records.c.data).where(
            records.c.tbl == "block", records.c.space_id == space_id, records.c.alive.is_(True),
            records.c.data["permissions"].contains([{"type": "user_permission"}]),
        ).limit(5000)
    )).scalars()
    out: dict[str, list[dict]] = {}
    for b in rows:
        for p in _guest_perms(b.get("permissions"), space):
            blocks = out.setdefault(p["user_id"], [])
            if b not in blocks:
                blocks.append(b)
    return out


async def is_guest_of(db: AsyncSession, space: dict, user_id: str) -> bool:
    if is_space_member(space, user_id):
        return False
    rows = (await db.execute(
        select(records.c.data["permissions"]).where(
            records.c.tbl == "block", records.c.space_id == space["id"], records.c.alive.is_(True),
            records.c.data["permissions"].contains([{"type": "user_permission", "user_id": user_id}]),
        ).limit(5000)
    )).scalars()
    return any(p.get("user_id") == user_id for perms in rows for p in _guest_perms(perms, space))


async def _space_or_none(db: AsyncSession, space_id: Any) -> dict | None:
    return await get_record(db, "space", space_id) if isinstance(space_id, str) and space_id else None


@rpc("getWorkspaceGuests")
async def get_workspace_guests(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    space = await load_space(ctx.db, body.get("spaceId"))
    require_admin(space, uid)
    lookup = Lookup(ctx.db)
    rm = RecordMapBuilder(lookup, uid)
    guests = []
    for guest_id, blocks in (await guest_pages(ctx.db, space["id"])).items():
        page_ids = []
        for b in blocks:
            # 관리자가 열 수 없는 남의 개인 페이지는 사람만 보이고 페이지는 싣지 않는다
            if await effective_role(lookup, b["id"], uid) == "none":
                continue
            page_ids.append(b["id"])
            await rm.add("block", b)
        await rm.add("lit_user", await lookup.get("lit_user", guest_id), "reader")
        guests.append({"userId": guest_id, "pageIds": page_ids})
    return {"guests": guests, "recordMap": rm.map}


@rpc("removeGuest")
async def remove_guest(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    target = str(body.get("userId") or "")
    async with ServerWrite(ctx.db) as w:
        space = await load_space(w.db, body.get("spaceId"))
        require_admin(space, uid)
        if is_space_member(space, target):
            raise ValidationError("워크스페이스 멤버는 여기서 뺄 수 없습니다.")
        count = 0
        if target:
            # 지운 블록·관리자가 열 수 없는 페이지도 포함해 그 공간의 모든 블록에서 뺀다(화면이 보내는 pageIds는 쓰지 않는다)
            # 공유 끊기 전 목록(permissions_pre_unlink)에서도 빼야 "되살리기"로 다시 들어오지 않는다
            mine = [{"type": "user_permission", "user_id": target}]
            rows = (await w.db.execute(
                select(records.c.data).where(
                    records.c.tbl == "block", records.c.space_id == space["id"],
                    or_(records.c.data["permissions"].contains(mine), records.c.data["permissions_pre_unlink"].contains(mine)),
                )
            )).scalars().all()
            for b in rows:
                patch = {}
                for key in ("permissions", "permissions_pre_unlink"):
                    perms = b.get(key)
                    if not isinstance(perms, list):
                        continue
                    kept = [
                        p for p in perms
                        if not (isinstance(p, dict) and p.get("type") == "user_permission" and p.get("user_id") == target)
                    ]
                    if len(kept) != len(perms):
                        patch[key] = kept
                if patch:
                    await w.save("block", {**b, **patch})
                    count += 1
    return {"count": count, "recordMap": await w.record_map(uid)}


@rpc("upgradeGuests")
async def upgrade_guests(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    raw = body.get("userIds")
    ids = list(dict.fromkeys(str(i) for i in raw))[:100] if isinstance(raw, list) else []
    added: list[str] = []
    async with ServerWrite(ctx.db) as w:
        space = await load_space(w.db, body.get("spaceId"))
        require_admin(space, uid)
        if body.get("role") == "restricted_member":
            raise ValidationError("제한 멤버는 지원하지 않습니다.")
        for user_id in ids:
            user = await w.db.get(User, user_id)
            if user is None or is_space_member(await w.get("space", space["id"]), user_id):
                continue
            await ensure_user_records(w.db, user)
            await add_member(w, space["id"], user_id, "editor")
            await clear_removed(w, space["id"], user_id)
            added.append(user_id)
    lookup = Lookup(ctx.db)
    rm = RecordMapBuilder(lookup, uid)
    await rm.add("space", await get_record(ctx.db, "space", space["id"]))
    for user_id in added:
        await rm.add("lit_user", await get_record(ctx.db, "lit_user", user_id), "reader")
    return {"userIds": added, "recordMap": rm.map}


def _self_request(space: dict, user_id: str) -> dict | None:
    return next((r for r in _requests_of(space) if r.get("requested_by") == user_id and r.get("self")), None)


def _can_request(space: dict) -> bool:
    settings = space.get("settings")
    return not (isinstance(settings, dict) and settings.get("allow_guest_member_requests") is False)


@rpc("getMembershipRequestState")
async def get_membership_request_state(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    space = await _space_or_none(ctx.db, body.get("spaceId"))
    if space is None or not await is_guest_of(ctx.db, space, uid):
        return {"guest": False}
    return {
        "guest": True, "workspaceName": space.get("name") or "", "workspaceIcon": space.get("icon") or "",
        "canRequest": _can_request(space), "requested": _self_request(space, uid) is not None,
    }


@rpc("requestWorkspaceMembership")
async def request_workspace_membership(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    message = str(body.get("message") or "").strip()[:MAX_MESSAGE]
    async with ServerWrite(ctx.db) as w:
        space = await load_space(w.db, body.get("spaceId"))
        if is_space_member(space, uid):
            return {"requested": False, "member": True}
        if not await is_guest_of(w.db, space, uid):
            raise NotFoundError("워크스페이스를 찾을 수 없습니다.")
        if not _can_request(space):
            raise PermissionDenied("워크스페이스 소유자가 게스트의 멤버 요청을 꺼 두었습니다.")
        existing = _self_request(space, uid)
        if existing:
            return {"requested": True, "requestId": existing["id"]}
        user = await w.db.get(User, uid)
        email = (user.email or user.external_id or "") if user else ""
        req = {
            "id": new_id(), "emails": [email], "requested_by": uid, "created_time": now_ms(), "via": "guest", "self": True,
            **({"message": message} if message else {}),
        }
        await w.save("space", _with_requests(space, [*_requests_of(space), req]))
        for admin in [a for a in space_admins(space) if a != uid][:20]:
            await push_notification(
                w, user_id=admin, space_id=space["id"], type="space_member_requested", actor_id=uid,
                activity={
                    "kind": "member", "self": True, "emails": req["emails"], **({"message": message} if message else {}),
                    "request_id_ws": req["id"], "status": "pending",
                },
            )
    return {"requested": True, "requestId": req["id"]}
