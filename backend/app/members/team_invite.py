"""팀스페이스 초대 링크(원본 api/modules/membership.ts getTeamInviteLink, resetTeamInviteLink, getTeamInvite,
joinTeamByInviteLink, requestMembershipByTeamInvite, addToTeam).

코드는 팀 레코드가 아니라 team_invite_links 테이블에 둔다: 팀 레코드는 모든 멤버에게 가지만
링크는 초대할 수 있는 사람만 봐야 한다.
"""
import re
import secrets
from typing import Any

from sqlalchemy import BigInteger, Column, String, Table, UniqueConstraint, delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Base
from app.members.common import require_user
from app.records.permissions import Lookup, is_space_admin, is_space_member
from app.records.recordmap import RecordMapBuilder
from app.records.seed import space_view_of
from app.records.serverwrite import ServerWrite
from app.records.store import get_record, now_ms
from app.rpc.errors import NotFoundError, PermissionDenied
from app.rpc.registry import RpcContext, rpc

team_invite_links = Table(
    "team_invite_links",
    Base.metadata,
    Column("team_id", String, primary_key=True),
    Column("code", String, nullable=False),
    Column("created_by", String, nullable=True),
    Column("created_time", BigInteger, nullable=False),
    UniqueConstraint("code", name="uq_team_invite_links_code"),
)

CODE_RE = re.compile(r"^[\w-]{10,64}$")
NOT_FOUND = "팀스페이스를 찾을 수 없습니다."
BAD_LINK = "초대 링크가 올바르지 않습니다. 워크스페이스 관리자에게 새 링크를 요청하세요."
DISABLED = "초대 링크가 꺼져 있습니다. 관리자에게 직접 초대를 요청하세요."


def _membership(team: dict, user_id: str) -> dict | None:
    for m in team.get("membership") or []:
        if isinstance(m, dict) and m.get("user_id") == user_id:
            return m
    return None


def _settings(team: dict) -> dict:
    s = team.get("settings")
    return s if isinstance(s, dict) else {}


def _link_enabled(team: dict) -> bool:
    return _settings(team).get("invite_link_enabled") is not False


def can_invite_to_team(team: dict, space: dict | None, user_id: str) -> bool:
    """원본 canInviteToTeam(제한 멤버 줄 제외)."""
    if not space or not is_space_member(space, user_id):
        return False
    if is_space_admin(space, user_id):
        return True
    m = _membership(team, user_id)
    if not m:
        return False
    if m.get("role") == "owner":
        return True
    s = _settings(team)
    return (s.get("type") or "open") == "open" or s.get("invite_access") != "owners"


async def invite_code_of(db: AsyncSession, team_id: str, create_by: str | None) -> str | None:
    """코드를 돌려준다. 없고 create_by가 있으면 만든다(커밋은 부른 RPC가 한다)."""
    code = (await db.execute(select(team_invite_links.c.code).where(team_invite_links.c.team_id == team_id))).scalar_one_or_none()
    if code or not create_by:
        return code
    await db.execute(
        insert(team_invite_links)
        .values(team_id=team_id, code=secrets.token_urlsafe(18), created_by=create_by, created_time=now_ms())
        .on_conflict_do_nothing(index_elements=["team_id"])
    )
    return (await db.execute(select(team_invite_links.c.code).where(team_invite_links.c.team_id == team_id))).scalar_one()


async def team_of_code(db: AsyncSession, code: Any) -> dict | None:
    if not isinstance(code, str) or not CODE_RE.match(code):
        return None
    team_id = (await db.execute(select(team_invite_links.c.team_id).where(team_invite_links.c.code == code))).scalar_one_or_none()
    return await get_record(db, "team", team_id) if team_id else None


async def invite_state(db: AsyncSession, team: dict | None, user_id: str) -> tuple[str, dict | None]:
    if not team or team.get("alive") is False or team.get("archived_by"):
        return "invalid", None
    space = await get_record(db, "space", team.get("space_id"))
    if not space or space.get("deleted_time"):
        return "invalid", None
    if not _link_enabled(team):
        return "disabled", space
    if _membership(team, user_id):
        return "member", space
    if is_space_member(space, user_id):
        return "join", space
    return "no_access", space


