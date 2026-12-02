"""페이지 버전 만들기: 원본 apps/server/src/history.ts의 serializePage·serializeDatabases·historyPageOf·snapshotBlocks와
api/modules/pages.ts의 contentKey를 옮긴 것.

버전 = 페이지의 살아 있는 하위 블록(하위 페이지 안으로는 내려가지 않음) + 페이지가 보여 주는 데이터베이스(보기, 이 페이지가
가진 데이터 소스면 그 속성과 행 1,000개까지의 속성 값 — 행 본문 제외). `content`는 클라이언트가 쓸 수 있으므로 부모를
되가리키는 블록만 자식으로 인정한다. 블록은 단계마다 한 번에 읽는다. 블록이 MAX_SNAPSHOT_BLOCKS를 넘으면 None
(원본은 50,000개까지 담는다 — 기록·휴지통 계획 결정).

읽는 통로는 받은 Lookup 하나다. 저장 경로(app.history.record)는 아직 저장하지 않은 바뀐 값이 없는 새 Lookup을 넘겨
"이번 쓰기 전" 상태를 버전으로 만든다.
"""
import json
from collections import deque
from typing import Any

from sqlalchemy import Numeric, case, cast, func, select

from app.records.pages import DATABASE_TYPES, PAGE_TYPES, page_id_of
from app.records.permissions import Lookup
from app.records.store import records

MAX_SNAPSHOT_BLOCKS = 5000
MAX_SNAPSHOT_DATABASES = 20
MAX_SNAPSHOT_ROWS = 1000

# 내용 비교에서 빼는 필드(편집 표시·서버 관리·댓글)
_VOLATILE = ("version", "last_edited_time", "last_edited_by_id", "last_edited_by_table", "discussions", "applied_tx_ids")


def _ids(value: Any) -> list[str]:
    return [v for v in value if isinstance(v, str) and v] if isinstance(value, list) else []


async def _page_blocks(lookup: Lookup, page_id: str, max_blocks: int) -> list[dict] | None:
    root = await lookup.block(page_id)
    if not root:
        return []
    blocks = [root]
    accepted = {root["id"]}
    level = [root]
    while level:
        pairs: list[tuple[str, str]] = []
        for b in level:
            if b["id"] != page_id and b.get("type") in PAGE_TYPES:
                continue  # 하위 페이지의 내용은 그 페이지의 기록이다
            for cid in _ids(b.get("content")):
                if cid not in accepted:
                    pairs.append((cid, b["id"]))
        if not pairs:
            break
        got = await lookup.get_many("block", [cid for cid, _ in pairs])
        nxt: list[dict] = []
        for cid, parent in pairs:
            c = got.get(cid)
            if cid in accepted or not c or c.get("parent_table") != "block" or c.get("parent_id") != parent:
                continue
            if c.get("alive") is False:
                continue
            accepted.add(cid)
            nxt.append(c)
        blocks.extend(nxt)
        if len(blocks) > max_blocks:
            return None
        level = nxt
    return blocks


def _strip_row(r: dict) -> dict:
    return {k: v for k, v in r.items() if k not in ("content", "discussions")}


async def _rows(lookup: Lookup, collection_id: str) -> list[dict]:
    """데이터 소스의 살아 있는 행(템플릿 제외) 만든 순서로 MAX_SNAPSHOT_ROWS개까지. 행이 많아도 그만큼만 읽는다."""
    ct = records.c.data["created_time"]
    created = case((func.jsonb_typeof(ct) == "number", cast(ct.astext, Numeric)), else_=0)  # 숫자가 아니면 0
    q = (
        select(records.c.data)
        .where(
            records.c.tbl == "block", records.c.parent_id == collection_id, records.c.parent_table == "collection",
            records.c.alive.is_(True), func.coalesce(records.c.data["is_template"].astext, "false") != "true",
        )
        .order_by(created, records.c.id)
        .limit(MAX_SNAPSHOT_ROWS)
    )
    return list((await lookup.db.execute(q)).scalars())


