"""템플릿 갤러리 RPC: 원본 litpage-ref/apps/server/src/api/modules/templates.ts.

  listTemplates {}                                → {templates: [메타 + pageId, outline, adds, rating, reviews, updatedTime, added]}
  getTemplatePreview {templateId}                 → {pageId, recordMap}  (읽기 전용 미리 보기)
  getTemplate {templateId, spaceId, parent?}      → {pageId, recordMap}  (개인 페이지 또는 parent 페이지 안에 복사)
  getTemplate {templateId, spaceId, applyTo}      → {pageId, recordMap}  (빈 페이지가 템플릿이 된다)
  getTemplateReviews / reviewTemplate / getAddedTemplates
  applyTemplateToDatabase {templateId, blockId}   → {blockId, collectionId, recordMap}  (빈 데이터베이스가 템플릿의 데이터 소스를 받는다)

원본과 다른 점: 원본은 서버마다 숨은 "템플릿 갤러리" 공간에 템플릿 페이지를 한 번 만들어 두고 거기서 복사했다.
여기서는 DB에 공간을 만들지 않고, 명세(catalog.py)에서 레코드를 메모리로 만든다. 미리 보기는 템플릿마다 늘 같은 ID
(uuid5)로 만들어 읽기 전용(reader)으로 보내고, 추가·적용은 새 ID로 만들어 `apply_as_user`로 쓴다(권한 검사 포함).
그래서 복사본에 `copied_from`이 없다. 추가 기록(template_adds)은 레코드 쓰기와 같은 트랜잭션에 들어간다.
"""
import uuid
from datetime import date
from typing import Any

from sqlalchemy import BigInteger, Column, Index, Integer, String, Table, Text, func, insert, select

from app.databases.common import apply_as_user, record_map_of, require_user
from app.databases.rules import DATABASE_BLOCK_TYPES
from app.db import Base
from app.records.permissions import Lookup, effective_role, is_space_member, role_at_least
from app.records.recordmap import RecordMapBuilder
from app.records.richtext import to_plain_text
from app.records.seed import space_view_of
from app.records.store import children_of, get_record, new_id, now_ms
from app.rpc.errors import NotFoundError, PermissionDenied, RpcError, ValidationError
from app.rpc.registry import RpcContext, rpc
from app.templates.catalog import BY_ID, CREATOR, TEMPLATES, TemplateDef
from app.templates.spec import SpecBuilder

template_adds = Table(
    "template_adds",
    Base.metadata,
    Column("id", String, primary_key=True),
    Column("template_id", String, nullable=False),
    Column("user_id", String, nullable=False),
    Column("space_id", String),
    Column("page_id", String),
    Column("time", BigInteger, nullable=False),
    Index("ix_template_adds_template", "template_id"),
    Index("ix_template_adds_user", "user_id", "time"),
)

template_reviews = Table(
    "template_reviews",
    Base.metadata,
    Column("template_id", String, primary_key=True),
    Column("user_id", String, primary_key=True),
    Column("rating", Integer, nullable=False),
    Column("title", Text),
    Column("name", Text),
    Column("text", Text),
    Column("time", BigInteger, nullable=False),
)

# 템플릿 목록이 함께 배포되므로 "마지막 업데이트"는 목록을 낸 날(원본과 같은 값)
CATALOG_UPDATED = 1_789_430_400_000  # Date.UTC(2026, 8, 15) = 2026-09-15
# 미리 보기 레코드가 속하는 (DB에 없는) 공간과 만든 이. 늘 같은 값이라 화면이 미리 보기를 기억해도 된다.
GALLERY_SPACE_ID = "6a1f3c52-0c8e-5b7e-9d0e-7a4c1b2e8f10"
TEMPLATE_USER_ID = "3d9b7e21-5f4a-5c3b-8e1d-2b6a9c0f4e77"
_NS = uuid.UUID("b8f1d2a4-7c3e-4f5a-9b6d-0e1f2a3b4c5d")
PREVIEW_LIMIT = 1500

NOT_FOUND = "템플릿을 찾을 수 없습니다."
NOT_ALLOWED = "이 작업을 할 권한이 없습니다."


class ConflictError(RpcError):
    status = 409
    name = "ConflictError"


# ---------- 명세 → 레코드 ----------

def _template(template_id: Any) -> TemplateDef:
    t = BY_ID.get(template_id) if isinstance(template_id, str) else None
    if t is None:
        raise NotFoundError(NOT_FOUND)
    return t


