"""빠른 찾기(Ctrl+P) RPC searchWorkspace: 원본 apps/server/src/api/modules/searchFilters.ts.

필터(제목만, 만든 사람, 페이지 안, 팀스페이스, 날짜, 보관·검증 상태)와 정렬(일치도·최근 편집·만든 날).
결과는 그 사람이 읽을 수 있는 페이지만. 검색 기록(logSearch)은 남기지 않는다(분석 화면이 생길 때).
"""
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.databases.common import require_user
from app.databases.rules import group_ids_of
from app.records.archive import is_archived
from app.records.pages import add_ancestors
from app.records.permissions import Lookup, effective_role, role_at_least, team_membership
from app.records.recordmap import RecordMapBuilder
from app.records.richtext import to_plain_text
from app.records.store import records
from app.records.verification import verification_status
from app.rpc.registry import RpcContext, rpc
from app.search.query import search_text, warm_ancestors
from app.search.text import PAGE_TYPES, like_pattern, search_terms

MAX_QUERY = 500
BROWSE_LIMIT = 2000
DB_NAME_LIMIT = 300
MAX_LIMIT = 500
DEFAULT_LIMIT = 50
QUICK_FIND_HITS = 1000
MAX_LINEAGE = 60
CONTENT_STATUSES = ("all", "all_with_archived", "verified_only", "archived_only")

Range = tuple[float | None, float | None]


@dataclass
class Filters:
    title_only: bool = False
    created_by: list[str] = field(default_factory=list)
    ancestor_ids: list[str] = field(default_factory=list)
    team_ids: list[str] = field(default_factory=list)
    last_edited: Range | None = None
    created: Range | None = None
    content_status: str = "all"


def _num(v: Any) -> float | None:
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _ids(v: Any) -> list[str]:
    return [x for x in v if isinstance(x, str)] if isinstance(v, list) else []


def _range(v: Any) -> Range | None:
    if not isinstance(v, dict):
        return None
    start, end = _num(v.get("start")), _num(v.get("end"))
    return (start, end) if start is not None or end is not None else None


def parse_filters(raw: Any) -> Filters:
    """화면 toServerFilters의 키. 모양이 틀린 값은 없는 것으로 본다."""
    f = raw if isinstance(raw, dict) else {}
    status = f.get("contentStatus")
    return Filters(
        title_only=f.get("titleOnly") is True,
        created_by=_ids(f.get("createdBy")),
        ancestor_ids=_ids(f.get("ancestorIds")),
        team_ids=_ids(f.get("teamIds")),
        last_edited=_range(f.get("lastEditedTime")),
        created=_range(f.get("createdTime")),
        content_status=status if status in CONTENT_STATUSES else "all",
    )


def has_filters(f: Filters) -> bool:
    """원본 hasFilters(제목만은 필터로 치지 않는다)."""
    return bool(f.created_by or f.ancestor_ids or f.team_ids or f.last_edited or f.created or f.content_status != "all")


def _in_range(t: Any, r: Range | None) -> bool:
    t = _num(t)
    if r is None or t is None:
        return True
    start, end = r
    return not (start is not None and t < start) and not (end is not None and t > end)


async def lineage(lookup: Lookup, b: dict) -> tuple[list[str], str | None]:
    """원본 lineage: 조상 ID들(가까운 것부터, 행이면 collection의 부모 블록으로)과 맨 위 팀 ID."""
    ids: list[str] = []
    cur: dict | None = b
    for _ in range(MAX_LINEAGE):
        if not cur:
            break
        table = cur.get("parent_table")
        if table == "block":
            cur = await lookup.block(cur.get("parent_id"))
        elif table == "collection":
            col = await lookup.collection(cur.get("parent_id"))
            cur = await lookup.block(col.get("parent_id")) if col else None
        else:
            return ids, (cur.get("parent_id") if table == "team" else None)
        if cur:
            ids.append(cur["id"])
    return ids, None


async def database_hits(db: AsyncSession, space_id: str, query: str) -> list[tuple[str, str]]:
    """원본 databaseHits: (데이터베이스 블록 ID, 이름). 모든 검색어가 collection 이름에 들어 있어야 한다."""
    terms = [t.lower() for t in search_terms(query)]
    if not terms:
        return []
    needle = max(terms, key=len)
    res = await db.execute(
        select(records.c.data)
        .where(
            records.c.tbl == "collection",
            records.c.space_id == space_id,
            records.c.data["name"].astext.ilike(like_pattern(needle), escape="\\"),
        )
        .limit(DB_NAME_LIMIT)
    )
    out = []
    for col in res.scalars():
        name = to_plain_text(col.get("name") if isinstance(col.get("name"), list) else None)
        if col.get("alive") is False or not all(t in name.lower() for t in terms):
            continue
        if isinstance(col.get("parent_id"), str):
            out.append((col["parent_id"], name))
    return out


