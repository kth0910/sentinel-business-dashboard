"""블록·데이터베이스 복제 RPC: 원본 api/handlers.ts의 duplicateBlock, api/modules/move.ts의 duplicateDatabase.

트리 복사는 `copy.TreeCopier`가 하고(새 ID, 데이터베이스는 새 데이터 소스·보기, 행·템플릿, 복사본끼리 참조 바꾸기,
댓글·공유는 남김), 쓰기는 `apply_as_user` 한 번(권한 검사 포함, 출처 없이 방송)으로 한다.
"""
from typing import Any

from app.databases.budget import spend_copy_budget
from app.databases.common import apply_as_user, record_map_of, require_user
from app.databases.copy import CopyTooLarge, TreeCopier
from app.databases.rules import DATABASE_BLOCK_TYPES, UNTITLED
from app.records.permissions import Lookup, effective_role, is_space_member, role_at_least
from app.records.richtext import to_plain_text
from app.records.seed import space_view_of
from app.rpc.errors import NotFoundError, PayloadTooLargeError, PermissionDenied, ValidationError
from app.rpc.registry import RpcContext, rpc

TOO_LARGE = "너무 커서 복제할 수 없습니다."
PAGE_TYPES = ("page", "collection_view_page")


def _plain(rt: Any) -> str:
    """리치 텍스트의 글자(모양이 잘못된 값은 빈 글자)."""
    try:
        return to_plain_text(rt) if isinstance(rt, list) else ""
    except (TypeError, IndexError, KeyError):
        return ""


def _str(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


async def _copy_tree(copier: TreeCopier, src: dict, parent_id: Any, parent_table: Any, extra: dict) -> tuple[str, list[tuple[str, dict]]]:
    try:
        nid = await copier.block(src, parent_id, parent_table, extra)
    except CopyTooLarge:
        raise PayloadTooLargeError(TOO_LARGE) from None
    spend_copy_budget(copier.user_id, copier.count)  # 쓰기 전에: 넘으면 아무것도 저장하지 않는다
    return nid, list(copier.finish().values())


def _set_ops(records: list[tuple[str, dict]], space_id: str | None) -> list[dict]:
    return [{"pointer": {"table": t, "id": r["id"], "spaceId": space_id}, "path": [], "command": "set", "args": r}
            for t, r in records]


async def _placement_op(ctx: RpcContext, uid: str, src: dict, parent_id: Any, parent_table: Any, nid: str,
                        after: str) -> dict | None:
    """복사본을 부모의 목록에 넣는 연산(원본 바로 뒤). 데이터 소스 아래(템플릿)는 화면이 직접 넣는다."""
    space_id = src.get("space_id")
    args = {"id": nid, "after": after}
    if parent_table == "block":
        return {"pointer": {"table": "block", "id": parent_id, "spaceId": space_id}, "path": ["content"],
                "command": "listAfter", "args": args}
    if parent_table == "team":
        return {"pointer": {"table": "team", "id": parent_id, "spaceId": space_id}, "path": ["team_pages"],
                "command": "listAfter", "args": args}
    if parent_table == "space":
        # 본인 개인 페이지면 개인 목록에, 아니면 워크스페이스 목록에
        sv = await space_view_of(ctx.db, uid, space_id) if space_id else None
        if not sv:
            return None
        if src["id"] in (sv.get("private_pages") or []):
            return {"pointer": {"table": "space_view", "id": sv["id"], "spaceId": space_id}, "path": ["private_pages"],
                    "command": "listAfter", "args": {"id": nid, "after": src["id"]}}
        return {"pointer": {"table": "space", "id": parent_id, "spaceId": space_id}, "path": ["pages"],
                "command": "listAfter", "args": {"id": nid, "after": src["id"]}}
    return None


@rpc("duplicateBlock")
async def duplicate_block(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """블록(과 하위 트리)을 복제한다. 부모를 주지 않으면 원래 부모 아래, 원본 바로 뒤에 놓는다."""
    uid = require_user(ctx)
    lookup = Lookup(ctx.db)
    src = await lookup.block(_str(body.get("blockId")))
    if not src or await effective_role(lookup, src["id"], uid) == "none":
        raise NotFoundError("페이지를 찾을 수 없습니다.")
    parent_table = _str(body.get("parentTable")) or src.get("parent_table")
    parent_id = _str(body.get("parentId")) or src.get("parent_id")
    # 공간·팀 직속(그리고 데이터 소스 아래)으로 복사하면 원래 공유를 유지한다(원본 pTable !== 'block')
    perms = src.get("permissions")
    extra = {"permissions": perms} if perms and parent_table != "block" else {}
    copier = TreeCopier(lookup, uid, src.get("space_id") or "", rows=True)
    nid, records = await _copy_tree(copier, src, parent_id, parent_table, extra)
    if src.get("type") in PAGE_TYPES:
        top = copier.out[f"block:{nid}"][1]
        props = top.get("properties") if isinstance(top.get("properties"), dict) else {}
        top["properties"] = {**props, "title": [[f"{_plain(props.get('title'))} (1)"]]}
    ops = _set_ops(records, src.get("space_id"))
    place = await _placement_op(ctx, uid, src, parent_id, parent_table, nid, _str(body.get("afterId")) or src["id"])
    if place:
        ops.append(place)
    await apply_as_user(ctx, uid, src.get("space_id"), ops)
    return {"blockId": nid}


@rpc("duplicateDatabase")
async def duplicate_database(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """데이터베이스 ••• › 복제(내용 포함 / 내용 없이): 같은 자리, 원본 바로 뒤에 복사본을 만든다.
    내용 없이는 속성·보기·템플릿만 복사하고 행은 복사하지 않는다."""
    uid = require_user(ctx)
    lookup = Lookup(ctx.db)
    src = await lookup.block(_str(body.get("blockId")))
    if not src or not src.get("alive") or await effective_role(lookup, src["id"], uid) == "none":
        raise NotFoundError("데이터베이스를 찾을 수 없습니다.")
    if src.get("type") not in DATABASE_BLOCK_TYPES:
        raise ValidationError("데이터베이스가 아닙니다.")
    parent_table, parent_id = src.get("parent_table"), src.get("parent_id")
    # 같은 부모가 이 사람의 새 블록을 받아야 한다
    if parent_table == "block":
        parent_ok = role_at_least(await effective_role(lookup, parent_id, uid), "read_and_write") if isinstance(parent_id, str) else False
    elif parent_table == "team":
        parent_ok = True
    elif parent_table == "space":
        parent_ok = is_space_member(await lookup.space(src.get("space_id")), uid)
    else:
        parent_ok = False
    if not parent_ok:
        raise PermissionDenied("여기에는 페이지를 추가할 수 없습니다.")
    extra = {"permissions": src["permissions"]} if parent_table == "space" and "permissions" in src else {}
    copier = TreeCopier(lookup, uid, src.get("space_id") or "", rows=body.get("withContent") is not False)
    nid, records = await _copy_tree(copier, src, parent_id, parent_table, extra)
    # 복사본 데이터 소스 이름에 " (1)"
    for table, rec in records:
        if table == "collection" and rec.get("parent_id") == nid:
            rec["name"] = [[f"{_plain(rec.get('name')) or UNTITLED} (1)"]]
            break
    ops = _set_ops(records, src.get("space_id"))
    place = await _placement_op(ctx, uid, src, parent_id, parent_table, nid, src["id"])
    if place:
        ops.append(place)
    changes = await apply_as_user(ctx, uid, src.get("space_id"), ops)
    return {"blockId": nid, "recordMap": await record_map_of(ctx.db, uid, changes)}
