"""워크스페이스 멤버 초대·조회 RPC(원본 api/handlers.ts inviteMembers, api/modules/workspace.ts lookupInvitees).
기존 계정만 멤버로 추가하며, 어떤 경로로도 계정을 새로 만들지 않는다."""
import json
import logging
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import User
from app.auth.users import find_user_by_login
from app.config import get_settings
from app.members.common import (
    check_role, detach_member, is_invitee, load_space, member_ids, role_of, owners, parse_invitees, require_admin, require_member,
    require_user, users_by_invitee,
)
from app.records.permissions import is_space_member
from app.records.seed import add_member, ensure_user_records, space_view_of
from app.records.serverwrite import ServerWrite
from app.records.store import get_record, new_id, now_ms
from app.rpc.errors import NotFoundError, PermissionDenied, ValidationError
from app.rpc.registry import RpcContext, rpc

logger = logging.getLogger(__name__)


async def clear_removed(w: ServerWrite, space_id: str, user_id: str) -> None:
    """관리자가 다시 추가한 사람은 "내보낸 계정" 목록에서 뺀다."""
    current = await w.get("space", space_id)
    settings = current.get("settings") if isinstance(current.get("settings"), dict) else {}
    removed = settings.get("removed_user_ids")
    if isinstance(removed, list) and user_id in removed:
        await w.save("space", {**current, "settings": {**settings, "removed_user_ids": [i for i in removed if i != user_id]}})


async def invite_existing(w: ServerWrite, space: dict, actor_id: str, emails: list[str], role: str) -> list[str]:
    """`emails`: 사내 아이디 또는 이메일(parse_invitees로 정리한 값)."""
    check_role(role)
    if role == "owner" and actor_id not in owners(space):
        raise PermissionDenied("워크스페이스 소유자만 소유자를 추가할 수 있습니다.")
    users = await users_by_invitee(w.db, emails)  # 하나라도 없으면 아무것도 저장하기 전에 예외
    for user in users:
        await ensure_user_records(w.db, user)
        current = await w.get("space", space["id"])
        # 이미 멤버면 역할을 바꾸지 않는다
        if not is_space_member(current, user.id):
            await add_member(w, space["id"], user.id, role)
        await clear_removed(w, space["id"], user.id)
    return [u.id for u in users]


# 새 계정의 기본 비공개 페이지(운영의 "일일업무보고 메일 양식"을 비워 둔 그대로 저장한 블록 트리, 첫 항목이 페이지)
DEFAULT_PRIVATE_PAGE = Path(__file__).with_name("daily_report_page.json")


async def add_default_private_page(w: ServerWrite, space_id: str, user_id: str) -> str:
    """저장해 둔 양식을 블록 ID만 새로 받아 그 사람의 비공개 페이지(부모 space + 본인 권한만)로 만들고
    space_view.private_pages 끝에 붙인다. 만든 페이지 ID를 돌려준다."""
    blocks = json.loads(DEFAULT_PRIVATE_PAGE.read_text(encoding="utf-8"))
    ids = {b["id"]: new_id() for b in blocks}
    now = now_ms()
    for i, b in enumerate(blocks):  # 부모가 먼저 오는 순서로 저장돼 있다
        rec = {
            **b, "id": ids[b["id"]], "space_id": space_id, "alive": True,
            "parent_id": space_id if i == 0 else ids[b["parent_id"]], "parent_table": "space" if i == 0 else "block",
            "created_time": now, "created_by_id": user_id, "created_by_table": "lit_user",
            "last_edited_time": now, "last_edited_by_id": user_id, "last_edited_by_table": "lit_user",
        }
        if b.get("content"):
            rec["content"] = [ids[c] for c in b["content"] if c in ids]
        if i == 0:
            rec["permissions"] = [{"type": "user_permission", "role": "editor", "user_id": user_id}]
        await w.save("block", rec)
    page_id = ids[blocks[0]["id"]]
    sv = await space_view_of(w.db, user_id, space_id)
    if sv is None:
        raise ValueError("space_view가 없습니다.")
    sv = await w.get("space_view", sv["id"]) or sv
    await w.save("space_view", {**sv, "private_pages": [*(sv.get("private_pages") or []), page_id]})
    return page_id


async def join_default_space(db: AsyncSession, user: User) -> None:
    """새 계정을 기본 워크스페이스(DEFAULT_SPACE_ID)에 초대 기본 역할(editor)로 넣고, 기본 비공개 페이지를 만든다.
    설정이 비었거나 워크스페이스가 없거나 이미 멤버면 넘어간다. 실패해도 로그인은 막지 않고 로그만 남긴다."""
    space_id = get_settings().default_space_id
    if not space_id:
        return
    user_id = user.id  # 실패로 롤백되면 user 속성을 다시 읽을 수 없다
    try:
        async with ServerWrite(db) as w:
            space = await w.get("space", space_id)
            if space is None:
                logger.warning("기본 워크스페이스를 찾을 수 없어 넣지 않았습니다: space=%s", space_id)
                return
            if is_space_member(space, user_id):
                return
            await ensure_user_records(w.db, user)
            await add_member(w, space_id, user_id, "editor")
    except Exception:
        logger.exception("기본 워크스페이스에 넣지 못했습니다: user=%s space=%s", user_id, space_id)
        return
    # 페이지를 못 만들어도 워크스페이스 참가는 되돌리지 않는다(따로 저장)
    try:
        async with ServerWrite(db) as w:
            await add_default_private_page(w, space_id, user_id)
    except Exception:
        logger.exception("기본 비공개 페이지를 만들지 못했습니다: user=%s space=%s", user_id, space_id)


