"""접근 요청: 원본 apps/server/src/api/modules/requests.ts 중 닫힌 팀스페이스 참여 요청(team_join)과
페이지 접근·편집 요청(page_access·page_edit)을 옮긴 것.

요청은 `access_requests` 테이블의 행이고, 승인할 사람(팀: 팀 소유자, 없으면 워크스페이스 관리자. 페이지:
page_approvers)은 받은 편지함 알림(`team_join_requested`·`access_requested`)을 받는다. 승인·거절하면 그 알림들의
activity.status를 바꾸고 요청한 사람에게 알린다. 페이지 승인의 권한 쓰기는 승인한 사람으로 apply_as_user(guard 검사)를
거치고, 요청 상태·알림은 이어서 ServerWrite로 저장한다(두 번 커밋).
게스트 초대 요청(guest_invite)은 만들지 않는다(공유 계획 결정). 원본의 요청 횟수 제한(hit)은 옮기지 않았다.
"""
import re
from typing import Any

from sqlalchemy import BigInteger, Column, Index, String, Table, select, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from app.databases.common import apply_as_user
from app.db import Base
from app.files.access import require_readable_files
from app.members.common import space_admins
from app.members.team_invite import add_to_team
from app.notifications.notify import notifications_by_activity, push_notification, update_notification
from app.records.permissions import (
    Lookup, _team_access_type, effective_role, is_space_admin, is_space_member, role_at_least, team_membership,
)
from app.records.serverwrite import ServerWrite
from app.records.store import new_id, now_ms
from app.rpc.errors import NotFoundError, PermissionDenied, UnauthorizedError, ValidationError
from app.rpc.registry import RpcContext, rpc
from app.sharing.menu import PAGE_NOT_FOUND, PAGE_ROLES, block_ancestors, title_of
from app.sharing.policy import GUESTS_OFF_MESSAGE, guests_disabled, new_guest_ids, team_of_block

access_requests = Table(
    "access_requests",
    Base.metadata,
    Column("id", String, primary_key=True),
    Column("kind", String, nullable=False),
    Column("target_id", String, nullable=False),
    Column("space_id", String, nullable=True),
    Column("requester_id", String, nullable=False),
    Column("message", String, nullable=True),
    Column("role", String, nullable=True),
    Column("status", String, nullable=False),
    Column("created_time", BigInteger, nullable=False),
    Column("resolved_by", String, nullable=True),
    Column("resolved_time", BigInteger, nullable=True),
    Column("data", JSONB, nullable=True),
    Index("ix_access_requests_target_status", "target_id", "status"),
    Index("ix_access_requests_requester", "requester_id", "kind", "target_id"),
)

MAX_MESSAGE = 1000
MAX_APPROVERS = 20
TEAM_NOT_FOUND = "팀스페이스를 찾을 수 없습니다."
PAGE_KINDS = ("page_access", "page_edit")
_PAGE_ID = re.compile(r"[\w-]{1,64}", re.ASCII)  # 원본 JS 정규식의 \w는 ASCII만


def _uid(ctx: RpcContext) -> str:
    if not ctx.user_id:
        raise UnauthorizedError("로그인이 필요합니다.")
    return ctx.user_id


async def create_request(db: AsyncSession, *, kind: str, target_id: str, space_id: str | None, requester_id: str,
                         message: str, role: str | None, data: dict | None = None) -> dict:
    req = {"id": new_id(), "kind": kind, "target_id": target_id, "space_id": space_id, "requester_id": requester_id,
           "message": message, "role": role, "status": "pending", "created_time": now_ms(), "data": data}
    await db.execute(access_requests.insert().values(**req))
    return req


async def pending_request(db: AsyncSession, kind: str, target_id: str, requester_id: str) -> dict | None:
    t = access_requests.c
    q = select(access_requests).where(
        t.kind == kind, t.target_id == target_id, t.requester_id == requester_id, t.status == "pending",
    ).order_by(t.created_time.desc()).limit(1)
    row = (await db.execute(q)).mappings().first()
    return dict(row) if row else None


async def get_request(db: AsyncSession, id: str) -> dict | None:
    row = (await db.execute(select(access_requests).where(access_requests.c.id == id))).mappings().first()
    return dict(row) if row else None


async def set_status(db: AsyncSession, id: str, status: str, by: str, role: str | None) -> None:
    values: dict[str, Any] = {"status": status, "resolved_by": by, "resolved_time": now_ms()}
    if role is not None:
        values["role"] = role
    await db.execute(update(access_requests).where(access_requests.c.id == id).values(**values))


