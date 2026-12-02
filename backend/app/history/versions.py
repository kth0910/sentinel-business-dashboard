"""버전 기록 RPC: 원본 apps/server/src/api/modules/pages.ts의 getVersionHistory·bookmarkVersion·getVersionPreview·
restoreVersion과 그 도우미(restoreOps, databaseRestoreOps·databaseRestorePlan·keptCollectionFields)를 옮긴 것.

버전 기록은 편집 권한(`read_and_write`) 이상인 사람만 본다(원본과 같음). 보내는 버전은 app.history.access로 가린다.
복원은 `apply_as_user`(guard 전체 검사와 파일 참조 검사)로 쓴다. 페이지의 위치·공유·댓글·잠금은 지금 값을 지키고,
지금 읽을 수 없는 블록은 건드리지 않는다. 데이터베이스는 전체 권한이 있고 잠기지 않은 것만 하나씩 따로 복원한다.
"""
from typing import Any

from sqlalchemy import delete, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.databases.common import apply_as_user, record_map_of, require_user
from app.databases.propaccess import deleted_schema_of
from app.databases.rules import is_database_locked
from app.history import record
from app.history.access import redact_version_data, restorable_properties, role_of, unreadable_version_blocks
from app.history.serialize import MAX_SNAPSHOT_ROWS, content_key, serialize_page, snapshot_blocks
from app.history.store import latest_snapshot, page_snapshots, snapshot_bookmarks
from app.records.apply import WRITE_LOCK_KEY
from app.records.pages import DATABASE_TYPES, PAGE_TYPES, page_id_of
from app.records.permissions import Lookup, record_role, role_at_least
from app.records.recordmap import RecordMapBuilder
from app.records.richtext import to_plain_text
from app.records.store import children_of
from app.rpc.errors import NotFoundError, PermissionDenied, ValidationError
from app.rpc.registry import RpcContext, rpc

PAGE_NOT_FOUND = "페이지를 찾을 수 없습니다."
VERSION_NOT_FOUND = "버전을 찾을 수 없습니다."
NEED_EDIT = "버전 기록은 편집 권한이 있는 사람만 볼 수 있습니다."
NEED_FULL_ACCESS = "이 데이터베이스를 복원하려면 전체 권한이 필요합니다."
DATABASE_LOCKED = "잠긴 데이터베이스입니다. 보기와 속성을 바꾸려면 잠금을 푸세요."
RESTORE_FROM_TRASH_FIRST = "휴지통에서 페이지를 먼저 복원하세요."
DEFAULT_LIMIT = 200
MAX_LIMIT = 500
MAX_BOOKMARK_NAME = 200
MAX_CAPPED_ROWS = MAX_SNAPSHOT_ROWS  # 행을 이만큼 담은 버전은 뒤의 행이 잘렸을 수 있다
MAX_RESTORE_BLOCKS = 20_000  # 복원할 때 지금 페이지에서 지울 블록을 찾는 상한
TOO_BIG = "페이지가 너무 커서 이 버전으로 복원할 수 없습니다."


async def require_page(lookup: Lookup, page_id: Any, user_id: str, minimum: str) -> dict:
    """원본 requirePage: 없거나 못 읽으면 404, 역할이 모자라면 403."""
    page = await lookup.block(page_id) if isinstance(page_id, str) and page_id else None
    role = await role_of(lookup, page["id"], user_id) if page else "none"
    if not page or role == "none":
        raise NotFoundError(PAGE_NOT_FOUND)
    if not role_at_least(role, minimum):
        raise PermissionDenied(NEED_EDIT if minimum == "read_and_write" else "이 작업을 할 권한이 없습니다.")
    return page


async def load_snapshot(db: AsyncSession, snapshot_id: Any):
    """버전 줄(그 페이지에 속한 블록만 남긴 data). 없으면 404."""
    if not isinstance(snapshot_id, str) or not snapshot_id:
        raise NotFoundError(VERSION_NOT_FOUND)
    row = (await db.execute(select(page_snapshots).where(page_snapshots.c.id == snapshot_id))).first()
    if row is None:
        raise NotFoundError(VERSION_NOT_FOUND)
    return row