async def add_to_team(w: ServerWrite, team: dict, user_id: str) -> None:
    """원본 addToTeam: 최신 팀을 다시 읽어 멤버가 아니면 member로 넣고, 그 사람 joined_teams에도 넣는다."""
    fresh = await w.get("team", team["id"]) or team
    if not _membership(fresh, user_id):
        await w.save("team", {
            **fresh, "membership": [*(fresh.get("membership") or []), {"user_id": user_id, "role": "member", "added_time": now_ms()}],
        })
    sv = await space_view_of(w.db, user_id, team["space_id"])
    if sv and team["id"] not in (sv.get("joined_teams") or []):
        await w.save("space_view", {**sv, "joined_teams": [*(sv.get("joined_teams") or []), team["id"]]})


async def _load_team_and_space(db: AsyncSession, team_id: Any, uid: str) -> tuple[dict, dict]:
    team = await get_record(db, "team", team_id) if isinstance(team_id, str) and team_id else None
    space = await get_record(db, "space", team.get("space_id")) if team else None
    if not team or team.get("alive") is False or not space or not is_space_member(space, uid):
        raise NotFoundError(NOT_FOUND)
    return team, space


def _link_body(team: dict, code: str | None) -> dict[str, Any]:
    if not _link_enabled(team) or not code:
        return {"enabled": False, "code": None, "path": None}
    return {"enabled": True, "code": code, "path": f"/team-invite/{code}"}


@rpc("getTeamInviteLink")
async def get_team_invite_link(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    team, space = await _load_team_and_space(ctx.db, body.get("teamId"), uid)
    if not can_invite_to_team(team, space, uid):
        raise PermissionDenied("멤버를 초대할 수 있는 사람만 초대 링크를 볼 수 있습니다.")
    if not _link_enabled(team):
        return _link_body(team, None)
    code = await invite_code_of(ctx.db, team["id"], uid)
    await ctx.db.commit()
    return _link_body(team, code)


@rpc("resetTeamInviteLink")
async def reset_team_invite_link(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    team, space = await _load_team_and_space(ctx.db, body.get("teamId"), uid)
    m = _membership(team, uid)
    if not (m and m.get("role") == "owner") and not is_space_admin(space, uid):
        raise PermissionDenied("팀스페이스 소유자만 초대 링크를 재설정할 수 있습니다.")
    await ctx.db.execute(delete(team_invite_links).where(team_invite_links.c.team_id == team["id"]))
    code = await invite_code_of(ctx.db, team["id"], uid)
    await ctx.db.commit()
    return _link_body(team, code)


@rpc("getTeamInvite")
async def get_team_invite(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    team = await team_of_code(ctx.db, body.get("code"))
    state, space = await invite_state(ctx.db, team, uid)
    if state in ("invalid", "disabled") or not team or not space:
        return {"state": state}
    return {
        "state": state, "requested": False,
        "team": {
            "id": team["id"], "name": team.get("name") or "", "icon": team.get("icon") or "",
            "type": _settings(team).get("type") or "open", "memberCount": len(team.get("membership") or []),
        },
        "space": {"id": space["id"], "name": space.get("name") or "", "icon": space.get("icon") or "", "domain": space.get("domain")},
    }


def _refuse_bad_state(state: str) -> None:
    if state == "invalid":
        raise NotFoundError(BAD_LINK)
    if state == "disabled":
        raise PermissionDenied(DISABLED)


@rpc("joinTeamByInviteLink")
async def join_team_by_invite_link(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    async with ServerWrite(ctx.db, ctx.client_id) as w:
        # 잠근 뒤에 코드를 찾고 상태를 판단해서, 그 사이의 재설정·꺼짐·보관을 반영한다
        team = await team_of_code(w.db, body.get("code"))
        state, space = await invite_state(w.db, team, uid)
        _refuse_bad_state(state)
        if state not in ("join", "member") or not team or not space:
            raise PermissionDenied("이 링크로는 팀스페이스에 참여할 수 없습니다.")
        if state == "join":
            await add_to_team(w, team, uid)
    rm = RecordMapBuilder(Lookup(ctx.db), uid)
    await rm.add("team", await get_record(ctx.db, "team", team["id"]))
    sv = await space_view_of(ctx.db, uid, space["id"])
    if sv:
        await rm.add("space_view", sv, "editor")
    return {"teamId": team["id"], "spaceId": space["id"], "domain": space.get("domain"), "recordMap": rm.map}


@rpc("requestMembershipByTeamInvite")
async def request_membership_by_team_invite(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    team = await team_of_code(ctx.db, body.get("code"))
    state, _space = await invite_state(ctx.db, team, uid)
    _refuse_bad_state(state)
    if state in ("member", "join"):
        return {"requested": False, "member": True}
    raise PermissionDenied("워크스페이스 멤버만 팀스페이스 초대 링크로 참여할 수 있습니다. 워크스페이스 관리자에게 멤버 추가를 요청하세요.")
