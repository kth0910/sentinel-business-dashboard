"""팀스페이스 작업 RPC(원본 api/modules/teamspaces.ts createTeamFromPage, workspace.ts setDefaultTeams).

createTeamFromPage는 행위자 권한으로 apply_transactions에 넣는다(다른 멤버의 사이드바는 teamsync가 맞춘다).
setDefaultTeams는 여러 사람의 레코드를 바꾸므로 ServerWrite 안에서 쓴다.
"""
from typing import Any

from app.members.common import load_space, member_ids, owners, require_admin, require_user
from app.records.apply import TransactionError, apply_transactions
from app.records.permissions import Lookup, effective_role, is_space_admin, is_space_member
from app.records.richtext import to_plain_text
from app.records.seed import space_view_of
from app.records.serverwrite import ServerWrite
from app.records.store import get_record, new_id, now_ms
from app.rpc.errors import NotFoundError, PermissionDenied, ValidationError
from app.rpc.registry import RpcContext, rpc

MAX_TEAM_MEMBERS = 2000


async def team_of_page(lookup: Lookup, page: dict) -> dict | None:
    """페이지 부모만 따라 올라가 닿는 팀(개인 페이지와 데이터베이스 행은 None). 원본 teamOfPage."""
    cur: dict | None = page
    for _ in range(200):
        if not cur:
            return None
        if cur.get("parent_table") == "team":
            return await lookup.team(cur.get("parent_id"))
        if cur.get("parent_table") != "block":
            return None
        cur = await lookup.block(cur.get("parent_id"))
    return None


def _team_owner(team: dict, user_id: str) -> bool:
    return any(
        isinstance(m, dict) and m.get("user_id") == user_id and m.get("role") == "owner"
        for m in team.get("membership") or []
    )


def _pointer(table: str, rid: str, space_id: str) -> dict:
    return {"table": table, "id": rid, "spaceId": space_id}