@rpc("inviteMembers")
async def invite_members(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    async with ServerWrite(ctx.db) as w:
        space = await load_space(w.db, body.get("spaceId"))
        require_admin(space, uid)
        emails = parse_invitees(body.get("emails"))  # 본문 키는 원본대로 emails, 값은 사내 아이디 또는 이메일
        if not emails:
            return {"userIds": []}
        role = body.get("role")
        ids = await invite_existing(w, space, uid, emails, "editor" if role is None else role)
    return {"userIds": ids}


@rpc("lookupInvitees")
async def lookup_invitees(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    space = await load_space(ctx.db, body.get("spaceId"))
    require_member(space, uid)
    raw = body.get("emails")
    seen: list[str] = []
    seen_set: set[str] = set()
    # 본문 한도가 커서 입력을 먼저 자르고, 유효한 항목(사내 아이디 또는 이메일) 20개가 모이면 멈춘다.
    # 응답의 "email"은 화면이 보낸 입력값을 그대로 돌려주는 키다(아이디일 수도 있다).
    for item in raw[:1000] if isinstance(raw, list) else []:
        email = str(item).strip().lower()
        if is_invitee(email) and email not in seen_set:
            seen_set.add(email)
            seen.append(email)
            if len(seen) >= 20:
                break
    invitees: list[dict[str, Any]] = []
    for email in seen[:20]:
        user = await find_user_by_login(ctx.db, email, get_settings().company_email_domain)
        if user is None:
            invitees.append({"email": email})
            continue
        prefs = ((await get_record(ctx.db, "user_settings", user.id)) or {}).get("settings") or {}
        if prefs.get("profile_discoverable") is False:
            invitees.append({"email": email})
            continue
        lit_user = await get_record(ctx.db, "lit_user", user.id)
        # 아직 로그인한 적 없어 lit_user가 없으면 계정 이름을 쓴다
        name = (lit_user or {}).get("name") if lit_user is not None else user.name
        item: dict[str, Any] = {"email": email}
        if name:
            item["name"] = name
        lit_user = lit_user or {}
        if lit_user.get("profile_photo"):
            item["profilePhoto"] = lit_user["profile_photo"]
        invitees.append(item)
    return {"invitees": invitees}


LAST_OWNER = "워크스페이스에는 소유자가 한 명 이상 있어야 합니다."


@rpc("setMemberRole")
async def set_member_role(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    async with ServerWrite(ctx.db) as w:
        space = await load_space(w.db, body.get("spaceId"))
        require_admin(space, uid)
        role = check_role(body.get("role"))
        target = str(body.get("userId"))
        if role_of(space, uid) != "owner" and (role == "owner" or role_of(space, target) == "owner"):
            raise PermissionDenied("워크스페이스 소유자만 소유자 역할을 바꿀 수 있습니다.")
        if target not in member_ids(space):
            raise NotFoundError("워크스페이스 멤버가 아닙니다.")
        if owners(space) == [target] and role != "owner":
            raise ValidationError(LAST_OWNER)
        perms = [
            {**p, "role": role} if p.get("type") == "user_permission" and p.get("user_id") == target else p
            for p in space.get("permissions") or []
        ]
        await w.save("space", {**space, "permissions": perms})
    return {"recordMap": await w.record_map(uid)}


@rpc("removeMember")
async def remove_member(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    async with ServerWrite(ctx.db) as w:
        space = await load_space(w.db, body.get("spaceId"))
        require_admin(space, uid)
        target = str(body.get("userId"))
        if role_of(space, uid) != "owner" and role_of(space, target) == "owner":
            raise PermissionDenied("워크스페이스 소유자만 소유자를 내보낼 수 있습니다.")
        if target not in member_ids(space):
            raise NotFoundError("워크스페이스 멤버가 아닙니다.")
        if owners(space) == [target]:
            raise ValidationError(LAST_OWNER)
        await detach_member(w, space, target)
        current = await w.get("space", space["id"])
        settings = current.get("settings") if isinstance(current.get("settings"), dict) else {}
        removed = [i for i in settings.get("removed_user_ids") or [] if i != target]
        await w.save("space", {**current, "settings": {**settings, "removed_user_ids": [*removed, target]}})
    return {"recordMap": await w.record_map(uid)}


@rpc("leaveSpace")
async def leave_space(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    async with ServerWrite(ctx.db) as w:
        space = await load_space(w.db, body.get("spaceId"))
        require_member(space, uid)
        if owners(space) == [uid] and len(member_ids(space)) > 1:
            raise ValidationError("나가기 전에 다른 사람을 워크스페이스 소유자로 지정하세요.")
        await detach_member(w, space, uid)
    return {}