async def _databases(lookup: Lookup, page_id: str, blocks: list[dict]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for b in blocks:
        if b["id"] != page_id and b.get("type") != "collection_view":
            continue
        if b.get("type") not in DATABASE_TYPES:
            continue
        if len(out) >= MAX_SNAPSHOT_DATABASES:
            break
        cid = b.get("collection_id")
        col = await lookup.collection(cid) if isinstance(cid, str) and cid else None
        owned = bool(col) and col.get("parent_id") == b["id"] and col.get("parent_table") == "block"
        found = await lookup.get_many("collection_view", _ids(b.get("view_ids")))
        views = [v for v in found.values() if v and v.get("alive") is not False]
        snap: dict[str, Any] = {"blockId": b["id"], "collectionId": col["id"] if col else None, "owned": owned, "views": views}
        if owned:
            snap["collection"] = col
            snap["rows"] = [_strip_row(r) for r in await _rows(lookup, col["id"])]
        out[b["id"]] = snap
    return out


async def serialize_page(
    lookup: Lookup, page_id: str, *, max_blocks: int | None = None, with_databases: bool = True,
) -> dict | None:
    """페이지 버전 내용 {"blocks", "databases"?}. 블록이 너무 많으면 None. `with_databases=False`면 블록만."""
    blocks = await _page_blocks(lookup, page_id, max_blocks if max_blocks is not None else MAX_SNAPSHOT_BLOCKS)
    if blocks is None:
        return None
    databases = await _databases(lookup, page_id, blocks) if with_databases else {}
    return {"blocks": blocks, "databases": databases} if databases else {"blocks": blocks}


def _strip(r: Any) -> Any:
    return {k: v for k, v in r.items() if k not in _VOLATILE} if isinstance(r, dict) else r


def content_key(data: dict | None) -> str:
    """버전 내용을 비교할 수 있는 문자열(편집 표시·버전 번호는 뺀다). 데이터베이스는 속성·행 값·보기를 함께 본다.
    JSONB는 키 순서를 바꾸므로 키를 정렬해 직렬화한다."""
    data = data if isinstance(data, dict) else {}
    blocks = data.get("blocks") if isinstance(data.get("blocks"), list) else []
    dbs = data.get("databases") if isinstance(data.get("databases"), dict) else {}
    db_keys = [
        {
            "blockId": d.get("blockId"),
            "collection": _strip(d.get("collection")) if d.get("collection") else None,
            "views": [_strip(v) for v in d.get("views") or []],
            "rows": [[r.get("id"), r.get("properties") or {}] for r in d.get("rows") or [] if isinstance(r, dict)],
        }
        for _, d in sorted(dbs.items())
        if isinstance(d, dict)
    ]
    return json.dumps([[_strip(b) for b in blocks], db_keys], sort_keys=True, ensure_ascii=False, separators=(",", ":"))


async def history_page_of(lookup: Lookup, table: str, rec: dict) -> str | None:
    """원본 historyPageOf: 데이터베이스 행·데이터 소스·보기의 기록이 들어가는 페이지(데이터베이스를 보여 주는 페이지)."""
    block_id = None
    if table == "block" and rec.get("parent_table") == "collection":
        col = await lookup.collection(rec.get("parent_id"))
        if col and col.get("parent_table") == "block":
            block_id = col.get("parent_id")
    elif table in ("collection", "collection_view") and rec.get("parent_table") == "block":
        block_id = rec.get("parent_id")
    if not isinstance(block_id, str) or not block_id:
        return None
    host = await lookup.block(block_id)
    if not host or host.get("type") not in DATABASE_TYPES:
        return None
    return host["id"] if host.get("type") == "collection_view_page" else await page_id_of(lookup, host)


def snapshot_blocks(page_id: str, blocks: Any) -> list[dict]:
    """원본 snapshotBlocks: 저장된 버전에서 그 페이지에 속한 블록만(뿌리에서 부모를 되가리키는 자식으로 닿는 것)."""
    items = [b for b in blocks if isinstance(b, dict) and isinstance(b.get("id"), str)] if isinstance(blocks, list) else []
    by_id = {b["id"]: b for b in items}
    root = by_id.get(page_id)
    if not root:
        return []
    out: list[dict] = []
    seen: set[str] = set()
    queue = deque([root])
    while queue:
        b = queue.popleft()
        if b["id"] in seen:
            continue
        seen.add(b["id"])
        out.append(b)
        for cid in _ids(b.get("content")):
            c = by_id.get(cid)
            if c and c.get("parent_table") == "block" and c.get("parent_id") == b["id"]:
                queue.append(c)
    return out