def _preview_ids(template_id: str):
    n = 0

    def make() -> str:
        nonlocal n
        n += 1
        return str(uuid.uuid5(_NS, f"{template_id}:{n}"))

    return make


_preview_cache: dict[tuple[str, str], tuple[str, list[tuple[str, dict]]]] = {}


def preview(t: TemplateDef) -> tuple[str, list[tuple[str, dict]]]:
    """미리 보기 레코드(늘 같은 ID). 날짜가 들어가므로 하루 단위로 기억한다."""
    key = (t.id, date.today().isoformat())
    hit = _preview_cache.get(key)
    if hit is None:
        if len(_preview_cache) > 4 * len(TEMPLATES):
            _preview_cache.clear()
        b = SpecBuilder(GALLERY_SPACE_ID, TEMPLATE_USER_ID, CATALOG_UPDATED, _preview_ids(t.id))
        root = b.block(t.build(), GALLERY_SPACE_ID, "space")
        hit = (root, b.records)
        _preview_cache[key] = hit
    return hit


def _plain(rt: Any) -> str:
    try:
        return to_plain_text(rt) if isinstance(rt, list) else ""
    except (TypeError, IndexError, KeyError):
        return ""


def outline_of(root_id: str, recs: list[tuple[str, dict]]) -> dict | None:
    """갤러리 썸네일용 요약(원본 outlineOf): 앞쪽 블록들, 또는 데이터베이스의 열과 행."""
    by = {(t, r["id"]): r for t, r in recs}
    root = by.get(("block", root_id))
    if not root:
        return None

    def cut(rt: Any) -> str:
        return _plain(rt)[:80]

    def db_outline(b: dict) -> dict | None:
        col = by.get(("collection", b.get("collection_id")))
        if not col:
            return None
        view = by.get(("collection_view", (b.get("view_ids") or [None])[0]))
        schema = col.get("schema") or {}
        props = ["title", *(k for k in schema if k != "title")][:4]
        order = (view or {}).get("page_sort") or []
        rows = [by[("block", i)] for i in order if ("block", i) in by]
        return {
            "name": cut(col.get("name")), "view": (view or {}).get("type") or "table",
            "columns": [{"name": (schema.get(p) or {}).get("name", ""), "type": (schema.get(p) or {}).get("type", "text")} for p in props],
            "rows": [{"icon": (r.get("format") or {}).get("page_icon") or "",
                      "cells": [cut((r.get("properties") or {}).get(p)).split(",")[0] for p in props]} for r in rows[:6]],
        }

    if root.get("type") == "collection_view_page":
        return {"db": db_outline(root)}
    blocks = []
    for cid in (root.get("content") or [])[:16]:
        b = by.get(("block", cid))
        if not b:
            continue
        item: dict = {"t": b.get("type"), "x": cut((b.get("properties") or {}).get("title")),
                      "c": ((b.get("properties") or {}).get("checked") or [[None]])[0][0] == "Yes"}
        icon = (b.get("format") or {}).get("page_icon")
        if icon:
            item["i"] = icon
        if b.get("type") == "collection_view":
            item["db"] = db_outline(b)
        blocks.append(item)
    return {"blocks": blocks}


def _set_ops(recs: list[tuple[str, dict]], space_id: str) -> list[dict]:
    return [{"pointer": {"table": t, "id": r["id"], "spaceId": space_id}, "path": [], "command": "set", "args": r} for t, r in recs]


async def _note_add(ctx: RpcContext, template_id: str, uid: str, space_id: str, page_id: str) -> None:
    """추가 기록. 바로 뒤의 `apply_as_user`가 같은 트랜잭션으로 커밋한다(거절되면 함께 되돌린다)."""
    await ctx.db.execute(insert(template_adds).values(
        id=new_id(), template_id=template_id, user_id=uid, space_id=space_id, page_id=page_id, time=now_ms()))


async def _is_blank_page(lookup: Lookup, p: dict) -> bool:
    """템플릿을 적용할 수 있는 페이지: 데이터베이스 행이 아닌 일반 페이지이고, 빈 텍스트 블록만 있다."""
    if p.get("type") != "page" or p.get("parent_table") == "collection":
        return False
    for cid in p.get("content") or []:
        c = await lookup.block(cid)
        if c and c.get("alive") is not False and not (c.get("type") == "text" and not _plain((c.get("properties") or {}).get("title"))):
            return False
    return True


