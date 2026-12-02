"""휴지통 RPC: 원본 apps/server/src/api/modules/trash.ts의 getTrashFiltered와 api/handlers.ts의 deleteBlocksPermanently.

- 목록은 그 사람이 지금 편집할 수 있는(`read_and_write` 이상) 휴지통 페이지만(원본은 `none`이 아니면 모두). 휴지통에서
  하는 일(복원·영구 삭제)이 모두 편집 권한을 요구하고, 휴지통의 파일도 `read_and_write` 이상만 받는다(app/files/access.py).
  경로의 조상 중 지금 읽을 수 없는 것은 제목을 비운다(공유 메뉴와 같은 규칙).
- 영구 삭제는 휴지통에 든 페이지급 블록만. 그 블록의 진짜 하위(부모를 되가리키는 레코드: 블록, 데이터 소스와 행, 보기,
  댓글 토론과 댓글)를 레코드에서 지우고, 검색 색인·링크, 파일 참조(`file_refs`), 페이지 기록(버전·이름·활동·조회)도 함께
  지운다. 레코드 쓰기 잠금을 잡은 한 트랜잭션이고, 지운 레코드는 방송하지 않는다(원본과 같음).
"""
from typing import Any

from sqlalchemy import and_, delete, select, text, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.automations.model import automation_runs
from app.databases.common import require_user
from app.files.refs import file_refs
from app.history.access import role_of
from app.history.store import page_activity, page_snapshots, page_views, snapshot_bookmarks
from app.records.apply import WRITE_LOCK_KEY
from app.records.pages import PAGE_TYPES
from app.records.permissions import Lookup, record_role, role_at_least
from app.records.recordmap import RecordMapBuilder
from app.records.richtext import to_plain_text
from app.records.store import records
from app.rpc.errors import ValidationError
from app.rpc.registry import RpcContext, rpc
from app.search.index import delete_index

SCAN_LIMIT = 1000  # 원본: 마지막 편집 순 1,000개를 훑는다
DEFAULT_LIMIT = 200
MAX_IDS = 500
MAX_SUBTREE = 50_000
CHUNK = 1000
MAX_DEPTH = 40
# 영구 삭제가 따라가는 레코드 종류와 그 부모 종류
_CHILD_TABLES = {
    "block": ("block", "collection_view", "collection", "discussion"),
    "collection": ("block", "automation"),
    "discussion": ("comment",),
}


def _d(v: Any) -> dict:
    return v if isinstance(v, dict) else {}


async def _ancestry(lookup: Lookup, b: dict, user_id: str) -> tuple[list[dict], str | None, set[str]]:
    """원본 ancestry: 바깥부터의 경로(블록·데이터베이스·팀스페이스), 팀스페이스 ID, 조상 ID들. 읽을 수 없는 조상은 제목 ""."""
    crumbs: list[dict] = []
    ids: set[str] = set()
    team_id = None
    cur: dict | None = b

    async def title(block: dict, value: Any) -> str:
        return to_plain_text(value) if await role_of(lookup, block["id"], user_id) != "none" else ""

    for _ in range(MAX_DEPTH):
        if not cur:
            break
        pt = cur.get("parent_table")
        if pt == "block":
            cur = await lookup.block(cur.get("parent_id"))
            if not cur:
                break
            ids.add(cur["id"])
            if cur.get("type") in PAGE_TYPES:
                crumbs.insert(0, {"id": cur["id"], "table": "block", "title": await title(cur, _d(cur.get("properties")).get("title"))})
            elif cur.get("type") == "collection_view":
                col = await lookup.collection(cur.get("collection_id"))
                crumbs.insert(0, {"id": cur["id"], "table": "block", "title": await title(cur, _d(col).get("name"))})
        elif pt == "collection":
            col = await lookup.collection(cur.get("parent_id"))
            host = await lookup.block(col.get("parent_id")) if col else None
            if not host:
                break
            ids.add(host["id"])
            name = to_plain_text(_d(col).get("name")) or to_plain_text(_d(host.get("properties")).get("title"))
            crumbs.insert(0, {"id": host["id"], "table": "block",
                              "title": name if await role_of(lookup, host["id"], user_id) != "none" else ""})
            cur = host
        elif pt == "team":
            team_id = cur.get("parent_id")
            team = await lookup.team(team_id)
            if team:
                # 볼 수 없는 팀스페이스(비공개 팀 안의 페이지를 직접 공유받은 사람)는 이름을 비운다
                visible = await record_role(lookup, "team", team, user_id) != "none"
                crumbs.insert(0, {"id": team["id"], "table": "team", "title": (team.get("name") or "") if visible else ""})
            break
        else:
            break
    return crumbs, team_id, ids


