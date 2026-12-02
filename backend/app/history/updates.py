"""업데이트·분석 RPC: 원본 apps/server/src/api/modules/pages.ts의 getPageUpdates·getPageStats·recordPageView(와 diffVersions·
blockPreview)를 옮긴 것.

- 업데이트는 그 페이지를 읽을 수 있는 사람이 본다(원본과 같음). 버전 비교는 app.history.access로 가린 버전끼리 하고,
  오래된 항목의 블록 미리보기는 지금 열 수 있는 블록만. 이 서버에서 더한 것: 공유 변경 항목(`kind: "permissions"`).
- 조회 기록은 읽을 수 있는 페이지만, 같은 사람·페이지는 30분에 한 번, 워크스페이스 설정 `page_view_analytics`가
  False면 남기지 않는다. 공개 페이지 조회는 없다(공유 계획 결정).
"""
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, insert, select

from app.databases.common import require_user
from app.history import record
from app.history.access import redact_version_data, role_of
from app.history.serialize import serialize_page
from app.history.store import EDIT_TYPES, page_activity, page_snapshots, page_views
from app.records.pages import PAGE_TYPES
from app.records.permissions import Lookup, is_space_member
from app.records.recordmap import RecordMapBuilder
from app.records.richtext import to_plain_text
from app.records.store import new_id
from app.rpc.errors import NotFoundError
from app.rpc.registry import RpcContext, rpc

PAGE_NOT_FOUND = "페이지를 찾을 수 없습니다."
DEFAULT_LIMIT = 60
MAX_LIMIT = 200
DIFF_ITEMS = 30  # 앞의 이만큼은 버전 비교(달라진 블록), 그 뒤는 건드린 블록 미리보기
VIEW_COALESCE_MS = 30 * 60_000
DAY_MS = 86_400_000
KST = ZoneInfo("Asia/Seoul")


async def _readable_page(lookup: Lookup, page_id: Any, user_id: str) -> dict:
    page = await lookup.block(page_id) if isinstance(page_id, str) and page_id else None
    if not page or await role_of(lookup, page["id"], user_id) == "none":
        raise NotFoundError(PAGE_NOT_FOUND)
    return page


def _limit(raw: Any, default: int, maximum: int) -> int:
    n = raw if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0 else default
    return min(n, maximum)


async def _add_users(lookup: Lookup, rm: RecordMapBuilder, ids) -> None:
    for uid in dict.fromkeys(ids):
        if isinstance(uid, str) and uid and not rm.has("lit_user", uid):
            await rm.add("lit_user", await lookup.get("lit_user", uid), "reader")


def _fmt(b: dict) -> dict:
    return b.get("format") if isinstance(b.get("format"), dict) else {}


def _props(b: dict) -> dict:
    return b.get("properties") if isinstance(b.get("properties"), dict) else {}


def diff_versions(page_id: str, prev: list[dict], nxt: list[dict], touched: set[str]) -> dict:
    """원본 diffVersions: 페이지 속성(제목·아이콘·표지)과 더한·고친·지운 블록(문서 순서, 앞 5개 + 나머지 수)."""
    prev_map = {b["id"]: b for b in prev}
    next_map = {b["id"]: b for b in nxt}
    props: list[dict] = []
    p0, p1 = prev_map.get(page_id), next_map.get(page_id)
    if p0 and p1:
        t0, t1 = to_plain_text(_props(p0).get("title")), to_plain_text(_props(p1).get("title"))
        if t0 != t1:
            props.append({"key": "title", "before": t0, "after": t1})
        for key, field in (("icon", "page_icon"), ("cover", "page_cover")):
            a, b = _fmt(p0).get(field), _fmt(p1).get(field)
            if a != b:
                props.append({"key": key, "before": a, "after": b})

    def key(b: dict) -> tuple:
        return b.get("type"), _props(b), _fmt(b).get("block_color"), b.get("checked")

    changes: list[dict] = []
    for b in nxt:
        if b["id"] == page_id:
            continue
        old = prev_map.get(b["id"])
        title = _props(b).get("title") or []
        if old is None:
            changes.append({"id": b["id"], "type": b.get("type"), "title": title, "status": "added"})
        elif key(old) != key(b):
            changes.append({"id": b["id"], "type": b.get("type"), "title": title, "status": "edited",
                            "before": _props(old).get("title") or []})
    for b in prev:
        if b["id"] == page_id or b["id"] in next_map:
            continue
        changes.append({"id": b["id"], "type": b.get("type"), "title": _props(b).get("title") or [], "status": "removed"})
    # 앞 버전이 없으면(첫 편집 묶음) 활동이 건드린 블록만
    relevant = changes if prev else [c for c in changes if c["id"] in touched]
    return {"props": props, "changes": relevant[:5], "moreChanges": max(0, len(relevant) - 5)}


