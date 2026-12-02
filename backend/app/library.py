"""라이브러리 페이지 정보: 원본 litpage-ref/apps/server/src/api/modules/library.ts.

- getLibraryPageMeta: 페이지들의 사용자(만든 사람·마지막 편집자)와 부모(출처 열). 읽을 수 있는 페이지만, 한 번에 300개.
- getLibraryMeetingNotes: AI 회의록은 이 저장소에서 빠져서 늘 빈 목록이다.
"""
from typing import Any

from app.databases.common import require_user
from app.records.permissions import Lookup, effective_role
from app.records.recordmap import RecordMapBuilder
from app.rpc.registry import RpcContext, rpc


async def _add_parents(lookup: Lookup, b: dict, rm: RecordMapBuilder) -> None:
    if b.get("parent_table") == "block":
        cur = await lookup.block(b.get("parent_id"))
        for _ in range(40):
            if not cur:
                break
            await rm.add("block", cur)
            if cur.get("type") in ("page", "collection_view_page") or cur.get("parent_table") != "block":
                break
            cur = await lookup.block(cur.get("parent_id"))
    elif b.get("parent_table") == "collection":
        col = await lookup.collection(b.get("parent_id"))
        if col:
            await rm.add("collection", col)
            await rm.add("block", await lookup.block(col.get("parent_id")))
    elif b.get("parent_table") == "team":
        await rm.add("team", await lookup.get("team", b.get("parent_id")))


@rpc("getLibraryPageMeta")
async def get_library_page_meta(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    lookup = Lookup(ctx.db)
    rm = RecordMapBuilder(lookup, uid)
    ids = body.get("pageIds") if isinstance(body.get("pageIds"), list) else []
    for pid in [str(x) for x in ids[:300]]:
        b = await lookup.block(pid)
        if not b or await effective_role(lookup, pid, uid) == "none":
            continue
        await rm.add("block", b)
        await _add_parents(lookup, b, rm)
        for key in ("created_by_id", "last_edited_by_id"):
            u = await lookup.get("lit_user", b.get(key))
            if u:
                await rm.add("lit_user", u, "reader")
    return {"recordMap": rm.map}


@rpc("getLibraryMeetingNotes")
async def get_library_meeting_notes(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    # AI 회의록은 만들지 않으므로 보여 줄 페이지가 없다
    uid = require_user(ctx)
    return {"pageIds": [], "recordMap": RecordMapBuilder(Lookup(ctx.db), uid).map}