def _find_db(spec: dict) -> dict | None:
    """명세 트리에서 처음 나오는 데이터베이스 명세."""
    if spec.get("type") in DATABASE_BLOCK_TYPES and spec.get("db"):
        return spec["db"]
    for c in spec.get("children") or []:
        found = _find_db(c)
        if found:
            return found
    return None


async def _stats(ctx: RpcContext, uid: str) -> tuple[dict, dict, set]:
    adds = {r[0]: int(r[1]) for r in (await ctx.db.execute(
        select(template_adds.c.template_id, func.count()).group_by(template_adds.c.template_id))).all()}
    ratings = {r[0]: (float(r[1]), int(r[2])) for r in (await ctx.db.execute(
        select(template_reviews.c.template_id, func.avg(template_reviews.c.rating), func.count())
        .group_by(template_reviews.c.template_id))).all()}
    mine = set((await ctx.db.execute(
        select(template_adds.c.template_id).where(template_adds.c.user_id == uid).distinct())).scalars().all())
    return adds, ratings, mine


async def _has_added(ctx: RpcContext, template_id: str, uid: str) -> bool:
    row = (await ctx.db.execute(select(template_adds.c.id).where(
        template_adds.c.template_id == template_id, template_adds.c.user_id == uid).limit(1))).first()
    return row is not None


# ---------- RPC ----------