def block_preview(b: dict | None) -> dict | None:
    """원본 blockPreview: 업데이트에 보이는 블록 글자(280자)."""
    if not b:
        return None
    text = to_plain_text(_props(b).get("title")).replace("‣", "").replace("⁍", "")[:280]
    return {"id": b["id"], "type": b.get("type"), "text": text, "alive": b.get("alive") is not False}


async def _permission_item(lookup: Lookup, rm: RecordMapBuilder, page: dict, a, user_id: str) -> dict:
    """공유 변경 항목(이 서버에서 더함). 그룹·팀 이름은 공유 메뉴처럼 보내고 사람은 레코드 맵으로."""
    data = a.data if isinstance(a.data, dict) else {}
    space = await lookup.space(page.get("space_id"))
    groups = ((space or {}).get("settings") or {}).get("groups") if isinstance((space or {}).get("settings"), dict) else None
    group_names = {g["id"]: g.get("name") or "" for g in groups or [] if isinstance(g, dict) and g.get("id")}
    member = is_space_member(space, user_id)
    out: list[dict] = []
    for c in data.get("changes") or []:
        if not isinstance(c, dict):
            continue
        c = {k: c[k] for k in ("type", "userId", "groupId", "teamId", "before", "after") if k in c}
        if c.get("userId"):
            await _add_users(lookup, rm, [c["userId"]])
        elif c.get("groupId"):
            # 워크스페이스 그룹 이름은 멤버에게만(게스트에게는 이름 없이)
            if member and c["groupId"] in group_names:
                c["name"] = group_names[c["groupId"]]
        elif c.get("teamId"):
            team = await lookup.team(c["teamId"])
            await rm.add("team", team)
            if team and rm.has("team", team["id"]):
                c["name"] = team.get("name") or ""
        out.append(c)
    item = {"id": a.id, "kind": "permissions", "userId": a.user_id, "time": a.last_time, "startTime": a.created_time,
            "permissionChanges": out}
    if "unlinked" in data:
        item["unlinked"] = bool(data["unlinked"])
    return item


