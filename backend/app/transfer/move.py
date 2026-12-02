"""다른 워크스페이스로 옮기기: 원본 api/modules/move.ts의 getMoveTargets·duplicateToSpace(duplicateDatabase는
app.databases.duplicate에 있다).

페이지는 워크스페이스 사이를 옮길 수 없어 복제한다("페이지가 옮겨지지 않고 복제됩니다"). 복사는 `TreeCopier`(블록
복제와 같은 규칙: 볼 수 없는 하위 페이지·행·속성 값은 두고 가고, 댓글·공유·보관·검증 상태는 원본에 남김)로 하고
대상 공간 ID를 붙여 `apply_as_user` 한 번으로 쓴다(대상 자리의 guard 검사 포함).
"""
from typing import Any

from app.databases.budget import spend_copy_budget
from app.databases.common import apply_as_user, record_map_of, require_user
from app.databases.copy import CopyTooLarge, TreeCopier
from app.records.permissions import Lookup, effective_role, is_space_member, role_at_least
from app.records.recordmap import RecordMapBuilder
from app.records.seed import space_view_of
from app.records.store import now_ms
from app.rpc.errors import NotFoundError, PayloadTooLargeError, PermissionDenied, ValidationError
from app.rpc.registry import RpcContext, rpc

MAX_PAGES = 50
MAX_BLOCKS = 20_000
PAGE_TYPES = ("page", "collection_view_page")
NOT_MEMBER = "이 워크스페이스의 멤버가 아닙니다."
TOO_LARGE = "페이지가 너무 커서 복제할 수 없습니다."


def _str(v: Any) -> str:
    return v if isinstance(v, str) else ""


def _team_ok(team: dict | None, space_id: str) -> bool:
    return bool(team) and team.get("space_id") == space_id and team.get("alive") is not False and not team.get("archived_by")


@rpc("getMoveTargets")
async def get_move_targets(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """다른 워크스페이스의 옮길 자리: 내 개인 공간과 참여한 팀스페이스."""
    uid = require_user(ctx)
    lookup = Lookup(ctx.db)
    space = await lookup.space(_str(body.get("spaceId")))
    if not space or not is_space_member(space, uid):
        raise PermissionDenied(NOT_MEMBER)
    sv = await space_view_of(ctx.db, uid, space["id"])
    rm = RecordMapBuilder(lookup, uid)
    await rm.add("space", space)
    if sv:
        await rm.add("space_view", sv)
    teams = []
    for tid in (sv or {}).get("joined_teams") or []:
        team = await lookup.team(tid) if isinstance(tid, str) else None
        if _team_ok(team, space["id"]):
            teams.append(team)
            await rm.add("team", team)
    return {"spaceId": space["id"], "teamIds": [t["id"] for t in teams], "recordMap": rm.map}


async def _destination(ctx: RpcContext, lookup: Lookup, uid: str, target: dict, parent: Any) -> tuple[str, str, dict | None]:
    """(부모 ID, 부모 표, 내 space_view). 넣을 수 없는 자리면 403·404."""
    parent = parent if isinstance(parent, dict) else {}
    sv = await space_view_of(ctx.db, uid, target["id"])
    kind = parent.get("kind")
    if kind == "team":
        team = await lookup.team(_str(parent.get("teamId")))
        if not _team_ok(team, target["id"]):
            raise NotFoundError("팀스페이스를 찾을 수 없습니다.")
        member = any(isinstance(m, dict) and m.get("user_id") == uid for m in team.get("membership") or [])
        if not member and ((team.get("settings") or {}).get("type") or "open") != "open":
            raise PermissionDenied("먼저 이 팀스페이스에 참여하세요.")
        return team["id"], "team", sv
    if kind == "page":
        page = await lookup.block(_str(parent.get("pageId")))
        if (not page or page.get("space_id") != target["id"] or not page.get("alive")
                or not role_at_least(await effective_role(lookup, page["id"], uid), "read_and_write")):
            raise PermissionDenied("여기에는 페이지를 추가할 수 없습니다.")
        return page["id"], "block", sv
    if not sv:
        raise NotFoundError("워크스페이스 보기를 찾을 수 없습니다.")
    return target["id"], "space", sv


@rpc("duplicateToSpace")
async def duplicate_to_space(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """페이지들을 다른 워크스페이스의 개인 공간·팀스페이스·페이지 아래로 복제한다."""
    uid = require_user(ctx)
    lookup = Lookup(ctx.db)
    target = await lookup.space(_str(body.get("spaceId")))
    if not target or not is_space_member(target, uid):
        raise PermissionDenied(NOT_MEMBER)
    raw = body.get("blockIds")
    ids = list(dict.fromkeys(x for x in (raw if isinstance(raw, list) else []) if isinstance(x, str) and x))[:MAX_PAGES]
    if not ids:
        raise ValidationError("복제할 페이지를 고르세요.")
    sources: list[dict] = []
    for bid in ids:
        src = await lookup.block(bid)
        role = await effective_role(lookup, bid, uid) if src else "none"
        if not src or not src.get("alive") or role == "none":
            raise NotFoundError("페이지를 찾을 수 없습니다.")
        if src.get("space_id") == target["id"]:
            raise ValidationError("같은 워크스페이스 안에서는 옮기기를 쓰세요.")
        if role != "editor":
            raise PermissionDenied("옮기려면 이 페이지의 전체 권한이 필요합니다.")
        if src.get("type") not in PAGE_TYPES:
            raise ValidationError("페이지만 다른 워크스페이스로 복제할 수 있습니다.")
        home = await lookup.space(src.get("space_id"))
        if ((home or {}).get("settings") or {}).get("disable_move_to_space"):
            raise PermissionDenied("이 워크스페이스에서는 페이지를 다른 워크스페이스로 옮길 수 없습니다.")
        sources.append(src)
    parent_id, parent_table, sv = await _destination(ctx, lookup, uid, target, body.get("parent"))
    copier = TreeCopier(lookup, uid, target["id"], rows=True, max_blocks=MAX_BLOCKS)
    roots: list[str] = []
    for src in sources:
        extra = ({"permissions": [{"type": "user_permission", "role": "editor", "user_id": uid, "added_timestamp": now_ms()}]}
                 if parent_table == "space" else {})
        try:
            roots.append(await copier.block(src, parent_id, parent_table, extra))
        except CopyTooLarge:
            raise PayloadTooLargeError(TOO_LARGE) from None
    spend_copy_budget(uid, copier.count)  # 쓰기 전에: 넘으면 아무것도 저장하지 않는다
    space_id = target["id"]
    ops = [{"pointer": {"table": t, "id": r["id"], "spaceId": space_id}, "path": [], "command": "set", "args": r}
           for t, r in copier.finish().values()]
    if parent_table == "space":
        # 개인 공간 맨 위에, 고른 순서대로
        for rid in reversed(roots):
            ops.append({"pointer": {"table": "space_view", "id": sv["id"], "spaceId": space_id}, "path": ["private_pages"],
                        "command": "listBefore", "args": {"id": rid}})
    else:
        path = ["team_pages"] if parent_table == "team" else ["content"]
        for rid in roots:
            ops.append({"pointer": {"table": parent_table, "id": parent_id, "spaceId": space_id}, "path": path,
                        "command": "listAfter", "args": {"id": rid}})
    changes = await apply_as_user(ctx, uid, space_id, ops)
    return {"blockIds": roots, "spaceId": space_id, "domain": target.get("domain"),
            "recordMap": await record_map_of(ctx.db, uid, changes)}