def _str_list(v: Any) -> list[str] | None:
    return [x for x in v if isinstance(x, str)] if isinstance(v, list) else None


@rpc("getTrashFiltered")
async def get_trash_filtered(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """휴지통에 든 페이지(지운 하위 트리의 맨 위만). 검색어·마지막 편집자·상위 페이지·팀스페이스로 거른다."""
    uid = require_user(ctx)
    space_id = body.get("spaceId")
    if not isinstance(space_id, str) or not space_id:
        raise ValidationError("잘못된 요청입니다.")
    raw = body.get("limit")
    limit = min(raw if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0 else DEFAULT_LIMIT, SCAN_LIMIT)
    query = body.get("query")
    q = query.strip().lower() if isinstance(query, str) else ""
    editors = set(_str_list(body.get("editedBy")) or [])
    teams = set(_str_list(body.get("teamIds")) or [])
    ancestor = body.get("ancestorId") if isinstance(body.get("ancestorId"), str) else None
    rows = (await ctx.db.execute(
        select(records.c.data).where(
            records.c.tbl == "block", records.c.space_id == space_id, records.c.alive.is_(False),
            records.c.data["type"].astext.in_(PAGE_TYPES),
        ).order_by(records.c.last_edited_time.desc()).limit(SCAN_LIMIT)
    )).scalars().all()
    lookup = Lookup(ctx.db)
    rm = RecordMapBuilder(lookup, uid)
    pages: list[dict] = []
    for b in rows:
        if b.get("parent_table") == "block":
            parent = await lookup.block(b.get("parent_id"))
            if parent and parent.get("alive") is False:
                continue  # 지운 하위 트리의 맨 위만
        role = await role_of(lookup, b["id"], uid)
        if not role_at_least(role, "read_and_write"):
            continue
        if q and q not in to_plain_text(_d(b.get("properties")).get("title")).lower():
            continue
        if editors and b.get("last_edited_by_id") not in editors and str(b.get("deleted_by_id") or "") not in editors:
            continue
        crumbs, team_id, ids = await _ancestry(lookup, b, uid)
        if ancestor and ancestor not in ids:
            continue
        if teams and (not team_id or team_id not in teams):
            continue
        await rm.add("block", b, role)
        for c in crumbs:
            if c["table"] == "block":
                await rm.add("block", await lookup.block(c["id"]))
            else:
                await rm.add("team", await lookup.team(c["id"]))
        if isinstance(b.get("last_edited_by_id"), str):
            await rm.add("lit_user", await lookup.get("lit_user", b["last_edited_by_id"]), "reader")
        pages.append({
            "id": b["id"], "path": crumbs, "deletedTime": b.get("deleted_time"),
            "canDelete": role == "editor" or (role == "read_and_write" and b.get("created_by_id") == uid),
        })
        if len(pages) >= limit:
            break
    return {"pages": pages, "recordMap": rm.map}


async def _subtree(db: AsyncSession, root: dict) -> list[tuple[str, str]] | None:
    """페이지 블록과 그 진짜 하위 레코드들 (표, ID). 같은 워크스페이스, 부모를 되가리키는 것만. 상한을 넘으면 None."""
    out: list[tuple[str, str]] = [("block", root["id"])]
    seen = {("block", root["id"])}
    level = [("block", root["id"])]
    space_id = root.get("space_id")
    while level:
        conds = []
        for table, ids in _group(level).items():
            for i in range(0, len(ids), CHUNK):
                conds.append(and_(
                    records.c.parent_table == table, records.c.parent_id.in_(ids[i : i + CHUNK]),
                    records.c.tbl.in_(_CHILD_TABLES.get(table, ())),
                ))
        nxt: list[tuple[str, str]] = []
        for cond in conds:
            q = select(records.c.tbl, records.c.id).where(cond)
            if space_id:
                q = q.where(records.c.space_id == space_id)
            for tbl, rid in (await db.execute(q)).all():
                if (tbl, rid) in seen:
                    continue
                seen.add((tbl, rid))
                nxt.append((tbl, rid))
        out.extend(nxt)
        if len(out) > MAX_SUBTREE:
            return None
        level = nxt
    return out


def _group(items: list[tuple[str, str]]) -> dict[str, list[str]]:
    g: dict[str, list[str]] = {}
    for table, rid in items:
        if table in _CHILD_TABLES:
            g.setdefault(table, []).append(rid)
    return g


async def purge(db: AsyncSession, items: list[tuple[str, str]], page_ids: list[str]) -> None:
    """레코드와 그 곁 표(검색 색인·링크, 파일 참조, 페이지 기록)를 지운다. 커밋하지 않는다."""
    for i in range(0, len(items), CHUNK):
        part = items[i : i + CHUNK]
        await db.execute(delete(records).where(tuple_(records.c.tbl, records.c.id).in_(part)))
        await db.execute(delete(file_refs).where(tuple_(file_refs.c.tbl, file_refs.c.record_id).in_(part)))
    await delete_index(db, [rid for table, rid in items if table == "block"])
    autos = [rid for table, rid in items if table == "automation"]
    for i in range(0, len(autos), CHUNK):
        await db.execute(delete(automation_runs).where(automation_runs.c.automation_id.in_(autos[i : i + CHUNK])))
    for i in range(0, len(page_ids), CHUNK):
        ids = page_ids[i : i + CHUNK]
        # 사람마다 남는 기록 중 지운 페이지를 가리키는 것: 방문 기록(부모가 페이지)·알림 받기 설정
        await db.execute(delete(records).where(
            records.c.tbl == "page_visit", records.c.parent_table == "block", records.c.parent_id.in_(ids)))
        await db.execute(delete(records).where(
            records.c.tbl == "follow", records.c.data["navigable_block_id"].astext.in_(ids)))
        snap_ids = select(page_snapshots.c.id).where(page_snapshots.c.page_id.in_(ids))
        await db.execute(delete(snapshot_bookmarks).where(snapshot_bookmarks.c.snapshot_id.in_(snap_ids)))
        await db.execute(delete(page_snapshots).where(page_snapshots.c.page_id.in_(ids)))
        await db.execute(delete(page_activity).where(page_activity.c.page_id.in_(ids)))
        await db.execute(delete(page_views).where(page_views.c.page_id.in_(ids)))


@rpc("deleteBlocksPermanently")
async def delete_blocks_permanently(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """휴지통 › 영구 삭제. 전체 권한이거나, 편집 권한이면서 만든 사람인 페이지만(아니면 조용히 건너뜀, 원본과 같음)."""
    uid = require_user(ctx)
    ids = list(dict.fromkeys(x for x in (body.get("blockIds") or [])[:MAX_IDS] if isinstance(x, str) and x)) \
        if isinstance(body.get("blockIds"), list) else []
    if not ids:
        return {}
    db = ctx.db
    try:
        await db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": WRITE_LOCK_KEY})
        lookup = Lookup(db)
        done: set[tuple[str, str]] = set()
        for bid in ids:
            b = await lookup.block(bid)
            if not b or b.get("alive") is not False or b.get("type") not in PAGE_TYPES or ("block", bid) in done:
                continue
            role = await role_of(lookup, bid, uid)
            if not (role == "editor" or (role_at_least(role, "read_and_write") and b.get("created_by_id") == uid)):
                continue
            items = await _subtree(db, b)
            if items is None:
                raise ValidationError("페이지가 너무 커서 한 번에 영구 삭제할 수 없습니다.")
            items = [x for x in items if x not in done]
            done.update(items)
            page_ids = [rid for table, rid in items if table == "block"]
            await purge(db, items, page_ids)
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    return {}