async def hidden_from_search(lookup: Lookup, page: dict, user_id: str) -> bool:
    """원본 hiddenFromSearch: 워크스페이스 전체 권한에 "검색에서 숨김"이 붙은 페이지는, 본인·본인 그룹·본인 팀 권한이
    따로 없고 한 번도 방문하지 않았으면 결과에서 뺀다."""
    unlisted = False
    groups: set[str] | None = None
    cur: dict | None = page
    for _ in range(MAX_LINEAGE):
        if not cur:
            break
        for p in cur.get("permissions") or []:
            if not isinstance(p, dict) or p.get("role") == "none":
                continue
            kind = p.get("type")
            if kind == "user_permission" and p.get("user_id") == user_id:
                return False
            if kind == "group_permission" and p.get("group_id"):
                if groups is None:
                    groups = set(group_ids_of(await lookup.space(page.get("space_id")), user_id))
                if p["group_id"] in groups:
                    return False
            if kind == "team_permission" and p.get("team_id") and team_membership(await lookup.team(p["team_id"]), user_id):
                return False
            if kind == "space_permission" and p.get("unlisted"):
                unlisted = True
        if cur.get("permissions_unlinked"):
            break
        table = cur.get("parent_table")
        if table == "block":
            cur = await lookup.block(cur.get("parent_id"))
        elif table == "collection":
            col = await lookup.collection(cur.get("parent_id"))
            cur = await lookup.block(col.get("parent_id")) if col else None
        else:
            break
    if not unlisted:
        return False
    return await lookup.get("page_visit", f"{user_id}:{page['id']}") is None


async def _candidates(lookup: Lookup, user_id: str, space_id: str, q: str, filters: Filters) -> dict[str, dict]:
    out: dict[str, dict] = {}
    if q.strip():
        terms = [t.lower() for t in search_terms(q)]
        # 볼 수 없는 속성 값은 일치에도 하이라이트에도 쓰이지 않는다(search_text가 거른다)
        for h in await search_text(lookup, space_id, q, QUICK_FIND_HITS, user_id=user_id):
            pid = h.page_id
            # "제목만": 제목 자체에 모든 검색어가 있다(행 속성 값은 제목이 아니다)
            title_match = h.kind == "page" and h.block_id == pid and all(t in h.text.lower() for t in terms)
            prev = out.get(pid)
            if prev:
                if title_match and not prev["title_match"]:
                    prev.update(title_match=True, block_id=h.block_id, text=h.text)
                continue
            out[pid] = {"block_id": h.block_id, "text": h.text, "title_match": title_match, "score": h.score, "order": len(out)}
        for bid, name in await database_hits(lookup.db, space_id, q):
            if bid in out:
                out[bid]["title_match"] = True
            else:
                out[bid] = {"block_id": bid, "text": name, "title_match": True, "score": -1, "order": len(out)}
    elif has_filters(filters):
        # 검색어 없이 필터만: 최근 편집 순으로 페이지를 훑는다
        res = await lookup.db.execute(
            select(records.c.data)
            .where(
                records.c.tbl == "block",
                records.c.space_id == space_id,
                records.c.alive.is_(True),
                records.c.data["type"].astext.in_(sorted(PAGE_TYPES)),
            )
            .order_by(records.c.last_edited_time.desc().nulls_last())
            .limit(BROWSE_LIMIT)
        )
        for b in res.scalars():
            props = b.get("properties") if isinstance(b.get("properties"), dict) else {}
            out[b["id"]] = {"block_id": b["id"], "text": to_plain_text(props.get("title")), "title_match": True, "score": 0, "order": len(out)}
    return out


