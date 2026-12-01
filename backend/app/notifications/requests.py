"""접근 요청: 원본 apps/server/src/api/modules/requests.ts 중 닫힌 팀스페이스 참여 요청(team_join)만 옮긴 것.

요청은 `access_requests` 테이블의 행이고, 승인할 사람(팀 소유자, 없으면 워크스페이스 관리자)은 받은 편지함 알림
(`team_join_requested`)을 받는다. 승인·거절하면 그 알림들의 activity.status를 바꾸고 요청한 사람에게 알린다.
페이지 접근·게스트 초대 요청(page_access·page_edit·guest_invite)은 공유 계획에서 더한다.
원본의 요청 횟수 제한(hit)은 옮기지 않았다.
"""
from typing import Any

from sqlalchemy import BigInteger, Column, Index, String, Table, select, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Base
from app.files.access import require_readable_files
from app.members.common import space_admins
from app.members.team_invite import add_to_team
from app.notifications.notify import notifications_by_activity, push_notification, update_notification
from app.records.permissions import Lookup, _team_access_type, team_membership, is_space_admin, is_space_member
from app.records.serverwrite import ServerWrite
from app.records.store import new_id, now_ms
from app.rpc.errors import NotFoundError, PermissionDenied, UnauthorizedError, ValidationError
from app.rpc.registry import RpcContext, rpc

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
