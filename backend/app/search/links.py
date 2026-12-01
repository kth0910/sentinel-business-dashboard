"""백링크와 동기화 블록 참조: 원본 api/handlers.ts listBacklinks, api/modules/blocks.ts getTransclusionReferences.

원본은 레코드 JSON 전체를 LIKE로 훑는다. 여기서는 색인 자리(app.search.index)에서 블록마다 가리키는 대상을
표 block_links에 써 두고 그 표로 찾는다(살아 있는 블록만 담는다).
"""
import re
from typing import Any

from sqlalchemy import select

from app.databases.common import require_user
from app.records.pages import add_ancestors
from app.records.permissions import Lookup, effective_role
from app.records.recordmap import RecordMapBuilder
from app.records.store import block_links
from app.rpc.errors import PermissionDenied
from app.rpc.registry import RpcContext, rpc
from app.search.query import MAX_WALK_LEVELS, warm_ancestors

ID_RE = re.compile(r"^[\w-]{1,64}$")
MAX_LINKS = 2000


def _page_refs(value: Any, out: set[tuple[str, str]]) -> None:
    """JSON 어디든 ["p", <id>, ...] 모양(페이지 멘션, [[ 링크, 관계 값)."""
    if isinstance(value, list):
        if len(value) > 1 and value[0] == "p" and isinstance(value[1], str) and ID_RE.match(value[1]):
            out.add(("page", value[1]))
        for v in value:
            _page_refs(v, out)
    elif isinstance(value, dict):
        for v in value.values():
            _page_refs(v, out)


def link_targets(block: dict) -> set[tuple[str, str]]:
    """블록이 가리키는 (kind, 대상 ID): 페이지 참조는 "page", 동기화 블록 복사본은 "sync"."""
    if block.get("alive") is not True:
        return set()
    out: set[tuple[str, str]] = set()
    _page_refs(block, out)
    if block.get("type") == "transclusion_reference":
        fmt = block.get("format") if isinstance(block.get("format"), dict) else {}
        ptr = fmt.get("transclusion_reference_pointer")
        target = ptr.get("id") if isinstance(ptr, dict) else None
        if isinstance(target, str) and ID_RE.match(target):
            out.add(("sync", target))
    return out


async def _linking_blocks(lookup: Lookup, kind: str, target_id: str) -> list[dict]:
    res = await lookup.db.execute(
        select(block_links.c.block_id)
        .where(block_links.c.target_id == target_id, block_links.c.kind == kind)
        .order_by(block_links.c.block_id)
        .limit(MAX_LINKS)
    )
    found = await lookup.get_many("block", list(res.scalars()))
    blocks = [b for b in found.values() if b and b.get("alive")]
    await warm_ancestors(lookup, blocks)
    return blocks


@rpc("listBacklinks")
async def list_backlinks(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    block = body.get("block")
    bid = block.get("id") if isinstance(block, dict) else None
    lookup = Lookup(ctx.db)
    if not isinstance(bid, str) or not ID_RE.match(bid) or await effective_role(lookup, bid, uid) == "none":
        return {"backlinks": [], "recordMap": {}}
    rm = RecordMapBuilder(lookup, uid)
    backlinks = []
    for b in await _linking_blocks(lookup, "page", bid):
        if await effective_role(lookup, b["id"], uid) == "none":
            continue
        await rm.add("block", b)
        await add_ancestors(lookup, rm, b)
        backlinks.append({"block_id": b["id"], "mentioned_from": {"type": "block_id", "block_id": b["id"]}})
    return {"backlinks": backlinks, "recordMap": rm.map}


@rpc("getTransclusionReferences")
async def get_transclusion_references(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    bid = body.get("blockId")
    lookup = Lookup(ctx.db)
    # 방금 만든 원본은 아직 저장되지 않았을 수 있다: 복사본도 있을 수 없으니 빈 응답
    if not isinstance(bid, str) or not await lookup.block(bid):
        return {"references": [], "recordMap": {}}
    if await effective_role(lookup, bid, uid) == "none":
        raise PermissionDenied("이 블록을 볼 권한이 없습니다.")
    if not ID_RE.match(bid):
        return {"references": [], "recordMap": {}}
    rm = RecordMapBuilder(lookup, uid)
    references = []
    for b in await _linking_blocks(lookup, "sync", bid):
        if await effective_role(lookup, b["id"], uid) == "none":
            continue
        # 복사본이 들어 있는 페이지까지 올라간다
        cur: dict | None = b
        for _ in range(MAX_WALK_LEVELS):
            if not cur or cur.get("parent_table") != "block" or cur.get("type") in ("page", "collection_view_page"):
                break
            cur = await lookup.block(cur.get("parent_id"))
        if not cur or not cur.get("alive"):
            continue
        await rm.add("block", b)
        await rm.add("block", cur)
        references.append({"id": b["id"], "pageId": cur["id"]})
    return {"references": references, "recordMap": rm.map}
