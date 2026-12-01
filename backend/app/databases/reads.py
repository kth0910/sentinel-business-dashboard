"""데이터베이스 읽기 RPC: 관계 행 읽기, 데이터 소스 검색, 내 작업, 고유 ID 찾기.
(원본 api/modules/relations.ts, database.ts의 searchDataSources, dbstruct.ts의 getMyTasks·resolveUniqueId)"""
import math
import re
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Text, cast, select

from app.databases.access import collection_role
from app.databases.common import owned_collections_of, require_user, rows_of
from app.databases.rowdefaults import row_by_unique_id
from app.databases.propaccess import row_value_role
from app.databases.rules import can_see_property_values, row_people
from app.records.permissions import Lookup, effective_role, is_space_member
from app.records.recordmap import RecordMapBuilder
from app.records.richtext import to_plain_text
from app.records.store import records, records_in_space
from app.rpc.errors import NotFoundError
from app.rpc.registry import RpcContext, rpc

UNTITLED = "제목 없음"
TASKS_COLLECTION_URI = "litpage://tasks_collection"
TASK_ASSIGN_ROLE = "litpage://tasks/assign_property"
TASK_STATUS_ROLE = "litpage://tasks/status_property"
TASK_DUE_ROLE = "litpage://tasks/due_date_property"
DEFAULT_TIME_ZONE = "Asia/Seoul"
MAX_TASK_DATABASES = 10
MAX_UID_CANDIDATES = 2000
MAX_SEARCH_CANDIDATES = 2000  # searchDataSources가 한 요청에서 역할을 계산하는 데이터베이스 블록 수
_UNIQUE_ID = re.compile(r"([A-Za-z][A-Za-z0-9-]{0,9})-([0-9]{1,9})")
_YMD = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})")
_HM = re.compile(r"([0-9]{1,2}):([0-9]{2})")  # 앞부분만 맞으면 된다("09:30:00"도 09:30)
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _limit(value: Any, default: int, lo: int, hi: int) -> int:
    """원본의 Math.min(Math.max(Number(limit) || default, lo), hi)."""
    try:
        n = float(value)
    except (TypeError, ValueError):
        n = 0.0
    if not math.isfinite(n) or n == 0:
        n = float(default)
    return int(min(max(n, lo), hi))


def _str(value: Any) -> str:
    return value if isinstance(value, str) else ""


# ---------- loadCollectionRows ----------

