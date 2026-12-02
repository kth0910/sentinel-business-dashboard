"""위키 만들기·되돌리기와 Home에서 만든 새 페이지 입양: 원본 api/modules/wiki.ts.

  turnIntoWiki {pageId}  ••• › 위키로 바꾸기: 페이지가 위키 데이터베이스(블록을 그대로 "홈" 보기로 쓰는
                         collection_view_page)가 되고 소유자·검증·태그·마지막 편집 속성을 얻는다. 하위 페이지는 위키
                         페이지(행)가 되고 만든 사람이 소유자다. 전체 권한, 일반 페이지만.
  undoWiki {pageId}      ••• › 위키 되돌리기: 일반 페이지로. 데이터베이스·보기·페이지 속성은 사라지고 제목은 남는다.

위키 Home에서 새로 만든 페이지도 위키 페이지가 된다. 원본은 커밋 뒤 별도 트랜잭션으로 옮겼고, 여기서는 같은
트랜잭션 안(apply.py가 guard 검사 뒤에 `adopt_wiki_pages`를 부른다)에서 옮겨 응답에 바로 담긴다.
"""
from typing import TYPE_CHECKING, Any

from app.databases.common import apply_as_user, record_map_of, require_user
from app.notifications.scheduler import cancel_job
from app.records.permissions import Lookup, effective_role, role_at_least
from app.records.store import children_of, new_id, now_ms
from app.records.verification import encode_people
from app.rpc.errors import NotFoundError, PermissionDenied, ValidationError
from app.rpc.registry import RpcContext, rpc

if TYPE_CHECKING:
    from app.records.apply import Change
    from app.records.guard import TxGuard

OWNER_PROP = "verification_owner"
VERIFICATION_PROP = "verification"
TAGS_PROP = "wiki_tags"
EDITED_PROP = "wiki_last_edited"


def _ptr(table: str, id: str, space_id: str | None) -> dict:
    return {"table": table, "id": id, "spaceId": space_id}


async def page_or_raise(lookup: Lookup, page_id: Any, uid: str, minimum: str) -> dict:
    """원본 pageOrThrow: 볼 수 없으면 404, 역할이 모자라면 403, 휴지통에 있으면 400."""
    page = await lookup.block(page_id if isinstance(page_id, str) else None)
    role = await effective_role(lookup, page["id"], uid) if page else "none"
    if not page or role == "none":
        raise NotFoundError("페이지를 찾을 수 없습니다.")
    if not role_at_least(role, minimum):
        raise PermissionDenied("전체 권한이 있어야 할 수 있습니다." if minimum == "editor" else "이 작업을 할 권한이 없습니다.")
    if not page.get("alive"):
        raise ValidationError("휴지통에서 페이지를 먼저 복원하세요.")
    return page


def is_wiki_collection(c: dict | None) -> bool:
    return bool(c and isinstance(c.get("format"), dict) and c["format"].get("is_wiki"))


async def wiki_collection_of(lookup: Lookup, b: dict | None) -> dict | None:
    """위키 블록이면 그 데이터 소스."""
    if not b or b.get("type") != "collection_view_page" or not b.get("collection_id"):
        return None
    c = await lookup.collection(b["collection_id"])
    return c if is_wiki_collection(c) and c.get("alive") is not False else None


