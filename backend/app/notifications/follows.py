"""페이지 알림 받기(Notify me): 원본 apps/server/src/api/modules/notifications.ts의
findFollow·followersOf·notifyLevel·getPageNotifySettings·setPageNotifySettings를 옮긴 것.

구독은 `follow` 레코드(본인만 editor). 페이지는 all_comments·replies_and_mentions, 데이터베이스 행은
all_updates·important_updates도 고를 수 있다.
"""
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.databases.common import apply_as_user
from app.records.permissions import Lookup, effective_role
from app.records.recordmap import RecordMapBuilder
from app.records.store import new_id, now_ms, records
from app.rpc.errors import NotFoundError, UnauthorizedError
from app.rpc.registry import RpcContext, rpc

LEVELS = ("all_comments", "replies_and_mentions", "all_updates", "important_updates")


def _follows(page_id: str):
    return select(records.c.data).where(records.c.tbl == "follow", records.c.data["navigable_block_id"].astext == page_id)


async def find_follow(db: AsyncSession, user_id: str, page_id: str) -> dict | None:
    """원본 findFollow: 그 사람의 그 페이지 구독."""
    q = _follows(page_id).where(records.c.data["user_id"].astext == user_id).limit(1)
    return (await db.execute(q)).scalar_one_or_none()


async def followers_of(db: AsyncSession, page_id: str) -> list[dict]:
    """원본 followersOf: 구독을 끄지 않은(following이 False가 아닌) 구독들."""
    return [f for f in (await db.execute(_follows(page_id))).scalars() if f.get("following") is not False]


def notify_level(user_id: str, page: dict, follow: dict | None) -> str:
    """원본 notifyLevel: 구독 기록이 있으면 그 수준, 없으면 만든 사람은 all_comments, 나머지는 replies_and_mentions."""
    if follow:
        if follow.get("following") is False:
            return "replies_and_mentions"
        return (follow.get("follow_settings") or {}).get("level") or "all_comments"
    return "all_comments" if page.get("created_by_id") == user_id else "replies_and_mentions"


async def _readable_page(ctx: RpcContext, body: dict) -> tuple[str, dict]:
    if not ctx.user_id:
        raise UnauthorizedError("로그인이 필요합니다.")
    lookup = Lookup(ctx.db)
    page = await lookup.block(str(body.get("pageId") or ""))
    if not page or await effective_role(lookup, page["id"], ctx.user_id) == "none":
        raise NotFoundError("페이지를 찾을 수 없습니다.")
    return ctx.user_id, page


@rpc("getPageNotifySettings")
async def get_page_notify_settings(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid, page = await _readable_page(ctx, body)
    rm = RecordMapBuilder(Lookup(ctx.db), uid)
    f = await find_follow(ctx.db, uid, page["id"])
    if f:
        await rm.add("follow", f, "editor")
    return {"level": notify_level(uid, page, f), "followId": f["id"] if f else None, "recordMap": rm.map}


@rpc("setPageNotifySettings")
async def set_page_notify_settings(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid, page = await _readable_page(ctx, body)
    level = body.get("level")
    lv = level if level in LEVELS else "all_comments"
    # 업데이트 수준은 데이터베이스 행에만 있다
    if lv in ("all_updates", "important_updates") and page.get("parent_table") != "collection":
        lv = "all_comments"
    existing = await find_follow(ctx.db, uid, page["id"])
    fid = existing["id"] if existing else new_id()
    value = {
        "id": fid, "user_id": uid, "navigable_block_id": page["id"], "following": True,
        "created_time": existing.get("created_time") if existing else now_ms(),
        "space_id": page.get("space_id"), "follow_settings": {"level": lv},
    }
    op = {"pointer": {"table": "follow", "id": fid, "spaceId": page.get("space_id")}, "path": [], "command": "set",
          "args": value}
    changes = await apply_as_user(ctx, uid, page.get("space_id"), [op])
    rm = RecordMapBuilder(Lookup(ctx.db), uid)
    for ch in changes:
        await rm.add(ch.table, ch.record, "editor")
    return {"level": lv, "followId": fid, "recordMap": rm.map}