@rpc("loadCollectionRows")
async def load_collection_rows(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """읽을 수 있는 데이터 소스의 행(과 collection·호스트 블록). 페이지 단위 규칙으로만 닿는 행도 담는다."""
    uid = require_user(ctx)
    lookup = Lookup(ctx.db)
    c = await lookup.collection(_str(body.get("collectionId")))
    if not c or c.get("alive") is False or await collection_role(lookup, c, uid) == "none":
        raise NotFoundError("데이터베이스를 찾을 수 없습니다.")
    rm = RecordMapBuilder(lookup, uid)
    await rm.add("collection", c)
    await rm.add("block", await lookup.block(c.get("parent_id")))
    rows = await rows_of(ctx.db, c["id"])
    page = rows[: _limit(body.get("limit"), 1000, 1, 5000)]
    for r in page:
        await rm.add("block", r)
    # 페이지 단위 규칙 때문에 볼 수 없는 행은 전체 수에도 세지 않는다
    hidden = sum(1 for r in page if not rm.has("block", r["id"]))
    return {"recordMap": rm.map, "total": len(rows) - hidden}


# ---------- searchDataSources ----------

@rpc("searchDataSources")
async def search_data_sources(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """연결할 수 있는 데이터 소스("기존 데이터 소스 연결" 선택창)."""
    uid = require_user(ctx)
    lookup = Lookup(ctx.db)
    space_id = _str(body.get("spaceId"))
    # 공간 전체를 훑는 것은 멤버만(게스트는 공유받은 페이지에서 직접 연결한다)
    if not is_space_member(await lookup.space(space_id), uid):
        return {"results": [], "recordMap": {}}
    q = _str(body.get("query")).strip().lower()[:200]
    limit = _limit(body.get("limit"), 50, 1, 200)
    rm = RecordMapBuilder(lookup, uid)
    out: list[dict[str, str]] = []
    res = await ctx.db.execute(
        select(records.c.data)
        .where(
            records.c.tbl == "block", records.c.space_id == space_id, records.c.alive.is_(True),
            records.c.data["type"].astext.in_(("collection_view", "collection_view_page")),
        )
        .order_by(records.c.last_edited_time.desc().nulls_last(), records.c.id)
        .limit(MAX_SEARCH_CANDIDATES)  # 넘으면 그때까지 찾은 결과만 준다
    )
    for b in res.scalars().all():
        if len(out) >= limit:
            break
        if await effective_role(lookup, b["id"], uid) == "none":
            continue
        # 한 데이터베이스가 여러 데이터 소스를 가질 수 있다
        for c in await owned_collections_of(lookup, b):
            if len(out) >= limit:
                break
            name = to_plain_text(c.get("name")) or UNTITLED
            if q and q not in name.lower():
                continue
            out.append({"collectionId": c["id"], "blockId": b["id"], "name": name})
            await rm.add("collection", c)
            await rm.add("block", b)
            for vid in b.get("view_ids") or []:
                await rm.add("collection_view", await lookup.get("collection_view", vid))
    return {"results": out, "recordMap": rm.map}


# ---------- getMyTasks ----------

def _first_date(value: Any) -> dict | None:
    for d in value if isinstance(value, list) else []:
        anns = d[1] if isinstance(d, list) and len(d) > 1 and isinstance(d[1], list) else []
        for a in anns:
            if isinstance(a, list) and len(a) > 1 and a[0] == "d" and isinstance(a[1], dict):
                return a[1]
    return None


def due_ms(row: dict, prop_id: str | None) -> float:
    """마감 속성의 첫 날짜의 시작 시각(밀리초). 값이 없거나 읽을 수 없으면 무한대.
    시간대가 없거나 잘못되면 Asia/Seoul, 날짜만 있으면 그 시간대의 자정."""
    if not prop_id:
        return math.inf
    props = row.get("properties")
    v = _first_date(props.get(prop_id) if isinstance(props, dict) else None)
    ymd = _YMD.fullmatch(v["start_date"]) if v and isinstance(v.get("start_date"), str) else None
    if not ymd:
        return math.inf
    start_time = v.get("start_time")
    has_time = v.get("type") in ("datetime", "datetimerange") or bool(start_time)
    # 원본 ymdToMs: 시간이 없거나 형식이 맞지 않으면 00:00
    hm = _HM.match(start_time) if has_time and isinstance(start_time, str) else None
    tz_name = v.get("time_zone")
    try:
        tz = ZoneInfo(tz_name) if isinstance(tz_name, str) and tz_name else ZoneInfo(DEFAULT_TIME_ZONE)
    except (ValueError, OSError, LookupError):
        tz = ZoneInfo(DEFAULT_TIME_ZONE)
    try:
        local = datetime(int(ymd[1]), int(ymd[2]), int(ymd[3]), tzinfo=tz)
        if hm:
            local += timedelta(hours=int(hm[1]), minutes=int(hm[2]))
        return (local - _EPOCH) / timedelta(milliseconds=1)
    except (ValueError, OverflowError):
        return math.inf


def _role_property(c: dict, role: str) -> str | None:
    """역할을 맡은 속성 ID(스키마에 아직 있을 때만)."""
    fmt = c.get("format") if isinstance(c.get("format"), dict) else {}
    uri_map = fmt.get("app_uri_map") if isinstance(fmt.get("app_uri_map"), dict) else {}
    pid = uri_map.get(role)
    schema = c.get("schema") if isinstance(c.get("schema"), dict) else {}
    return pid if isinstance(pid, str) and pid and schema.get(pid) else None


@rpc("getMyTasks")
async def get_my_tasks(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """내가 담당자인 작업(작업 데이터베이스의 담당자 속성에 내가 든 행), 마감이 이른 순."""
    uid = require_user(ctx)
    lookup = Lookup(ctx.db)
    limit = _limit(body.get("limit"), 200, 1, 500)
    rm = RecordMapBuilder(lookup, uid)
    databases: list[dict[str, str]] = []
    tasks: list[tuple[float, int, dict]] = []
    for c in sorted(await records_in_space(ctx.db, "collection", _str(body.get("spaceId"))), key=lambda x: x["id"]):
        fmt = c.get("format") if isinstance(c.get("format"), dict) else {}
        if c.get("alive") is False or fmt.get("app_config_uri") != TASKS_COLLECTION_URI:
            continue
        if await effective_role(lookup, c.get("parent_id"), uid) == "none":
            continue
        assignee = _role_property(c, TASK_ASSIGN_ROLE)
        if not assignee or len(databases) >= MAX_TASK_DATABASES:
            continue
        status = _role_property(c, TASK_STATUS_ROLE)
        due = _role_property(c, TASK_DUE_ROLE)
        databases.append({
            "collectionId": c["id"], "blockId": c["parent_id"], "name": to_plain_text(c.get("name")) or UNTITLED,
            **({"statusProperty": status} if status else {}), "assigneeProperty": assignee,
            **({"dueProperty": due} if due else {}),
        })
        await rm.add("collection", c)
        await rm.add("block", await lookup.block(c["parent_id"]))
        for row in await rows_of(ctx.db, c["id"]):
            if uid not in row_people(row, c["schema"].get(assignee), assignee):
                continue
            # 값을 볼 수 없는 담당자 속성으로는 행을 고르지 않는다(숨긴 값이 내 작업으로 새지 않게)
            if not can_see_property_values(await row_value_role(lookup, row, assignee, uid)):
                continue
            if await effective_role(lookup, row["id"], uid) == "none":
                continue
            tasks.append((due_ms(row, due), -(row.get("last_edited_time") or 0), row))
    tasks.sort(key=lambda t: (t[0], t[1]))
    picked = [t[2] for t in tasks[:limit]]
    for row in picked:
        await rm.add("block", row)
    return {"databases": databases, "taskIds": [r["id"] for r in picked], "recordMap": rm.map}


# ---------- resolveUniqueId ----------

@rpc("resolveUniqueId")
async def resolve_unique_id(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """고유 ID(`TASK-12`)가 가리키는 페이지. 열 수 있는 페이지만."""
    uid = require_user(ctx)
    m = _UNIQUE_ID.fullmatch(_str(body.get("uid")).strip())
    if not m:
        raise NotFoundError("페이지를 찾을 수 없습니다.")
    prefix, n = m[1].upper(), int(m[2])
    res = await ctx.db.execute(
        select(records.c.data)
        .where(records.c.tbl == "collection", records.c.alive.is_(True), cast(records.c.data, Text).like('%"auto_increment_id"%'))
        .order_by(records.c.id)
        .limit(MAX_UID_CANDIDATES)
    )
    lookup = Lookup(ctx.db)
    found: list[dict] = []
    for c in res.scalars().all():
        schema = c.get("schema") if isinstance(c.get("schema"), dict) else {}
        prop_id = next(
            (pid for pid, p in schema.items()
             if isinstance(p, dict) and p.get("type") == "auto_increment_id" and str(p.get("prefix") or "").upper() == prefix),
            None,
        )
        if not prop_id:
            continue
        row = await row_by_unique_id(ctx.db, c["id"], prop_id, n)
        if row and await effective_role(lookup, row["id"], uid) != "none":
            found.append(row)
    if not found:
        raise NotFoundError("페이지를 찾을 수 없습니다.")
    # 여러 데이터베이스가 같은 접두어를 쓸 수 있다: 요청한 공간의 것을 먼저
    best = next((b for b in found if b.get("space_id") == body.get("spaceId")), found[0])
    rm = RecordMapBuilder(lookup, uid)
    await rm.add("block", best)
    return {"pageId": best["id"], "spaceId": best.get("space_id"), "recordMap": rm.map}