def snapshot_data(row) -> dict:
    data = row.data if isinstance(row.data, dict) else {}
    return {**data, "blocks": snapshot_blocks(row.page_id, data.get("blocks"))}


async def _lock(db: AsyncSession) -> None:
    """버전을 쓰는 동안 레코드 쓰기를 멈춰 한 시점의 상태를 읽는다(applyChanges와 같은 잠금)."""
    await db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": WRITE_LOCK_KEY})


async def _add_users(lookup: Lookup, rm: RecordMapBuilder, ids) -> None:
    for uid in ids:
        if isinstance(uid, str) and uid and not rm.has("lit_user", uid):
            await rm.add("lit_user", await lookup.get("lit_user", uid), "reader")


@rpc("getVersionHistory")
async def get_version_history(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """버전 목록(최신 먼저). 맨 위는 늘 지금 페이지("Current version")가 되도록 마지막 버전 뒤 편집을 버전 하나로 접는다."""
    uid = require_user(ctx)
    page = await require_page(Lookup(ctx.db), body.get("pageId"), uid, "read_and_write")
    now = record.now_ms()
    await _lock(ctx.db)
    if await latest_snapshot(ctx.db, page["id"]) is None:
        await record.take_snapshot(ctx.db, Lookup(ctx.db), page["id"], [page.get("created_by_id") or uid], now)
    else:
        await record.snapshot_if_changed(ctx.db, page["id"], now)
    await ctx.db.commit()
    raw = body.get("limit")
    limit = min(raw if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0 else DEFAULT_LIMIT, MAX_LIMIT)
    rows = (await ctx.db.execute(
        select(page_snapshots.c.id, page_snapshots.c.created_time, page_snapshots.c.author_ids)
        .where(page_snapshots.c.page_id == page["id"])
        .order_by(page_snapshots.c.created_time.desc()).limit(limit)
    )).all()
    lookup = Lookup(ctx.db)
    rm = RecordMapBuilder(lookup, uid)
    versions = []
    for i, r in enumerate(rows):
        current = False
        if i == 0:
            first = await load_snapshot(ctx.db, r.id)
            live = await serialize_page(lookup, page["id"])
            current = live is not None and content_key(snapshot_data(first)) == content_key(live)
        authors = [a for a in r.author_ids or [] if isinstance(a, str)]
        await _add_users(lookup, rm, authors)
        versions.append({"id": r.id, "createdTime": r.created_time, "authorIds": authors, "current": current})
    marks = (await ctx.db.execute(
        select(snapshot_bookmarks.c.snapshot_id, snapshot_bookmarks.c.name)
        .join(page_snapshots, page_snapshots.c.id == snapshot_bookmarks.c.snapshot_id)
        .where(page_snapshots.c.page_id == page["id"], snapshot_bookmarks.c.user_id == uid)
    )).all()
    return {"versions": versions, "bookmarks": {m.snapshot_id: m.name or "" for m in marks}, "recordMap": rm.map}


@rpc("bookmarkVersion")
async def bookmark_version(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """"이 버전에 이름 붙이기"(name이 null·false면 지운다). 이름은 그 사람에게만 보인다."""
    uid = require_user(ctx)
    snap = await load_snapshot(ctx.db, body.get("snapshotId"))
    await require_page(Lookup(ctx.db), snap.page_id, uid, "read_and_write")
    name = body.get("name")
    if name is None or name is False:
        await ctx.db.execute(delete(snapshot_bookmarks).where(
            snapshot_bookmarks.c.snapshot_id == snap.id, snapshot_bookmarks.c.user_id == uid))
    else:
        if not isinstance(name, str):
            raise ValidationError("잘못된 요청입니다.")
        values = {"snapshot_id": snap.id, "user_id": uid, "name": name[:MAX_BOOKMARK_NAME], "created_time": record.now_ms()}
        await ctx.db.execute(insert(snapshot_bookmarks).values(**values).on_conflict_do_update(
            index_elements=[snapshot_bookmarks.c.snapshot_id, snapshot_bookmarks.c.user_id], set_={"name": values["name"]}))
    await ctx.db.commit()
    return {}


def _annotations(value: Any):
    if not isinstance(value, list):
        return
    for d in value:
        if isinstance(d, list) and len(d) > 1 and isinstance(d[1], list):
            for a in d[1]:
                if isinstance(a, list) and len(a) > 1 and isinstance(a[1], str):
                    yield a[0], a[1]


def _block_key(b: dict) -> str:
    return content_key({"blocks": [b]})


@rpc("getVersionPreview")
async def get_version_preview(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """버전 하나의 블록(읽기 전용 미리보기), 앞 버전과 달라진 블록, 데이터베이스마다 복원이 할 일(행 값은 보내지 않음)."""
    uid = require_user(ctx)
    snap = await load_snapshot(ctx.db, body.get("snapshotId"))
    lookup = Lookup(ctx.db)
    await require_page(lookup, snap.page_id, uid, "read_and_write")
    rm = RecordMapBuilder(lookup, uid)
    authors = [a for a in snap.author_ids or [] if isinstance(a, str)]
    await _add_users(lookup, rm, authors)
    data = await redact_version_data(lookup, snap.page_id, snapshot_data(snap), uid)
    blocks = data["blocks"]
    for b in blocks:
        props = b.get("properties") if isinstance(b.get("properties"), dict) else {}
        for value in props.values():
            for kind, target in _annotations(value):
                if kind == "u":
                    await _add_users(lookup, rm, [target])
                elif kind == "p":
                    await rm.add("block", await lookup.block(target))
    changed: list[str] = []
    prev = (await ctx.db.execute(
        select(page_snapshots).where(page_snapshots.c.page_id == snap.page_id, page_snapshots.c.created_time < snap.created_time)
        .order_by(page_snapshots.c.created_time.desc()).limit(1)
    )).first()
    if prev is not None:
        before = {b["id"]: _block_key(b) for b in (await redact_version_data(lookup, snap.page_id, snapshot_data(prev), uid))["blocks"]}
        changed = [b["id"] for b in blocks if before.get(b["id"]) != _block_key(b)]
    databases = await restore_plan(lookup, snap.page_id, data.get("databases") or {}, uid, True)
    return {
        "id": snap.id, "pageId": snap.page_id, "createdTime": snap.created_time, "authorIds": authors,
        "blocks": blocks, "changedBlockIds": changed, "databases": databases, "recordMap": rm.map,
    }


# ---------------------------------------------------------------- 데이터베이스 복원

async def database_restore_problem(lookup: Lookup, block_id: str, user_id: str) -> str | None:
    """원본 databaseRestoreProblem: 그 데이터베이스의 데이터를 복원할 수 없는 이유(전체 권한, 잠금)."""
    block = await lookup.block(block_id)
    if not block or block.get("alive") is False:
        return None  # 페이지 블록과 함께 돌아온다
    if await role_of(lookup, block_id, user_id) != "editor":
        return NEED_FULL_ACCESS
    if is_database_locked(block):
        return DATABASE_LOCKED
    return None


def _name_of(col: dict | None) -> str:
    return to_plain_text((col or {}).get("name")) or "제목 없음"


async def _readable_name(lookup: Lookup, col: dict | None, user_id: str) -> str:
    """지금 데이터 소스 이름. 읽을 수 없는 데이터 소스(연결된 데이터베이스의 원본 등)는 "제목 없음"."""
    if col and await record_role(lookup, "collection", col, user_id) == "none":
        return "제목 없음"
    return _name_of(col)


async def restore_plan(lookup: Lookup, page_id: str, databases: dict, user_id: str, restore_inline: bool) -> list[dict]:
    """원본 databaseRestorePlan: 데이터베이스마다 복원이 할 일("restored" | "unchanged" | "removed" | "views_only")."""
    plan: list[dict] = []
    for d in databases.values():
        if not isinstance(d, dict):
            continue
        inline = d.get("blockId") != page_id
        if isinstance(d.get("collection"), dict):
            name = _name_of(d["collection"])  # 이 페이지가 가진 데이터 소스(버전 값, 이미 가린 것)
        else:
            name = await _readable_name(lookup, await lookup.collection(d.get("collectionId")), user_id)
        status = "views_only" if not d.get("owned") else ("unchanged" if inline and not restore_inline else "restored")
        item: dict[str, Any] = {"blockId": d.get("blockId"), "name": name, "status": status}
        if status == "restored":
            problem = await database_restore_problem(lookup, d.get("blockId"), user_id)
            if problem:
                item["status"], item["reason"] = "unchanged", problem
        item.update({"owned": bool(d.get("owned")), "rows": len(d.get("rows") or []), "inline": inline})
        plan.append(item)
    live = await serialize_page(lookup, page_id)
    for b in (live or {}).get("blocks") or []:
        if b.get("type") != "collection_view" or b["id"] in databases:
            continue
        if await role_of(lookup, b["id"], user_id) == "none":
            continue
        col = await lookup.collection(b.get("collection_id"))
        plan.append({"blockId": b["id"], "name": await _readable_name(lookup, col, user_id), "status": "removed",
                     "owned": bool(col) and col.get("parent_id") == b["id"], "rows": 0, "inline": True})
    return plan


def _without_version(r: dict) -> dict:
    return {k: v for k, v in r.items() if k not in ("version", "applied_tx_ids")}


def _ptr(table: str, id: str, space_id: str | None) -> dict:
    return {"table": table, "id": id, "spaceId": space_id}


def _kept_collection_fields(col: dict, live: dict, now: int) -> dict:
    """원본 keptCollectionFields: 복원해도 오늘 값을 지키는 데이터 소스 필드(행 단위 규칙, 속성 규칙, 스프린트 설정).
    그 뒤에 생긴 속성은 "삭제된 속성"(복원 가능)으로 간다."""
    live_deleted = deleted_schema_of(live) or {}
    live_schema = live.get("schema") if isinstance(live.get("schema"), dict) else {}
    schema: dict = {}
    for pid, p in (col.get("schema") or {}).items() if isinstance(col.get("schema"), dict) else []:
        cur = live_schema.get(pid) or live_deleted.get(pid)
        if not cur:
            schema[pid] = p
            continue
        rest = {k: v for k, v in (p or {}).items() if k != "property_permissions"}
        rule = cur.get("property_permissions") if isinstance(cur, dict) else None
        schema[pid] = {**rest, "property_permissions": rule} if rule else rest
    deleted = {pid: p for pid, p in live_deleted.items() if p and pid not in schema}
    for pid, p in live_schema.items():
        if pid not in schema:
            deleted[pid] = {**(p if isinstance(p, dict) else {}), "deleted_time": now}
    fmt = dict(col.get("format") or {}) if isinstance(col.get("format"), dict) else {}
    live_sprints = (live.get("format") or {}).get("sprint_settings") if isinstance(live.get("format"), dict) else None
    if live_sprints:
        fmt["sprint_settings"] = live_sprints
    else:
        fmt.pop("sprint_settings", None)
    return {"permission_rules": live.get("permission_rules"), "schema": schema, "deleted_schema": deleted, "format": fmt}


async def database_restore_ops(lookup: Lookup, d: dict, user_id: str, now: int, views_only: bool, version_time: int) -> list[dict]:
    """원본 databaseRestoreOps: 데이터베이스를 그 버전처럼 되돌리는 연산(데이터 소스, 행, 보기). 행 본문은 건드리지 않는다."""
    host = await lookup.block(d.get("blockId"))
    space_id = (host or {}).get("space_id")
    ops: list[dict] = []
    for v in d.get("views") or []:
        if isinstance(v, dict) and isinstance(v.get("id"), str):
            ops.append({"pointer": _ptr("collection_view", v["id"], space_id), "path": [], "command": "set",
                        "args": {**_without_version(v), "alive": True}})
    col = d.get("collection") if isinstance(d.get("collection"), dict) else None
    if views_only or not d.get("owned") or not col:
        return ops
    live = await lookup.collection(col["id"])
    args = {**_without_version(col), **(_kept_collection_fields(col, live, now) if live else {}), "alive": True}
    ops.append({"pointer": _ptr("collection", col["id"], space_id), "path": [], "command": "set", "args": args})
    snap_rows = {r["id"]: r for r in d.get("rows") or [] if isinstance(r, dict) and isinstance(r.get("id"), str)}
    live_rows = await lookup.get_many("block", list(snap_rows))
    schema = col.get("schema") if isinstance(col.get("schema"), dict) else {}
    for rid, r in snap_rows.items():
        cur = live_rows.get(rid)
        if cur is not None and cur.get("parent_id") != col["id"]:
            continue  # 그 뒤 다른 데이터베이스로 옮겨진 행은 그대로 둔다
        if cur is not None:
            if await role_of(lookup, rid, user_id) == "none":
                continue  # 지금 읽을 수 없는 행(행 단위 공유 끊기)은 그대로
            cur_props = cur.get("properties") if isinstance(cur.get("properties"), dict) else {}
            kept = {k: v for k, v in cur_props.items() if k not in schema}
            # 편집할 수 없는 제한 속성은 오늘 값을 지킨다
            props = await restorable_properties(lookup, cur, {**kept, **(r.get("properties") or {})}, user_id)
            ops.append({"pointer": _ptr("block", rid, space_id), "path": [], "command": "update", "args": {
                "properties": props, "alive": True, "last_edited_time": now, "last_edited_by_id": user_id}})
        else:
            ops.append({"pointer": _ptr("block", rid, space_id), "path": [], "command": "set",
                        "args": {**_without_version(r), "alive": True, "content": []}})
    # 그 버전에 없던 행(복원하는 사람이 편집할 수 있는 것)은 휴지통으로. 행을 1,000개까지만 담은 버전은 그 뒤에 만든 행만
    capped = len(snap_rows) >= MAX_CAPPED_ROWS
    for r in await children_of(lookup.db, "block", col["id"]):
        if r.get("parent_table") != "collection" or not r.get("alive") or r.get("is_template") or r["id"] in snap_rows:
            continue
        if capped and (r.get("created_time") or 0) <= version_time:
            continue
        if await role_of(lookup, r["id"], user_id) not in ("editor", "read_and_write"):
            continue
        ops.append({"pointer": _ptr("block", r["id"], space_id), "path": [], "command": "update",
                    "args": {"alive": False, "deleted_time": now, "deleted_by_id": user_id}})
    return ops


# ---------------------------------------------------------------- 페이지 복원

def _ids(value: Any) -> list[str]:
    return [v for v in value if isinstance(v, str) and v] if isinstance(value, list) else []


async def _home_page(lookup: Lookup, rec: dict) -> str | None:
    """블록이 지금 들어 있는 페이지(하위 페이지면 그 부모가 들어 있는 페이지)."""
    if rec.get("type") in PAGE_TYPES:
        parent = await lookup.block(rec.get("parent_id")) if rec.get("parent_table") == "block" else None
        return await page_id_of(lookup, parent) if parent else None
    return await page_id_of(lookup, rec)

def _lock_format(fmt: Any, live: dict) -> dict:
    """데이터베이스 잠금은 복원해도 지금 값을 지킨다."""
    lf = live.get("format") if isinstance(live.get("format"), dict) else {}
    return {**(fmt if isinstance(fmt, dict) else {}), "block_locked": lf.get("block_locked"), "block_locked_by": lf.get("block_locked_by")}


async def restore_ops(lookup: Lookup, page_id: str, blocks: list[dict], user_id: str, now: int) -> list[dict]:
    """원본 restoreOps: 버전을 지금 페이지에 되돌려 쓰는 연산(페이지 내용·꾸밈. 위치·공유·댓글은 그대로).
    지금 읽을 수 없는 블록(가린 하위 페이지, 다른 곳으로 옮겨 간 블록)은 건드리지 않는다."""
    current = await lookup.block(page_id)
    space_id = current.get("space_id")
    live_map = await lookup.get_many("block", [b["id"] for b in blocks])
    snap_ids = {b["id"] for b in blocks}
    # 건드리지 않는 버전 블록: 지금 읽을 수 없는 것, 그 뒤 다른 페이지로 옮겨 간 것(다시 데려오면 두 페이지가 같은
    # 블록을 가리킨다), 잠긴 데이터베이스
    skipped = await unreadable_version_blocks(lookup, page_id, blocks, user_id)
    for b in blocks:
        live = live_map.get(b["id"])
        if b["id"] == page_id or live is None or b["id"] in skipped:
            continue
        if await _home_page(lookup, live) != page_id or (is_database_locked(live) and live.get("type") in DATABASE_TYPES):
            skipped.add(b["id"])
    # 이 버전 뒤에 더해진 블록: 지울 것과 남길 것(읽을 수 없는 것, 잠긴 데이터베이스)
    live_page = await serialize_page(lookup, page_id, max_blocks=MAX_RESTORE_BLOCKS)
    if live_page is None:
        raise ValidationError(TOO_BIG)
    live_blocks = {b["id"]: b for b in live_page.get("blocks") or []}
    removed: list[dict] = []
    kept_new: set[str] = set()
    for b in live_blocks.values():
        if b["id"] == page_id or b["id"] in snap_ids:
            continue
        if (is_database_locked(b) and b.get("type") in DATABASE_TYPES) or await role_of(lookup, b["id"], user_id) == "none":
            kept_new.add(b["id"])
        else:
            removed.append(b)
    # 버전 밖 ID(영구 삭제된 하위 페이지의 본문, 예전부터 남은 빈 항목 등)는 지금 있는 것만 목록에 남긴다
    outside = {cid for b in blocks for cid in _ids(b.get("content")) if cid not in snap_ids}
    existing = {k for k, v in (await lookup.get_many("block", sorted(outside))).items() if v} if outside else set()
    ops: list[dict] = []

    def content_of(b: dict) -> Any:
        content = b.get("content")
        if not isinstance(content, list):
            return content
        live = live_map.get(b["id"])
        out: list[str] = []
        for cid in content:
            if not isinstance(cid, str):
                continue
            if cid in snap_ids:
                if cid in skipped:
                    # 건너뛴 블록은 지금도 이 블록의 진짜 자식일 때만 남긴다
                    c = live_map.get(cid)
                    if not c or c.get("parent_table") != "block" or c.get("parent_id") != b["id"]:
                        continue
            elif cid not in existing and cid not in kept_new:
                continue
            if cid not in out:
                out.append(cid)
        # 남기는 새 블록(읽을 수 없는 하위 페이지·잠긴 데이터베이스)이 지금 이 블록 아래 있으면 그 자리를 지킨다
        live_content = _ids((live or {}).get("content"))
        for i, cid in enumerate(live_content):
            c = live_blocks.get(cid)
            if cid not in kept_new or cid in out or not c or c.get("parent_id") != b["id"]:
                continue
            prev = next((x for x in reversed(live_content[:i]) if x in out), None)
            out.insert(out.index(prev) + 1 if prev else 0, cid)
        return out

    for b in blocks:
        rest = _without_version(b)
        if "content" in rest:
            rest["content"] = content_of(b)
        if b["id"] == page_id:
            args = {
                **rest,
                "alive": current.get("alive"),
                "parent_id": current.get("parent_id"), "parent_table": current.get("parent_table"),
                "permissions": current.get("permissions"), "discussions": current.get("discussions"),
                "last_edited_time": now, "last_edited_by_id": user_id, "last_edited_by_table": "lit_user",
            }
            for key in ("permissions_unlinked", "permissions_pre_unlink", "archived_time", "archived_by"):
                if key in current:
                    args[key] = current[key]
                else:
                    args.pop(key, None)
            if current.get("parent_table") == "collection":
                args["properties"] = await restorable_properties(lookup, current, rest.get("properties"), user_id)
            args["format"] = _lock_format(rest.get("format"), current)  # 페이지·데이터베이스 잠금은 지금 값
            ops.append({"pointer": _ptr("block", page_id, space_id), "path": [], "command": "set", "args": args})
            continue
        if b["id"] in skipped:
            continue
        live = live_map.get(b["id"])
        if b.get("type") in PAGE_TYPES:
            # 하위 페이지는 자기 내용·기록을 지키고 이 페이지 아래로만 돌아온다
            if live is not None:
                ops.append({"pointer": _ptr("block", b["id"], space_id), "path": [], "command": "update",
                            "args": {"alive": True, "parent_id": b.get("parent_id"), "parent_table": b.get("parent_table")}})
            else:
                # 영구 삭제된 하위 페이지: 버전에 담긴 그 페이지 블록만(본문·토론은 함께 지워졌다)
                ops.append({"pointer": _ptr("block", b["id"], space_id), "path": [], "command": "set",
                            "args": {**rest, "alive": True, "discussions": []}})
            continue
        # 지금 없는 블록을 다시 만들 때 토론은 비운다(영구 삭제로 함께 지워졌다)
        args = {**rest, "alive": True, "discussions": live.get("discussions", []) if live is not None else []}
        if live is not None:
            for key in ("permissions", "permissions_unlinked", "permissions_pre_unlink"):
                if key in live:
                    args[key] = live[key]
                else:
                    args.pop(key, None)
            if b.get("type") in DATABASE_TYPES:
                args["format"] = _lock_format(rest.get("format"), live)
        ops.append({"pointer": _ptr("block", b["id"], space_id), "path": [], "command": "set", "args": args})
    # 이 버전 뒤에 더해진 블록은 지운다(하위 페이지는 휴지통으로)
    for b in removed:
        args = {"alive": False, "deleted_time": now, "deleted_by_id": user_id} if b.get("type") in PAGE_TYPES else {"alive": False}
        ops.append({"pointer": _ptr("block", b["id"], space_id), "path": [], "command": "update", "args": args})
    return ops


@rpc("restoreVersion")
async def restore_version(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """"이 버전으로 복원": 지금 상태를 먼저 버전으로 남기고 되돌려 쓴 뒤, 복원 결과도 버전으로 남긴다.
    `restoreDatabases`("이 페이지의 데이터베이스도 복원")가 거짓이 아니면 인라인 데이터베이스의 속성·행도 되돌린다."""
    uid = require_user(ctx)
    snap = await load_snapshot(ctx.db, body.get("snapshotId"))
    lookup = Lookup(ctx.db)
    page = await require_page(lookup, snap.page_id, uid, "read_and_write")
    if page.get("alive") is False:
        raise ValidationError(RESTORE_FROM_TRASH_FIRST)
    data = snapshot_data(snap)
    databases = data.get("databases") if isinstance(data.get("databases"), dict) else {}
    own = databases.get(page["id"])
    if page.get("type") == "collection_view_page" and isinstance(own, dict) and own.get("owned"):
        problem = await database_restore_problem(lookup, page["id"], uid)
        if problem:
            raise PermissionDenied(problem)
    now = record.now_ms()
    await _lock(ctx.db)
    await record.snapshot_if_changed(ctx.db, page["id"], now - 1)
    await ctx.db.commit()
    # 지금 상태(권한·잠금)로 정한 뒤 쓴다
    lookup = Lookup(ctx.db)
    plan = await restore_plan(lookup, page["id"], databases, uid, body.get("restoreDatabases") is not False)
    ops = await restore_ops(lookup, page["id"], data["blocks"], uid, now)
    changes = await apply_as_user(ctx, uid, page.get("space_id"), ops) if ops else []
    unchanged = 0
    for item in plan:
        d = databases.get(item["blockId"])
        if not isinstance(d, dict) or item["status"] == "removed":
            continue
        if item["status"] == "unchanged":
            if item.get("reason"):
                unchanged += 1
            continue
        try:
            db_ops = await database_restore_ops(Lookup(ctx.db), d, uid, now, item["status"] == "views_only", snap.created_time)
            if db_ops:
                changes.extend(await apply_as_user(ctx, uid, page.get("space_id"), db_ops))
        except (PermissionDenied, ValidationError):
            unchanged += 1
    await _lock(ctx.db)
    await record.take_snapshot(ctx.db, Lookup(ctx.db), page["id"], [uid], now + 1)
    await ctx.db.commit()
    return {"recordMap": await record_map_of(ctx.db, uid, changes), "databasesUnchanged": unchanged}