async def quick_find(lookup: Lookup, user_id: str, body: dict) -> dict:
    """원본 quickFindSearch."""
    space_id = body.get("spaceId") if isinstance(body.get("spaceId"), str) else ""
    q = (body.get("query") if isinstance(body.get("query"), str) else "")[:MAX_QUERY]
    filters = parse_filters(body.get("filters"))
    limit = max(1, min(int(_num(body.get("limit")) or DEFAULT_LIMIT), MAX_LIMIT))
    sort = body.get("sort") if isinstance(body.get("sort"), dict) else {}
    quick = body.get("source") == "quick_find"

    candidates = await _candidates(lookup, user_id, space_id, q, filters)
    # 결과 수만큼 SQL이 늘지 않게 후보 페이지·조상·collection·만든 사람을 미리 묶어 읽는다
    pages = await lookup.get_many("block", list(candidates))
    await warm_ancestors(lookup, [p for p in pages.values() if p])
    await lookup.get_many("collection", [p.get("collection_id") for p in pages.values() if p])
    await lookup.get_many("lit_user", [p.get("created_by_id") for p in pages.values() if p])

    rows: list[tuple[dict, dict, bool, str]] = []
    for pid, c in candidates.items():
        page = pages.get(pid)
        if not page or not page.get("alive"):
            continue
        archived = await is_archived(lookup, pid)
        if filters.content_status == "archived_only":
            if not archived:
                continue
        elif filters.content_status != "all_with_archived" and archived:
            continue
        col = await lookup.collection(page.get("parent_id")) if page.get("parent_table") == "collection" else None
        verification = verification_status(page, col)
        if filters.content_status == "verified_only" and verification != "verified":
            continue
        # 인라인 데이터베이스는 빠른 찾기에만 나온다(다른 화면은 열 수 있는 페이지를 기대한다)
        page_like = page.get("type") in PAGE_TYPES or page.get("parent_table") == "collection" or (
            page.get("type") == "collection_view" and quick
        )
        if not page_like or not role_at_least(await effective_role(lookup, pid, user_id), "reader"):
            continue
        if await hidden_from_search(lookup, page, user_id):
            continue
        if filters.title_only and not c["title_match"]:
            continue
        if filters.created_by and page.get("created_by_id") not in filters.created_by:
            continue
        if not _in_range(page.get("last_edited_time"), filters.last_edited) or not _in_range(page.get("created_time"), filters.created):
            continue
        if filters.ancestor_ids or filters.team_ids:
            ids, team_id = await lineage(lookup, page)
            if filters.ancestor_ids and not any(a == pid or a in ids for a in filters.ancestor_ids):
                continue
            if filters.team_ids and team_id not in filters.team_ids:
                continue
        rows.append((c, page, archived, verification))

    desc = sort.get("direction") != "asc"
    if sort.get("field") == "lastEdited":
        rows.sort(key=lambda r: _num(r[1].get("last_edited_time")) or 0, reverse=desc)
    elif sort.get("field") == "created":
        rows.sort(key=lambda r: _num(r[1].get("created_time")) or 0, reverse=desc)
    else:
        # 같은 일치도에서는 검증된 페이지가 먼저
        rows.sort(key=lambda r: (not r[0]["title_match"], r[3] != "verified", r[0]["order"]))

    rm = RecordMapBuilder(lookup, user_id)
    results = []
    for c, page, archived, verification in rows[:limit]:
        await rm.add("block", page)
        await add_ancestors(lookup, rm, page)
        if page.get("collection_id"):
            await rm.add("collection", await lookup.collection(page["collection_id"]))
        await rm.add("lit_user", await lookup.get("lit_user", page.get("created_by_id")), "reader")
        # 인라인 데이터베이스는 부모 페이지를 열고 그 블록으로 스크롤한다
        navigate: dict[str, str] = {"pageId": page["id"]}
        if page.get("type") == "collection_view" and page.get("parent_table") == "block":
            navigate = {"pageId": page.get("parent_id"), "blockId": page["id"]}
        results.append({
            "id": page["id"], "blockId": c["block_id"], "isNavigable": True, "highlight": {"text": c["text"]},
            "score": c["score"], "titleMatch": c["title_match"],
            "isDatabase": page.get("type") in ("collection_view_page", "collection_view"),
            "createdBy": page.get("created_by_id"), "createdTime": page.get("created_time"),
            "lastEditedTime": page.get("last_edited_time"), "navigate": navigate,
            **({"archived": True} if archived else {}),
            **({"verification": verification} if verification != "none" else {}),
        })
    return {"results": results, "total": len(rows), "recordMap": rm.map}


@rpc("searchWorkspace")
async def search_workspace(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    return await quick_find(Lookup(ctx.db), uid, body)