async def mark_resolved(w: ServerWrite, req: dict, status: str, by: str, role: str | None) -> None:
    """원본 markResolved: 이 요청을 담은 승인자들의 알림에 결과를 적는다."""
    now = now_ms()
    for n in await notifications_by_activity(w.db, "request_id", req["id"]):
        await update_notification(w, n["id"], {"activity": {
            "status": status, "resolved_by_id": by, "resolved_time": now, "granted_role": role}})


def team_join_mode(team: dict | None, space: dict | None, user_id: str | None) -> str:
    """원본 teamJoinMode(제한 멤버 줄은 그 개념이 생길 때): none·member·join(open)·request(closed)."""
    if not team or not user_id or not is_space_member(space, user_id) or team.get("alive") is False:
        return "none"
    if team_membership(team, user_id):
        return "member"
    if team.get("archived_by"):
        return "none"
    a = _team_access_type(team)
    return "join" if a == "open" else "request" if a == "closed" else "none"


def team_owners(team: dict, space: dict | None) -> list[str]:
    """원본 teamOwners: 팀 소유자, 없으면 워크스페이스 소유자·멤버 관리자."""
    owners = [m["user_id"] for m in team.get("membership") or []
              if isinstance(m, dict) and m.get("role") == "owner" and m.get("user_id")]
    return owners or space_admins(space or {})