@rpc("getPageUpdates")
async def get_page_updates(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """업데이트와 분석 › 업데이트: 편집(앞뒤 버전 비교), 댓글, 공유 변경. 최신 먼저."""
    uid = require_user(ctx)
    lookup = Lookup(ctx.db)
    page = await _readable_page(lookup, body.get("pageId"), uid)
    pid = page["id"]
    limit = _limit(body.get("limit"), DEFAULT_LIMIT, MAX_LIMIT)
    acts = (await ctx.db.execute(
        select(page_activity).where(page_activity.c.page_id == pid)
        .order_by(page_activity.c.created_time.desc()).limit(limit)
    )).all()
    rm = RecordMapBuilder(lookup, uid)
    # 비교에는 블록만 쓴다(데이터베이스 행 값은 읽지 않는다)
    live = await serialize_page(lookup, pid, with_databases=False) or {"blocks": [await lookup.block(pid)]}
    live_blocks = (await redact_version_data(lookup, pid, {"blocks": live["blocks"]}, uid))["blocks"]
    cache: dict[str, list[dict]] = {}

    async def snap_blocks(snap_id: str) -> list[dict]:
        if snap_id not in cache:
            col = page_snapshots.c.data["blocks"]
            blocks = (await ctx.db.execute(select(col).where(page_snapshots.c.id == snap_id))).scalar_one_or_none()
            cache[snap_id] = (await redact_version_data(lookup, pid, {"blocks": blocks or []}, uid))["blocks"]
        return cache[snap_id]

    items: list[dict] = []
    edits = 0
    for a in acts:
        if a.type == "permissions":
            items.append(await _permission_item(lookup, rm, page, a, uid))
            continue
        if a.type not in EDIT_TYPES:
            continue
        data = a.data if isinstance(a.data, dict) else {}
        touched = [x for x in data.get("blocks") or [] if isinstance(x, str)]
        item: dict[str, Any] = {"id": a.id, "kind": "created" if a.type == "created" else "edited", "userId": a.user_id,
                                "time": a.last_time, "startTime": a.created_time, "touchedTitle": pid in touched}
        if edits < DIFF_ITEMS:
            b0 = (await ctx.db.execute(
                select(page_snapshots.c.id).where(page_snapshots.c.page_id == pid, page_snapshots.c.created_time < a.created_time)
                .order_by(page_snapshots.c.created_time.desc()).limit(1))).first()
            b1 = (await ctx.db.execute(
                select(page_snapshots.c.id).where(page_snapshots.c.page_id == pid, page_snapshots.c.created_time >= a.last_time)
                .order_by(page_snapshots.c.created_time.asc()).limit(1))).first()
            prev = await snap_blocks(b0.id) if b0 else []
            nxt = await snap_blocks(b1.id) if b1 else live_blocks
            item.update(diff_versions(pid, prev, nxt, set(touched)))
            item["snapshotId"] = b1.id if b1 else None
        else:
            # 지금 열 수 있는 블록만(행 단위 규칙으로 가린 행, 공유를 끊은 하위 페이지는 빠진다)
            found = await lookup.get_many("block", [x for x in touched if x != pid][:50])
            previews = []
            for x in touched:
                b = found.get(x)
                if not b or await role_of(lookup, b["id"], uid) == "none":
                    continue
                if b.get("parent_table") == "collection":
                    from app.databases.propaccess import redact_database_record

                    b = await redact_database_record(lookup, "block", b, uid)
                p = block_preview(b)
                if p and p["text"]:
                    previews.append(p)
                if len(previews) >= 4:
                    break
            item["blocks"] = previews
        edits += 1
        items.append(item)
    # 댓글: 페이지와 그 안의(하위 페이지가 아닌) 블록의 토론
    for b in live_blocks:
        if b["id"] != pid and b.get("type") in PAGE_TYPES:
            continue
        for did in b.get("discussions") or []:
            d = await lookup.get("discussion", did) if isinstance(did, str) else None
            if not d or d.get("alive") is False:
                continue
            await rm.add("discussion", d)
            if not rm.has("discussion", d["id"]):
                continue  # 이 사람에게 가린 속성 값의 토론
            for idx, cid in enumerate(d.get("comments") or []):
                c = await lookup.get("comment", cid) if isinstance(cid, str) else None
                if not c or c.get("alive") is False:
                    continue
                await rm.add("comment", c)
                items.append({
                    "id": f"c:{c['id']}", "kind": "commented" if idx == 0 else "replied", "userId": c.get("created_by_id"),
                    "time": c.get("created_time") or 0, "discussionId": d["id"], "commentId": c["id"], "blockId": b["id"],
                    "resolved": bool(d.get("resolved")), "context": to_plain_text(d.get("context"))[:200],
                    "text": to_plain_text(c.get("text"))[:400],
                })
    items.sort(key=lambda i: i.get("time") or 0, reverse=True)
    items = items[:limit]
    await _add_users(lookup, rm, [*(i.get("userId") for i in items), page.get("created_by_id")])
    return {"items": items, "createdTime": page.get("created_time"), "createdBy": page.get("created_by_id"), "recordMap": rm.map}


def _views_enabled(space: dict | None) -> bool:
    settings = (space or {}).get("settings")
    return not (isinstance(settings, dict) and settings.get("page_view_analytics") is False)


@rpc("recordPageView")
async def record_page_view(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """페이지 조회 기록(분석). 로그인한 사람이 읽을 수 있는 페이지만."""
    if not ctx.user_id:
        return {"recorded": False}
    lookup = Lookup(ctx.db)
    page_id = body.get("pageId")
    page = await lookup.block(page_id) if isinstance(page_id, str) and page_id else None
    if not page or await role_of(lookup, page["id"], ctx.user_id) == "none":
        return {"recorded": False}
    if not _views_enabled(await lookup.space(page.get("space_id"))):
        return {"recorded": False}
    now = record.now_ms()
    recent = (await ctx.db.execute(select(page_views.c.id).where(
        page_views.c.page_id == page["id"], page_views.c.user_id == ctx.user_id, page_views.c.time > now - VIEW_COALESCE_MS,
    ).limit(1))).first()
    if recent is None:
        await ctx.db.execute(insert(page_views).values(
            id=new_id(), page_id=page["id"], space_id=page.get("space_id"), user_id=ctx.user_id, time=now))
        await ctx.db.commit()
    return {"recorded": True}


def _allows_history(settings_rec: dict | None, page_id: str) -> bool:
    """원본 allowsHistory: 페이지별 설정(분석 › 내 조회 기록 표시) 먼저, 그다음 설정 › 내 조회 기록 표시."""
    st = (settings_rec or {}).get("settings")
    st = st if isinstance(st, dict) else {}
    pages = st.get("page_view_history_pages")
    own = pages.get(page_id) if isinstance(pages, dict) else None
    if own in ("allow", "deny"):
        return own == "allow"
    pref = st.get("page_view_history")
    if pref is None:
        pref = "deny" if st.get("view_history") is False else "allow"
    return pref != "deny"


def _day_start(ms: int) -> int:
    """한국 시간 그날 0시(ms)."""
    d = datetime.fromtimestamp(ms / 1000, KST).replace(hour=0, minute=0, second=0, microsecond=0)
    return int(d.timestamp() * 1000)


@rpc("getPageStats")
async def get_page_stats(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """업데이트와 분석 › 분석: 날마다 조회(7~90일, 한국 시간), 조회한 사람, 편집한 사람."""
    uid = require_user(ctx)
    lookup = Lookup(ctx.db)
    page = await _readable_page(lookup, body.get("pageId"), uid)
    pid = page["id"]
    span = min(max(_limit(body.get("days"), 30, 90), 7), 90)
    today = _day_start(record.now_ms())
    starts = [_day_start(int((datetime.fromtimestamp(today / 1000, KST) - timedelta(days=span - 1 - i)).timestamp() * 1000))
              for i in range(span)]
    start = starts[0]
    rows = (await ctx.db.execute(
        select(page_views.c.user_id, page_views.c.time).where(page_views.c.page_id == pid, page_views.c.time >= start)
    )).all()
    buckets = [{"date": s, "total": 0, "unique": set()} for s in starts]
    for r in rows:
        i = next((k for k in range(span - 1, -1, -1) if r.time >= starts[k]), None)
        if i is None:
            continue
        buckets[i]["total"] += 1
        buckets[i]["unique"].add(r.user_id)
    totals = (await ctx.db.execute(
        select(func.count(), func.count(func.distinct(page_views.c.user_id))).where(page_views.c.page_id == pid)
    )).one()
    viewer_rows = (await ctx.db.execute(
        select(page_views.c.user_id, func.max(page_views.c.time).label("last"), func.count().label("n"))
        .where(page_views.c.page_id == pid).group_by(page_views.c.user_id)
        .order_by(func.max(page_views.c.time).desc()).limit(50)
    )).all()
    settings = await lookup.get_many("user_settings", [r.user_id for r in viewer_rows])
    viewers = [
        {"userId": r.user_id, "lastViewed": r.last, "views": r.n}
        for r in viewer_rows if r.user_id == uid or _allows_history(settings.get(r.user_id), pid)
    ]
    editor_rows = (await ctx.db.execute(
        select(page_activity.c.user_id, func.max(page_activity.c.last_time).label("last"))
        .where(page_activity.c.page_id == pid).group_by(page_activity.c.user_id)
        .order_by(func.max(page_activity.c.last_time).desc()).limit(20)
    )).all()
    editors = [{"userId": r.user_id, "lastEdited": r.last} for r in editor_rows]
    rm = RecordMapBuilder(lookup, uid)
    await _add_users(lookup, rm, [page.get("created_by_id"), *(v["userId"] for v in viewers), *(e["userId"] for e in editors)])
    me = await lookup.get("user_settings", uid)
    return {
        "days": [{"date": b["date"], "total": b["total"], "unique": len(b["unique"])} for b in buckets],
        "totalViews": totals[0] or 0, "uniqueViews": totals[1] or 0,
        "viewers": viewers, "editors": editors,
        "createdBy": page.get("created_by_id"), "createdTime": page.get("created_time"),
        "showViewHistory": _allows_history(me, pid),
        "analyticsDisabled": not _views_enabled(await lookup.space(page.get("space_id"))),
        "recordMap": rm.map,
    }