@rpc("createTeamFromPage")
async def create_team_from_page(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    lookup = Lookup(ctx.db)
    page_id = body.get("pageId")
    page = await lookup.block(page_id if isinstance(page_id, str) else None)
    if not page or page.get("alive") is False:
        raise NotFoundError("페이지를 찾을 수 없습니다.")
    if page.get("type") != "page":
        raise ValidationError("페이지만 팀스페이스로 바꿀 수 있습니다.")
    if await effective_role(lookup, page["id"], uid) != "editor":
        raise PermissionDenied("이 페이지에 대한 전체 권한이 필요합니다.")
    team = await team_of_page(lookup, page)
    if not team:
        raise ValidationError("팀스페이스 안에 있는 페이지만 팀스페이스로 바꿀 수 있습니다.")
    space = await lookup.space(page.get("space_id"))
    if not space or not is_space_member(space, uid):
        raise NotFoundError("페이지를 찾을 수 없습니다.")
    if not _team_owner(team, uid) and not is_space_admin(space, uid):
        raise PermissionDenied("팀스페이스 소유자만 페이지를 팀스페이스로 바꿀 수 있습니다.")
    if (space.get("settings") or {}).get("limit_team_creation") and uid not in owners(space):
        raise PermissionDenied("이 워크스페이스에서는 팀스페이스를 만들 수 없습니다.")

    # 멤버: 행위자(소유자) + 지금 그 페이지를 열 수 있는 워크스페이스 멤버
    now = now_ms()
    membership: list[dict] = [{"user_id": uid, "role": "owner", "added_time": now}]
    seen = {uid}
    for m in member_ids(space)[:MAX_TEAM_MEMBERS]:
        if m in seen:
            continue
        seen.add(m)
        if await effective_role(lookup, page["id"], m) != "none":
            membership.append({"user_id": m, "role": "member", "added_time": now})

    team_id = new_id()
    space_id = space["id"]
    title = to_plain_text((page.get("properties") or {}).get("title")).replace("‣", "").replace("⁍", "").strip()
    settings = team.get("settings") if isinstance(team.get("settings"), dict) else {}
    access = settings.get("type") if settings.get("type") in ("closed", "private") else "open"
    role = settings.get("default_page_role")
    icon = (page.get("format") or {}).get("page_icon")
    ops: list[dict] = [{
        "pointer": _pointer("team", team_id, space_id), "path": [], "command": "set",
        "args": {
            "id": team_id, "space_id": space_id, "name": (title or "제목 없음")[:100], "description": "",
            "icon": icon if isinstance(icon, str) else "", "team_pages": [page["id"]],
            "parent_id": space_id, "parent_table": "space", "alive": True, "membership": membership,
            "created_time": now, "created_by_id": uid,
            "settings": {"type": access, "default_page_role": role if isinstance(role, str) else "editor"},
        },
    }]
    if page.get("parent_table") == "team":
        ops.append({"pointer": _pointer("team", page["parent_id"], space_id), "path": ["team_pages"],
                    "command": "listRemove", "args": {"id": page["id"]}})
    else:
        ops.append({"pointer": _pointer("block", page["parent_id"], space_id), "path": ["content"],
                    "command": "listRemove", "args": {"id": page["id"]}})
    ops.append({"pointer": _pointer("block", page["id"], space_id), "path": [], "command": "update",
                "args": {"parent_id": team_id, "parent_table": "team", "last_edited_time": now, "last_edited_by_id": uid}})
    mine = await space_view_of(ctx.db, uid, space_id)
    if mine:
        ops.append({"pointer": _pointer("space_view", mine["id"], space_id), "path": ["joined_teams"],
                    "command": "listAfter", "args": {"id": team_id}})
    tx = {"id": new_id(), "spaceId": space_id, "debug": {"userAction": "createTeamFromPage"}, "operations": ops}
    try:
        await apply_transactions(ctx.db, uid, [tx], ctx.client_id)
    except TransactionError as e:
        if e.status == 403:
            raise PermissionDenied("이 작업을 할 권한이 없습니다.") from None
        raise ValidationError("잘못된 요청입니다.") from None
    return {"teamId": team_id, "members": len(membership)}


@rpc("setDefaultTeams")
async def set_default_teams(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    async with ServerWrite(ctx.db, ctx.client_id) as w:
        space = await load_space(w.db, body.get("spaceId"))
        require_admin(space, uid)
        raw = body.get("teamIds")
        ids = list(dict.fromkeys(str(i) for i in raw)) if isinstance(raw, list) else []
        teams: list[dict] = []
        for tid in ids:
            t = await get_record(w.db, "team", tid)
            if t and t.get("space_id") == space["id"] and t.get("alive") is not False and not t.get("archived_by"):
                teams.append(t)
        if not teams:
            raise ValidationError("기본 팀스페이스를 하나 이상 고르세요.")
        before = set(space.get("default_team_ids") or [])
        members = list(dict.fromkeys(member_ids(space)))
        views: dict[str, dict] = {}
        now = now_ms()
        for team in teams:
            if team["id"] in before:
                continue
            have = {m.get("user_id") for m in team.get("membership") or [] if isinstance(m, dict)}
            added = [{"user_id": m, "role": "member", "added_time": now} for m in members if m not in have]
            settings = team.get("settings") if isinstance(team.get("settings"), dict) else {}
            await w.save("team", {**team, "membership": [*(team.get("membership") or []), *added],
                                  "settings": {**settings, "type": "open"}})
            for m in members:
                sv = views.get(m) or await space_view_of(w.db, m, space["id"])
                if sv and team["id"] not in (sv.get("joined_teams") or []):
                    views[m] = {**sv, "joined_teams": [*(sv.get("joined_teams") or []), team["id"]]}
        await w.save("space", {**space, "default_team_ids": [t["id"] for t in teams]})
        for sv in views.values():
            await w.save("space_view", sv)
    return {"recordMap": await w.record_map(uid)}
