"""검색 색인 쓰기: 원본 search.ts의 indexBlock·writeIndex를 PostgreSQL 표 search_index로 옮긴 것.
백링크·동기화 블록 참조 표 block_links도 같은 자리에서 쓴다(app.search.links.link_targets).

색인 표에 쓰는 곳은 이 모듈 하나뿐이다. 레코드와 같은 DB 트랜잭션에서 쓰고 커밋하지 않는다
(reindex_all만 묶음마다 커밋). 줄은 블록 레코드 하나만 보고 정한다(app.search.text.index_rows).
"""
from sqlalchemy import delete, exists, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.records.richtext import annotations_of
from app.records.store import block_links, get_records, records, search_index
from app.search.text import index_rows

INSERT_CHUNK = 1000
REINDEX_BATCH = 1000


def _group_spaces(block: dict) -> set[str]:
    """블록 속성 값의 그룹 멘션이 가리키는 공간 ID들(주석에 공간이 없으면 블록의 공간)."""
    out: set[str] = set()
    props = block.get("properties")
    for value in props.values() if isinstance(props, dict) else ():
        for d in value if isinstance(value, list) else ():
            anns = annotations_of(d) if isinstance(d, list) and d else []
            for a in anns if isinstance(anns, list) else ():
                if isinstance(a, list) and a and a[0] == "g":
                    sid = a[2] if len(a) > 2 and isinstance(a[2], str) else block.get("space_id")
                    if isinstance(sid, str):
                        out.add(sid)
    return out


async def _group_names(db: AsyncSession, blocks: list[dict]) -> dict[tuple[str, str], str]:
    space_ids = set().union(*(_group_spaces(b) for b in blocks)) if blocks else set()
    names: dict[tuple[str, str], str] = {}
    for sid, space in (await get_records(db, "space", sorted(space_ids))).items():
        settings = space.get("settings") if isinstance(space.get("settings"), dict) else {}
        groups = settings.get("groups") if isinstance(settings.get("groups"), list) else []
        for g in groups:
            if isinstance(g, dict) and isinstance(g.get("id"), str) and isinstance(g.get("name"), str):
                names[(g["id"], sid)] = f"@{g['name']}"
    return names


async def index_blocks(db: AsyncSession, blocks: list[dict]) -> None:
    """받은 블록들의 색인 줄을 지우고 다시 쓴다(지우기·넣기 모두 1,000개씩 묶음). 같은 블록은 마지막 값만 쓴다."""
    latest = {b["id"]: b for b in blocks if isinstance(b.get("id"), str)}
    if not latest:
        return
    await delete_index(db, list(latest))
    names = await _group_names(db, list(latest.values()))

    def group_name(gid: str, sid: str | None) -> str:
        return names.get((gid, sid or ""), "")

    rows = [
        {"block_id": b["id"], "kind": kind, "space_id": b.get("space_id"), "text": text}
        for b in latest.values()
        for kind, text in index_rows(b, group_name)
    ]
    for i in range(0, len(rows), INSERT_CHUNK):
        await db.execute(insert(search_index).values(rows[i : i + INSERT_CHUNK]))
    from app.search.links import link_targets  # 순환 import: records.apply → search.index → search.links → records.apply

    links = [
        {"block_id": b["id"], "kind": kind, "target_id": target}
        for b in latest.values()
        for kind, target in sorted(link_targets(b))
    ]
    for i in range(0, len(links), INSERT_CHUNK):
        await db.execute(insert(block_links).values(links[i : i + INSERT_CHUNK]))


async def delete_index(db: AsyncSession, block_ids: list[str]) -> None:
    """블록들의 색인·링크 줄을 지운다(블록을 영구 삭제하는 코드도 부르는 통로)."""
    for table in (search_index, block_links):
        for i in range(0, len(block_ids), INSERT_CHUNK):
            await db.execute(delete(table).where(table.c.block_id.in_(block_ids[i : i + INSERT_CHUNK])))


async def reindex_all(db: AsyncSession, *, batch: int = REINDEX_BATCH) -> int:
    """모든 블록을 batch개씩 다시 색인하고 묶음마다 커밋한다. 없는 블록의 줄은 지운다. 처리한 블록 수를 돌려준다."""
    for table in (search_index, block_links):
        gone = ~exists(select(1).where(records.c.tbl == "block", records.c.id == table.c.block_id))
        await db.execute(delete(table).where(gone))
    await db.commit()
    count, last = 0, ""
    while True:
        res = await db.execute(
            select(records.c.id, records.c.data)
            .where(records.c.tbl == "block", records.c.id > last)
            .order_by(records.c.id)
            .limit(batch)
        )
        page = res.all()
        if not page:
            return count
        await index_blocks(db, [r.data for r in page])
        await db.commit()
        count += len(page)
        last = page[-1].id