@rpc("listTemplates")
async def list_templates(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    adds, ratings, mine = await _stats(ctx, uid)
    out = []
    for t in TEMPLATES:
        root, recs = preview(t)
        rating = ratings.get(t.id)
        out.append({
            **t.meta(), "pageId": root, "outline": outline_of(root, recs),
            "adds": adds.get(t.id, 0), "rating": rating[0] if rating else None, "reviews": rating[1] if rating else 0,
            "updatedTime": CATALOG_UPDATED, "added": t.id in mine,
        })
    return {"templates": out}


@rpc("getTemplatePreview")
async def get_template_preview(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """미리 보기 레코드를 읽기 전용으로. DB에 없는 레코드라 역할은 정해서(reader) 넣는다."""
    uid = require_user(ctx)
    t = _template(body.get("templateId"))
    root, recs = preview(t)
    rm = RecordMapBuilder(Lookup(ctx.db), uid)
    for table, rec in recs[:PREVIEW_LIMIT]:
        await rm.add(table, rec, "reader")
    await rm.add("lit_user", {"id": TEMPLATE_USER_ID, "name": CREATOR}, "reader")
    return {"pageId": root, "recordMap": rm.map}


@rpc("getTemplate")
async def get_template(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    t = _template(body.get("templateId"))
    lookup = Lookup(ctx.db)
    space_id = body.get("spaceId") if isinstance(body.get("spaceId"), str) else None
    space = await lookup.space(space_id)
    if not space or not is_space_member(space, uid):
        raise PermissionDenied("이 워크스페이스의 멤버가 아닙니다.")
    sid = space["id"]
    builder = SpecBuilder(sid, uid, now_ms(), new_id)
    spec = t.build()

    apply_to = body.get("applyTo")
    if apply_to:
        p = await lookup.block(apply_to if isinstance(apply_to, str) else None)
        if (not p or p.get("alive") is False or p.get("space_id") != sid
                or not role_at_least(await effective_role(lookup, p["id"], uid), "read_and_write")):
            raise PermissionDenied(NOT_ALLOWED)
        if not await _is_blank_page(lookup, p):
            raise ValidationError("빈 페이지에만 템플릿을 적용할 수 있습니다.")
        extra = {"id": p["id"]}
        if p.get("permissions"):
            extra["permissions"] = p["permissions"]
        root = builder.block(spec, p.get("parent_id"), p.get("parent_table"), extra)
        top = next(r for tb, r in builder.records if tb == "block" and r["id"] == root)
        # 만든 사람·시각은 그 페이지 것 그대로(없던 값을 새로 넣으면 guard가 작성자 변경으로 거절한다)
        for k in ("created_time", "created_by_id", "created_by_table"):
            if k in p:
                top[k] = p[k]
            else:
                top.pop(k, None)
        title = (p.get("properties") or {}).get("title")
        if _plain(title):
            top["properties"] = {**(top.get("properties") or {}), "title": title}
        ops = _set_ops(builder.records, sid)
        # 빈 페이지에 있던 (빈) 블록은 템플릿 내용으로 바뀐다
        ops += [{"pointer": {"table": "block", "id": cid, "spaceId": sid}, "path": [], "command": "update", "args": {"alive": False}}
                for cid in p.get("content") or []]
        await _note_add(ctx, t.id, uid, sid, p["id"])
        changes = await apply_as_user(ctx, uid, sid, ops)
        return {"pageId": p["id"], "recordMap": await record_map_of(ctx.db, uid, changes)}

    parent = body.get("parent") if isinstance(body.get("parent"), dict) else {}
    if parent.get("kind") == "page" and parent.get("pageId"):
        p = await lookup.block(parent["pageId"] if isinstance(parent["pageId"], str) else None)
        if (not p or p.get("alive") is False or p.get("space_id") != sid
                or not role_at_least(await effective_role(lookup, p["id"], uid), "read_and_write")):
            raise PermissionDenied(NOT_ALLOWED)
        root = builder.block(spec, p["id"], "block")
        place = {"pointer": {"table": "block", "id": p["id"], "spaceId": sid}, "path": ["content"],
                 "command": "listAfter", "args": {"id": root}}
    else:
        sv = await space_view_of(ctx.db, uid, sid)
        if not sv:
            raise NotFoundError("워크스페이스 보기를 찾을 수 없습니다.")
        root = builder.block(spec, sid, "space", {"permissions": [{"type": "user_permission", "role": "editor", "user_id": uid}]})
        place = {"pointer": {"table": "space_view", "id": sv["id"], "spaceId": sid}, "path": ["private_pages"],
                 "command": "listBefore", "args": {"id": root}}
    await _note_add(ctx, t.id, uid, sid, root)
    changes = await apply_as_user(ctx, uid, sid, [*_set_ops(builder.records, sid), place])
    return {"pageId": root, "recordMap": await record_map_of(ctx.db, uid, changes)}


@rpc("applyTemplateToDatabase")
async def apply_template_to_database(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """빈 데이터베이스가 템플릿의 데이터 소스(속성·보기·예시 행)를 받는다. 블록의 자리·종류·속성(제목)은 그대로,
    이미 적어 둔 데이터베이스 이름도 그대로 둔다. 원래의 빈 데이터 소스(이 블록이 가진 것)와 보기는 지운다."""
    uid = require_user(ctx)
    t = _template(body.get("templateId"))
    lookup = Lookup(ctx.db)
    block_id = body.get("blockId")
    block = await lookup.block(block_id if isinstance(block_id, str) else None)
    if not block or block.get("alive") is False or block.get("type") not in DATABASE_BLOCK_TYPES:
        raise NotFoundError("데이터베이스를 찾을 수 없습니다.")
    if not role_at_least(await effective_role(lookup, block["id"], uid), "read_and_write"):
        raise PermissionDenied(NOT_ALLOWED)
    own = await lookup.collection(block.get("collection_id"))
    if own and any(r.get("alive") and r.get("parent_table") == "collection" for r in await children_of(ctx.db, "block", own["id"])):
        raise ValidationError("빈 데이터베이스에만 템플릿을 적용할 수 있습니다.")
    db_spec = _find_db(t.build())
    if not db_spec:
        raise ValidationError("이 템플릿에는 데이터베이스가 없습니다.")
    sid = block.get("space_id")
    builder = SpecBuilder(sid, uid, now_ms(), new_id)
    cid, view_ids = builder.database(db_spec, block["id"])
    if own and _plain(own.get("name")):
        col = next(r for tb, r in builder.records if tb == "collection" and r["id"] == cid)
        col["name"] = own["name"]
    fmt = {**(block.get("format") or {}), "collection_pointer": {"id": cid, "table": "collection", "spaceId": sid}}
    ops = _set_ops(builder.records, sid)
    ops.append({"pointer": {"table": "block", "id": block["id"], "spaceId": sid}, "path": [], "command": "update",
                "args": {"collection_id": cid, "view_ids": view_ids, "format": fmt}})
    # 원래의 빈 데이터 소스(이 블록이 가진 것만)와 보기는 지운다. 연결된 보기는 가리키는 곳만 바뀐다.
    if own and own.get("parent_id") == block["id"]:
        ops.append({"pointer": {"table": "collection", "id": own["id"], "spaceId": sid}, "path": [], "command": "update", "args": {"alive": False}})
    for vid in block.get("view_ids") or []:
        ops.append({"pointer": {"table": "collection_view", "id": vid, "spaceId": sid}, "path": [], "command": "update", "args": {"alive": False}})
    await _note_add(ctx, t.id, uid, sid, block["id"])
    changes = await apply_as_user(ctx, uid, sid, ops)
    return {"blockId": block["id"], "collectionId": cid, "recordMap": await record_map_of(ctx.db, uid, changes)}


def _review(r: Any) -> dict:
    return {"userId": r.user_id, "rating": r.rating, "title": r.title or "", "name": r.name or "", "text": r.text or "", "time": r.time}


@rpc("getTemplateReviews")
async def get_template_reviews(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """평가 목록(최근 것부터), 별점 1–5 분포, 내 평가, 평가할 수 있는지(추가했고 아직 평가하지 않음)."""
    uid = require_user(ctx)
    t = _template(body.get("templateId"))
    rows = (await ctx.db.execute(select(template_reviews).where(template_reviews.c.template_id == t.id)
                                 .order_by(template_reviews.c.time.desc()).limit(200))).all()
    histogram = [sum(1 for r in rows if r.rating == star) for star in range(1, 6)]
    mine = next((r for r in rows if r.user_id == uid), None)
    if mine is None:
        mine = (await ctx.db.execute(select(template_reviews).where(
            template_reviews.c.template_id == t.id, template_reviews.c.user_id == uid))).first()
    added = await _has_added(ctx, t.id, uid)
    return {"reviews": [_review(r) for r in rows], "histogram": histogram,
            "mine": _review(mine) if mine else None, "canReview": added and mine is None}


@rpc("reviewTemplate")
async def review_template(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """템플릿을 추가한 사람이 한 번 평가한다(별점 1–5, 제목, 내용, 보일 이름)."""
    uid = require_user(ctx)
    t = _template(body.get("templateId"))
    if not await _has_added(ctx, t.id, uid):
        raise PermissionDenied("템플릿을 워크스페이스에 추가한 뒤에 평가할 수 있습니다.")
    try:
        rating = round(float(body.get("rating")))
    except (TypeError, ValueError, OverflowError):
        rating = 0
    if not 1 <= rating <= 5:
        raise ValidationError("별점을 골라 주세요.")
    title = str(body.get("title") or "").strip()
    text = str(body.get("text") or "").strip()
    if len(title) > 100:
        raise ValidationError("평가 제목은 100자 이내로 써 주세요.")
    if len(text) > 1500:
        raise ValidationError("평가는 1,500자 이내로 써 주세요.")
    user = await get_record(ctx.db, "lit_user", uid)
    shown = str(body.get("name") or "").strip()[:100] or (user or {}).get("name") or ""
    exists = (await ctx.db.execute(select(template_reviews.c.rating).where(
        template_reviews.c.template_id == t.id, template_reviews.c.user_id == uid))).first()
    if exists:
        raise ConflictError("이미 이 템플릿을 평가했습니다.")
    await ctx.db.execute(insert(template_reviews).values(
        template_id=t.id, user_id=uid, rating=rating, title=title, name=shown, text=text, time=now_ms()))
    await ctx.db.commit()
    return {}


@rpc("getAddedTemplates")
async def get_added_templates(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """마켓플레이스 › 추가함: 이 사람이 추가한 템플릿(최근 것부터)과 마지막으로 추가한 곳(아직 열 수 있으면)."""
    uid = require_user(ctx)
    rows = (await ctx.db.execute(
        select(template_adds.c.template_id, func.max(template_adds.c.time).label("time"), func.count().label("n"))
        .where(template_adds.c.user_id == uid).group_by(template_adds.c.template_id)
        .order_by(func.max(template_adds.c.time).desc()).limit(200))).all()
    lookup = Lookup(ctx.db)
    rm = RecordMapBuilder(lookup, uid)
    out = []
    for r in rows:
        last = (await ctx.db.execute(select(template_adds.c.page_id, template_adds.c.space_id).where(
            template_adds.c.user_id == uid, template_adds.c.template_id == r.template_id)
            .order_by(template_adds.c.time.desc()).limit(1))).first()
        page = await lookup.block(last.page_id) if last and last.page_id else None
        can_open = bool(page and page.get("alive") and await effective_role(lookup, page["id"], uid) != "none")
        if can_open:
            await rm.add("block", page)
        mine = (await ctx.db.execute(select(template_reviews.c.rating).where(
            template_reviews.c.template_id == r.template_id, template_reviews.c.user_id == uid))).first()
        out.append({"templateId": r.template_id, "time": r.time, "times": int(r.n), "pageId": page["id"] if can_open else None,
                    "spaceId": last.space_id if last else None, "myRating": mine.rating if mine else None})
    return {"added": out, "recordMap": rm.map}