@rpc("turnIntoWiki")
async def turn_into_wiki(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    lookup = Lookup(ctx.db)
    page = await page_or_raise(lookup, body.get("pageId"), uid, "editor")
    if page.get("type") != "page" or page.get("parent_table") == "collection":
        raise ValidationError("페이지만 위키로 바꿀 수 있습니다.")
    if page.get("is_template"):
        raise ValidationError("템플릿은 위키로 바꿀 수 없습니다.")
    sp = page.get("space_id")
    col_id, home_id, all_id, mine_id = new_id(), new_id(), new_id(), new_id()
    columns = [
        {"property": "title", "visible": True, "width": 280},
        {"property": OWNER_PROP, "visible": True, "width": 160},
        {"property": VERIFICATION_PROP, "visible": True, "width": 180},
        {"property": TAGS_PROP, "visible": True, "width": 180},
        {"property": EDITED_PROP, "visible": True, "width": 200},
    ]
    base = {"parent_id": page["id"], "parent_table": "block", "alive": True, "space_id": sp}
    icon = (page.get("format") or {}).get("page_icon")
    col = {
        "id": col_id, **base, "name": (page.get("properties") or {}).get("title") or [],
        "schema": {
            "title": {"name": "페이지", "type": "title"},
            OWNER_PROP: {"name": "소유자", "type": "person"},
            VERIFICATION_PROP: {"name": "검증", "type": "verification", "verifier_property": OWNER_PROP},
            TAGS_PROP: {"name": "태그", "type": "multi_select", "options": []},
            EDITED_PROP: {"name": "마지막 편집", "type": "last_edited_time"},
        },
        "format": {"is_wiki": True, "wiki_created_time": now_ms(), "wiki_created_by": uid},
    }
    if icon:
        col["icon"] = icon
    mine_filter = {"id": new_id(), "filter": {"property": OWNER_PROP, "filter": {
        "operator": "person_contains", "value": {"type": "relative", "value": "me"}}}}
    ops: list[dict] = [
        {"pointer": _ptr("collection", col_id, sp), "path": [], "command": "set", "args": col},
        {"pointer": _ptr("collection_view", home_id, sp), "path": [], "command": "set",
         "args": {"id": home_id, **base, "type": "page", "name": "홈", "format": {}}},
        {"pointer": _ptr("collection_view", all_id, sp), "path": [], "command": "set",
         "args": {"id": all_id, **base, "type": "table", "name": "모든 페이지", "format": {"table_properties": columns, "table_wrap": True}}},
        {"pointer": _ptr("collection_view", mine_id, sp), "path": [], "command": "set",
         "args": {"id": mine_id, **base, "type": "table", "name": "내가 관리하는 페이지",
                  "format": {"table_properties": columns, "table_wrap": True, "property_filters": [mine_filter]}}},
        {"pointer": _ptr("block", page["id"], sp), "path": [], "command": "update",
         "args": {"type": "collection_view_page", "collection_id": col_id, "view_ids": [home_id, all_id, mine_id]}},
    ]
    # 하위 페이지는 위키 페이지(행)가 되고 만든 사람이 소유자다. 홈에서는 제자리에 그대로 있다.
    for cid in page.get("content") or []:
        child = await lookup.block(cid)
        if not child or child.get("type") != "page" or child.get("alive") is False:
            continue
        owners = encode_people([child["created_by_id"]]) if child.get("created_by_id") else None
        props = {**(child.get("properties") or {}), **({OWNER_PROP: owners} if owners else {})}
        ops.append({"pointer": _ptr("block", child["id"], sp), "path": [], "command": "update",
                    "args": {"parent_id": col_id, "parent_table": "collection", "properties": props}})
    changes = await apply_as_user(ctx, uid, sp, ops)
    return {"collectionId": col_id, "viewIds": [home_id, all_id, mine_id], "recordMap": await record_map_of(ctx.db, uid, changes)}


@rpc("undoWiki")
async def undo_wiki(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    lookup = Lookup(ctx.db)
    page = await page_or_raise(lookup, body.get("pageId"), uid, "editor")
    col = await wiki_collection_of(lookup, page)
    if not col:
        raise ValidationError("위키가 아닌 페이지입니다.")
    sp = page.get("space_id")
    content = list(page.get("content") or [])
    ops: list[dict] = []
    for row in await children_of(ctx.db, "block", col["id"]):
        if row.get("parent_table") != "collection":
            continue
        # 페이지 속성은 사라지고 제목은 남는다
        ops.append({"pointer": _ptr("block", row["id"], sp), "path": [], "command": "update",
                    "args": {"parent_id": page["id"], "parent_table": "block",
                             "properties": {"title": (row.get("properties") or {}).get("title") or []}}})
        if row.get("alive") and row["id"] not in content:
            content.append(row["id"])
        await cancel_job(ctx.db, f"verification:{row['id']}")  # 아래 쓰기와 같은 트랜잭션으로 커밋된다
    for vid in page.get("view_ids") or []:
        if await lookup.get("collection_view", vid):
            ops.append({"pointer": _ptr("collection_view", vid, sp), "path": [], "command": "update", "args": {"alive": False}})
    ops.append({"pointer": _ptr("collection", col["id"], sp), "path": [], "command": "update", "args": {"alive": False}})
    title = col.get("name") or (page.get("properties") or {}).get("title") or []
    ops.append({"pointer": _ptr("block", page["id"], sp), "path": [], "command": "update", "args": {
        "type": "page", "collection_id": None, "view_ids": None, "content": content,
        "properties": {**(page.get("properties") or {}), "title": title}}})
    changes = await apply_as_user(ctx, uid, sp, ops)
    return {"recordMap": await record_map_of(ctx.db, uid, changes)}


async def adopt_wiki_pages(lookup: Lookup, guard: "TxGuard", user_id: str, changed: "dict[str, Change]") -> None:
    """이번 호출에서 위키 홈(위키 블록 바로 아래)에 만든 페이지를 위키 페이지(행)로 옮기고 만든 사람을 소유자로 한다.
    그 위키에 행을 더할 수 없는 사람이 만든 페이지는 그대로 둔다(guard 검사는 이미 끝났다)."""
    from app.databases.dbaccess import can_add_database_rows

    for key in list(guard.created):
        ch = changed.get(key)
        if not ch or ch.table != "block":
            continue
        r = ch.record
        if r.get("type") != "page" or r.get("parent_table") != "block" or not r.get("alive"):
            continue
        col = await wiki_collection_of(lookup, await lookup.block(r.get("parent_id")))
        if not col or not await can_add_database_rows(guard, col):
            continue
        owner = encode_people([r.get("created_by_id") or user_id])
        r["parent_id"] = col["id"]
        r["parent_table"] = "collection"
        r["properties"] = {**(r.get("properties") or {}), OWNER_PROP: owner}
        lookup.override("block", r)