@rpc("requestJoinTeam")
async def request_join_team(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = _uid(ctx)
    async with ServerWrite(ctx.db) as w:
        team = await w.get("team", str(body.get("teamId") or ""))
        space = await w.get("space", team.get("space_id")) if team else None
        mode = team_join_mode(team, space, uid)
        if mode == "none":
            raise NotFoundError(TEAM_NOT_FOUND)
        if mode == "member":
            return {"requested": False, "member": True}
        if mode == "join":
            raise ValidationError("누구나 참여할 수 있는 팀스페이스입니다. 참여를 누르세요.")
        existing = await pending_request(w.db, "team_join", team["id"], uid)
        if existing:
            return {"requested": True, "requestId": existing["id"], "already": True}
        message = str(body.get("message") or "").strip()[:MAX_MESSAGE]
        # 메시지는 서버 쓰기로 알림 레코드에 들어가 참조 기록을 검사하지 않는다: 읽을 수 없는 파일 주소는 먼저 거절
        await require_readable_files(Lookup(w.db), message, uid)
        req = await create_request(w.db, kind="team_join", target_id=team["id"], space_id=team.get("space_id"),
                                   requester_id=uid, message=message, role="member")
        for o in [x for x in team_owners(team, space) if x != uid][:MAX_APPROVERS]:
            await push_notification(
                w, user_id=o, space_id=team.get("space_id"), type="team_join_requested", actor_id=uid,
                activity={"team_id": team["id"], "request_id": req["id"], "kind": "team_join",
                          "message": message or None, "status": "pending"},
            )
    return {"requested": True, "requestId": req["id"]}


# ---------------------------------------------------------------- 페이지
async def page_approvers(lookup: Lookup, page: dict, requester_id: str) -> list[str]:
    """원본 pageApprovers: 페이지·조상의 editor 공유자, 팀 직속이면 팀 소유자, 만든 사람 중 계정이 있고 지금 그 페이지
    editor이고 요청자가 아닌 사람. 없으면 공간 소유자·멤버 관리자 중 같은 조건."""
    chain = [page, *await block_ancestors(lookup, page)]
    out: dict[str, None] = {}
    for b in chain:
        for p in b.get("permissions") or []:
            if isinstance(p, dict) and p.get("type") == "user_permission" and p.get("user_id") and p.get("role") == "editor":
                out[p["user_id"]] = None
    root = chain[-1]
    if root.get("parent_table") == "team":
        for m in (await lookup.team(root.get("parent_id")) or {}).get("membership") or []:
            if isinstance(m, dict) and m.get("role") == "owner" and m.get("user_id"):
                out[m["user_id"]] = None
    if page.get("created_by_id"):
        out[page["created_by_id"]] = None

    async def ok(u: Any) -> bool:
        return (isinstance(u, str) and u != requester_id and bool(await lookup.get("lit_user", u))
                and await effective_role(lookup, page["id"], u) == "editor")

    found = [u for u in out if await ok(u)]
    if not found:
        found = [u for u in dict.fromkeys(space_admins(await lookup.space(page.get("space_id")) or {})) if await ok(u)]
    return found[:MAX_APPROVERS]


def _requests_allowed(space: dict | None) -> bool:
    """원본 policyProblem('access_request'): 워크스페이스 밖 사람의 페이지 접근 요청을 받는가."""
    settings = (space or {}).get("settings")
    return not (isinstance(settings, dict) and settings.get("allow_access_requests") is False)


async def page_access_state(lookup: Lookup, uid: str | None, page_id: str) -> dict:
    """원본 pageAccessState: 접근 없음 화면·읽기 전용 안내·공유 메뉴가 보는 상태."""
    page = await lookup.block(page_id)
    if not page:
        return {"state": "missing"}
    role = await effective_role(lookup, page["id"], uid)
    space = await lookup.space(page.get("space_id"))
    member = bool(uid) and is_space_member(space, uid)
    in_trash = page.get("alive") is False
    if role != "none":
        can_ask = bool(uid) and not in_trash and role in ("reader", "comment_only", "content_only_editor")
        return {
            "state": "ok", "role": role, "inTrash": in_trash,
            "canRequestEdit": can_ask and bool(await page_approvers(lookup, page, uid)),
            "editRequested": bool(uid) and bool(await pending_request(lookup.db, "page_edit", page["id"], uid)),
        }
    allowed = member or _requests_allowed(space)
    return {
        "state": "no_access", "inTrash": in_trash, "loggedIn": bool(uid), "isMember": member,
        # 워크스페이스 이름은 멤버에게만(밖 사람은 페이지가 어디 있는지 알 수 없다)
        "workspaceName": (space or {}).get("name") if member else None,
        "canRequest": bool(uid) and not in_trash and allowed and bool(await page_approvers(lookup, page, uid)),
        "requestsDisabled": bool(uid) and not allowed,
        "requested": bool(uid) and bool(await pending_request(lookup.db, "page_access", page["id"], uid)),
    }


@rpc("getPageAccessState")
async def get_page_access_state(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    page_id = str(body.get("pageId") or "")
    if not _PAGE_ID.fullmatch(page_id):
        return {"state": "missing"}
    return await page_access_state(Lookup(ctx.db), ctx.user_id, page_id)


@rpc("requestPageAccess")
async def request_page_access(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """접근 요청(접근 없음) 또는 편집 요청(보기·댓글 권한)."""
    uid = _uid(ctx)
    async with ServerWrite(ctx.db) as w:
        lookup = Lookup(w.db)
        page = await lookup.block(str(body.get("pageId") or ""))
        if not page or page.get("alive") is False:
            raise NotFoundError(PAGE_NOT_FOUND)
        role = await effective_role(lookup, page["id"], uid)
        if role == "none":
            kind = "page_access"
        elif body.get("kind") in ("edit", "page_edit") and not role_at_least(role, "read_and_write"):
            kind = "page_edit"
        else:
            raise ValidationError("이미 이 페이지에 접근할 수 있습니다.")
        space = await lookup.space(page.get("space_id"))
        member = is_space_member(space, uid)
        if kind == "page_access" and not member and not _requests_allowed(space):
            raise PermissionDenied("워크스페이스 밖 사람은 지금 페이지 접근을 요청할 수 없습니다.")
        existing = await pending_request(w.db, kind, page["id"], uid)
        if existing:
            return {"requested": True, "requestId": existing["id"], "already": True}
        approvers = await page_approvers(lookup, page, uid)
        if not approvers:
            raise PermissionDenied("지금은 이 요청을 승인할 사람이 없습니다.")
        message = str(body.get("message") or "").strip()[:MAX_MESSAGE]
        # 메시지는 서버 쓰기로 알림 레코드에 들어가 참조 기록을 검사하지 않는다: 읽을 수 없는 파일 주소는 먼저 거절
        await require_readable_files(lookup, message, uid)
        req = await create_request(w.db, kind=kind, target_id=page["id"], space_id=page.get("space_id"),
                                   requester_id=uid, message=message,
                                   role="read_and_write" if kind == "page_edit" else "reader")
        title = await title_of(lookup, page)
        for a in approvers:
            await push_notification(
                w, user_id=a, space_id=page.get("space_id"), type="access_requested", navigable_block_id=page["id"],
                actor_id=uid,
                activity={"page_id": page["id"], "request_id": req["id"], "kind": kind, "message": message or None,
                          "external": not member, "status": "pending", "requested_role": req["role"], "title": title},
            )
    return {"requested": True, "requestId": req["id"]}


async def resolve_page(ctx: RpcContext, req: dict, uid: str, approve: bool, role_in: Any) -> dict:
    """원본 resolvePage: 전체 권한이 있는 사람만. 승인은 요청자 user_permission을 승인한 사람으로 바꿔 쓴다."""
    lookup = Lookup(ctx.db)
    page = await lookup.block(req["target_id"])
    if not page:
        raise NotFoundError(PAGE_NOT_FOUND)
    if await effective_role(lookup, page["id"], uid) != "editor":
        raise PermissionDenied("전체 권한이 있는 사람만 이 요청에 답할 수 있습니다.")
    if not approve:
        async with ServerWrite(ctx.db) as w:
            await set_status(w.db, req["id"], "denied", uid, None)
            await mark_resolved(w, req, "denied", uid, None)
        return {"status": "denied", "role": None}
    role = role_in if role_in in PAGE_ROLES else "read_and_write" if req["kind"] == "page_edit" else "reader"
    requester = req["requester_id"]
    if await effective_role(lookup, page["id"], requester) != role:
        perms = [p for p in page.get("permissions") or []
                 if not (isinstance(p, dict) and p.get("type") == "user_permission" and p.get("user_id") == requester)]
        perms.append({"type": "user_permission", "role": role, "user_id": requester, "added_timestamp": now_ms()})
        space = await lookup.space(page.get("space_id"))
        # guard도 같은 정책으로 거절하지만 정해진 문구로 바뀌므로, 화면에 이유를 보이려고 쓰기 전에 먼저 본다
        if new_guest_ids(space, page.get("permissions"), perms) and guests_disabled(
                space, await team_of_block(lookup.get, page["id"]), uid):
            raise PermissionDenied(GUESTS_OFF_MESSAGE)
        await apply_as_user(ctx, uid, page.get("space_id"), [{
            "pointer": {"table": "block", "id": page["id"], "spaceId": page.get("space_id")},
            "path": ["permissions"], "command": "set", "args": perms,
        }])
    async with ServerWrite(ctx.db) as w:
        await set_status(w.db, req["id"], "approved", uid, role)
        await mark_resolved(w, req, "approved", uid, role)
        await push_notification(
            w, user_id=requester, space_id=page.get("space_id"), type="access_granted",
            navigable_block_id=page["id"], actor_id=uid,
            activity={"page_id": page["id"], "role": role, "kind": req["kind"], "request_id_resolved": req["id"]},
        )
    return {"status": "approved", "role": role}


@rpc("getMyAccessRequests")
async def get_my_access_requests(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = _uid(ctx)
    t = access_requests.c
    q = select(t.kind, t.target_id).where(
        t.requester_id == uid, t.space_id == str(body.get("spaceId") or ""), t.status == "pending",
    ).order_by(t.created_time.desc()).limit(200)
    rows = (await ctx.db.execute(q)).all()
    return {"teamIds": [r.target_id for r in rows if r.kind == "team_join"],
            "pageIds": [r.target_id for r in rows if r.kind != "team_join"]}


@rpc("decideAccessRequest")
async def decide_access_request(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = _uid(ctx)
    req = await get_request(ctx.db, str(body.get("requestId") or ""))
    if req and req["kind"] in PAGE_KINDS:
        # 권한 쓰기(apply_as_user)가 따로 잠그고 커밋하므로 페이지 요청은 ServerWrite 하나로 감싸지 않는다
        approve, role_in = bool(body.get("approve")), body.get("role")
        # 이미 승인한 요청도 전체 권한이 있는 사람이 다른 역할로 바꿀 수 있다("Change")
        change = req["status"] == "approved" and approve and role_in in PAGE_ROLES and role_in != req["role"]
        if req["status"] == "pending" or change:
            return {**await resolve_page(ctx, req, uid, approve, role_in), "requestId": req["id"]}
        return {"status": req["status"], "role": req["role"], "requestId": req["id"], "already": True}
    async with ServerWrite(ctx.db) as w:
        req = await get_request(w.db, str(body.get("requestId") or ""))
        if not req:
            raise NotFoundError("요청을 찾을 수 없습니다.")
        if req["status"] != "pending":
            return {"status": req["status"], "role": req["role"], "requestId": req["id"], "already": True}
        if req["kind"] != "team_join":
            raise ValidationError("아직 처리할 수 없는 요청입니다.")
        team = await w.get("team", req["target_id"])
        if not team or team.get("alive") is False:
            raise NotFoundError(TEAM_NOT_FOUND)
        space = await w.get("space", team.get("space_id"))
        if (team_membership(team, uid) or {}).get("role") != "owner" and not is_space_admin(space, uid):
            raise PermissionDenied("팀스페이스 소유자만 이 요청에 답할 수 있습니다.")
        if not body.get("approve"):
            await set_status(w.db, req["id"], "denied", uid, None)
            await mark_resolved(w, req, "denied", uid, None)
            return {"status": "denied", "requestId": req["id"]}
        if not is_space_member(space, req["requester_id"]):
            raise ValidationError("이 사람은 더 이상 워크스페이스 멤버가 아닙니다.")
        await add_to_team(w, team, req["requester_id"])
        await set_status(w.db, req["id"], "approved", uid, "member")
        await mark_resolved(w, req, "approved", uid, "member")
        await push_notification(
            w, user_id=req["requester_id"], space_id=team.get("space_id"), type="team_join_approved", actor_id=uid,
            activity={"team_id": team["id"], "kind": "team_join", "request_id_resolved": req["id"]},
        )
    return {"status": "approved", "requestId": req["id"]}
