"""검색 조회: 원본 search.ts의 searchText·termHits·propertyHitFilter·pageIdOf.

색인 줄에는 페이지 ID·속성 종류·권한이 없으므로 조회할 때 계산한다. 조상은 단계별로 묶어 읽어(warm_ancestors)
결과 수만큼 SQL이 늘지 않게 한다. 페이지 권한은 부르는 쪽(빠른 찾기 등)이 따로 확인한다.
"""
from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.databases.propaccess import can_see_row_value
from app.databases.rules import has_property_rule
from app.records.permissions import Lookup
from app.records.store import search_index
from app.search.text import UNSEARCHED_TYPES, is_page_like, like_pattern, search_terms

MAX_TERM_HITS = 1000
MAX_WALK_LEVELS = 60


@dataclass(frozen=True)
class Hit:
    block_id: str
    page_id: str
    kind: str
    text: str
    score: float = 0


async def warm_ancestors(lookup: Lookup, blocks: Iterable[dict]) -> None:
    """부모를 단계별로 묶어 읽어 lookup 캐시를 채운다(블록·collection·팀·공간, 단계마다 표당 SQL 한 번)."""
    seen: set[str] = set()
    frontier = [b for b in blocks if b]
    for _ in range(MAX_WALK_LEVELS):
        wanted: dict[str, list[str]] = {"block": [], "collection": [], "team": [], "space": []}
        for b in frontier:
            bid = b.get("id")
            if not isinstance(bid, str) or bid in seen:
                continue
            seen.add(bid)
            table, pid = b.get("parent_table"), b.get("parent_id")
            if isinstance(pid, str) and table in wanted:
                wanted[table].append(pid)
        if wanted["collection"]:
            cols = await lookup.get_many("collection", wanted["collection"])
            for c in cols.values():
                if c and c.get("parent_table") == "block":
                    wanted["block"].append(c.get("parent_id"))
        for table in ("team", "space"):
            if wanted[table]:
                await lookup.get_many(table, wanted[table])
        if not wanted["block"]:
            return
        frontier = [b for b in (await lookup.get_many("block", wanted["block"])).values() if b]


async def page_ids_of(lookup: Lookup, block_ids: list[str]) -> dict[str, str]:
    """원본 pageIdOf: 블록이 속한 페이지 ID. 없는 블록은 결과에 없다."""
    found = await lookup.get_many("block", block_ids)
    await warm_ancestors(lookup, [b for b in found.values() if b])
    out: dict[str, str] = {}
    for bid, b in found.items():
        if not b:
            continue
        out[bid] = bid  # 부모가 없거나 순환이면 시작 블록
        cur, seen = b, set()
        while cur and cur["id"] not in seen:
            seen.add(cur["id"])
            if is_page_like(cur) or cur.get("parent_table") != "block":
                out[bid] = cur["id"]
                break
            cur = await lookup.block(cur.get("parent_id"))
    return out


async def term_rows(db: AsyncSession, space_id: str, term: str, limit: int) -> list[tuple[str, str, str]]:
    """원본 termHits: (block_id, kind, text). 제목 줄 → 검색어 그 자체인 글 → 짧은 글 순."""
    t = search_index.c
    res = await db.execute(
        select(t.block_id, t.kind, t.text)
        .where(t.space_id == space_id, t.text.ilike(like_pattern(term), escape="\\"))
        .order_by((t.kind == "page").desc(), (func.lower(t.text) == func.lower(term)).desc(), func.length(t.text), t.block_id)
        .limit(limit)
    )
    return [tuple(r) for r in res]


async def hit_visible(lookup: Lookup, block_id: str, kind: str, user_id: str | None) -> bool:
    """원본 propertyHitFilter: 행 속성 값 줄은 지금 스키마에 있고, 검색하는 종류이고, 그 사람이 값을 볼 수 있을 때만."""
    if not kind.startswith("prop:"):
        return True
    key = ("search_hit_visible", block_id, kind, user_id)
    if key in lookup.memo:
        return lookup.memo[key]
    prop_id = kind[5:]
    ok = False
    row = await lookup.block(block_id)
    if row and row.get("parent_table") == "collection":
        col = await lookup.collection(row.get("parent_id"))
        schema = col.get("schema") if col and isinstance(col.get("schema"), dict) else {}
        prop = schema.get(prop_id)
        if isinstance(prop, dict) and prop.get("type") not in UNSEARCHED_TYPES:
            if not has_property_rule(prop):
                ok = True
            elif user_id:
                ok = await can_see_row_value(lookup, row, prop_id, user_id)
    lookup.memo[key] = ok
    return ok


async def _term_hits(lookup: Lookup, space_id: str, term: str, limit: int, user_id: str | None) -> list[Hit]:
    rows = await term_rows(lookup.db, space_id, term, limit)
    pages = await page_ids_of(lookup, [r[0] for r in rows])
    # 행 속성 줄의 collection을 한 번에 읽어 둔다(행 블록은 page_ids_of가 읽었다)
    row_blocks = await lookup.get_many("block", [r[0] for r in rows if r[1].startswith("prop:")])
    await lookup.get_many("collection", [b.get("parent_id") for b in row_blocks.values() if b])
    return [
        Hit(bid, pages[bid], kind, text)
        for bid, kind, text in rows
        if bid in pages and await hit_visible(lookup, bid, kind, user_id)
    ]


async def search_text(lookup: Lookup, space_id: str, query: str, limit: int = 200, *, user_id: str | None = None) -> list[Hit]:
    """원본 searchText: 여러 검색어는 모든 검색어를 (어느 블록에서든) 담은 페이지만, 모든 검색어를 담은 줄 → 제목 줄 먼저."""
    terms = search_terms(query)
    if not terms:
        return []
    if len(terms) == 1:
        return await _term_hits(lookup, space_id, terms[0], limit, user_id)
    lists = [await _term_hits(lookup, space_id, t, max(limit, MAX_TERM_HITS), user_id) for t in terms]
    pages_per_term = [{h.page_id for h in hits} for hits in lists]
    lower = [t.lower() for t in terms]
    out: list[tuple[bool, bool, int, Hit]] = []
    seen: set[tuple[str, str]] = set()
    for hits in lists:
        for h in hits:
            key = (h.block_id, h.kind)
            if key in seen or not all(h.page_id in s for s in pages_per_term):
                continue
            seen.add(key)
            text = h.text.lower()
            out.append((all(t in text for t in lower), h.kind == "page", len(out), h))
    out.sort(key=lambda x: (not x[0], not x[1], x[2]))
    return [x[3] for x in out[:limit]]
