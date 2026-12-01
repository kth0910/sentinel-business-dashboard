"""권한 그룹 RPC(원본 api/modules/workspace.ts createGroup, updateGroup, deleteGroup).

그룹은 `space.settings.groups`에 `{id, name, member_ids, owner_ids, created_time, created_by_id}`로 들어 있고,
이 RPC만 쓸 수 있다(applyChanges로는 못 바꾼다).
"""
from typing import Any

from app.files.access import require_readable_files
from app.members.common import load_space, member_ids, require_member, require_user
from app.records.permissions import Lookup, is_space_admin
from app.records.serverwrite import ServerWrite
from app.records.store import new_id, now_ms
from app.rpc.errors import NotFoundError, PermissionDenied, ValidationError
from app.rpc.registry import RpcContext, rpc

NAME_REQUIRED = "그룹 이름을 입력하세요."


def _settings(space: dict) -> dict:
    s = space.get("settings")
    return s if isinstance(s, dict) else {}


def _groups(space: dict) -> list[dict]:
    g = _settings(space).get("groups")
    return [x for x in g if isinstance(x, dict)] if isinstance(g, list) else []


def _ids(raw: Any) -> list[str]:
    """문자열 ID 목록(중복 제거, 순서 유지)."""
    if not isinstance(raw, list):
        return []
    return list(dict.fromkeys(str(x) for x in raw))


def _clean_name(raw: Any) -> str:
    name = ("" if raw is None else str(raw)).strip()[:100]
    if not name:
        raise ValidationError(NAME_REQUIRED)
    return name


def _group_owner_ids(g: dict) -> list[str]:
    owner_ids = g.get("owner_ids")
    if owner_ids is None:
        return [g["created_by_id"]] if g.get("created_by_id") else []
    return owner_ids if isinstance(owner_ids, list) else []


def _find_group(space: dict, group_id: Any) -> dict:
    g = next((x for x in _groups(space) if x.get("id") == group_id), None)
    if g is None:
        raise NotFoundError("그룹을 찾을 수 없습니다.")
    return g


def _require_group_manager(space: dict, g: dict, uid: str) -> None:
    if not is_space_admin(space, uid) and uid not in _group_owner_ids(g):
        raise PermissionDenied("그룹 소유자와 워크스페이스 관리자만 이 그룹을 관리할 수 있습니다.")


async def _save_groups(w: ServerWrite, space: dict, groups: list[dict]) -> None:
    await w.save("space", {**space, "settings": {**_settings(space), "groups": groups}})


@rpc("createGroup")
async def create_group(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    async with ServerWrite(ctx.db) as w:
        space = await load_space(w.db, body.get("spaceId"))
        require_member(space, uid)
        if _settings(space).get("restrict_group_creation") and not is_space_admin(space, uid):
            raise PermissionDenied("워크스페이스 소유자와 멤버 관리자만 권한 그룹을 추가할 수 있습니다.")
        name = _clean_name(body.get("name"))
        # 그룹 이름은 서버 쓰기로 space에 들어가 참조 기록을 검사하지 않는다: 읽을 수 없는 파일 주소는 먼저 거절
        await require_readable_files(Lookup(w.db), name, uid)
        members = set(member_ids(space))
        group = {
            "id": new_id(), "name": name,
            "member_ids": [i for i in _ids(body.get("memberIds")) if i in members],
            "owner_ids": [uid], "created_time": now_ms(), "created_by_id": uid,
        }
        await _save_groups(w, space, [*_groups(space), group])
    return {"group": group, "recordMap": await w.record_map(uid)}


@rpc("updateGroup")
async def update_group(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    async with ServerWrite(ctx.db) as w:
        space = await load_space(w.db, body.get("spaceId"))
        require_member(space, uid)
        g = _find_group(space, body.get("groupId"))
        _require_group_manager(space, g, uid)
        members = set(member_ids(space))
        nxt = {**g}
        if body.get("name") is not None:
            nxt["name"] = _clean_name(body["name"])
            await require_readable_files(Lookup(w.db), nxt["name"], uid)
        if isinstance(body.get("memberIds"), list):
            nxt["member_ids"] = [i for i in _ids(body["memberIds"]) if i in members]
        if isinstance(body.get("ownerIds"), list):
            nxt["owner_ids"] = [
                i for i in _ids(body["ownerIds"])
                if (i in members and i in (nxt.get("member_ids") or [])) or i == uid
            ]
        await _save_groups(w, space, [nxt if x.get("id") == g["id"] else x for x in _groups(space)])
    return {"group": nxt, "recordMap": await w.record_map(uid)}


@rpc("deleteGroup")
async def delete_group(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    async with ServerWrite(ctx.db) as w:
        space = await load_space(w.db, body.get("spaceId"))
        require_member(space, uid)
        g = _find_group(space, body.get("groupId"))
        _require_group_manager(space, g, uid)
        await _save_groups(w, space, [x for x in _groups(space) if x.get("id") != g["id"]])
    return {"recordMap": await w.record_map(uid)}
