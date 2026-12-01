"""받은 편지함 RPC: 원본 apps/server/src/api/modules/inbox.ts의 getInbox·countUnreadInbox와 일괄 읽음·보관.

개별 알림의 읽음·보관은 화면이 applyChanges의 notification update로 하므로 여기에는 일괄 RPC만 있다.
일괄 쓰기는 사용자를 대신하는 쓰기라 apply_as_user(guard가 본인 알림인지 다시 본다)로 한다.
"""
from typing import Any

from sqlalchemy import select

from app.databases.common import apply_as_user
from app.databases.propaccess import property_thread_visible
from app.notifications.notify import is_unread, my_notifications, unread_count
from app.records.pages import PAGE_TYPES, add_ancestors, page_id_of
from app.records.permissions import Lookup, effective_role
from app.records.recordmap import RecordMapBuilder
from app.records.store import records
from app.rpc.errors import UnauthorizedError
from app.rpc.registry import RpcContext, rpc

_GROUPS = {
    "access": ("invite", "access_request", "access_requested", "access_granted", "team_join_requested"),
    "discussions": ("comment", "reply", "reaction"),
    "mentions": ("mention", "property_mention", "reminder"),
    "automations": ("button", "automation", "agent"),
    "workspace": ("space_invite", "team_invite", "team_join_approved", "space_member_requested", "workspace"),
}
_GROUP_OF = {t: g for g, types in _GROUPS.items() for t in types}


def inbox_type_of(type: str) -> str:
    """원본 inboxTypeOf: 알림 종류 → 받은 편지함 필터 그룹(모르는 종류는 updates)."""
    return _GROUP_OF.get(type, "updates")


def _uid(ctx: RpcContext) -> str:
    if not ctx.user_id:
        raise UnauthorizedError("로그인이 필요합니다.")
    return ctx.user_id


async def page_of_notification(lookup: Lookup, n: dict) -> dict | None:
    """원본 pageOfNotification: activity.page_id, 아니면 navigable_block_id가 들어 있는 페이지."""
    pid = (n.get("activity") or {}).get("page_id")
    if isinstance(pid, str) and pid:
        return await lookup.block(pid)
    b = await lookup.block(n.get("navigable_block_id"))
    if not b:
        return None
    return await lookup.block(await page_id_of(lookup, b)) or b


@rpc("getInbox")
async def get_inbox(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = _uid(ctx)
    sid = str(body.get("spaceId") or "")
    status = body.get("status")
    st = status if status in ("unread", "archived", "workspace") else "all"
    types = body.get("types")
    allowed = {str(t) for t in types} if isinstance(types, list) and types else None
    lookup = Lookup(ctx.db)
    rm = RecordMapBuilder(lookup, uid)

    async def visible(block_id) -> bool:
        return isinstance(block_id, str) and await effective_role(lookup, block_id, uid) != "none"

    notification_ids: list[str] = []
    items: list[dict] = []
    if st != "workspace":
        for n in await my_notifications(lookup, uid, sid):
            if st == "unread" and not is_unread(n):
                continue
            if st == "archived" and not n.get("archived"):
                continue
            if st == "all" and n.get("archived"):
                continue
            group = inbox_type_of(n.get("type") or "")
            if allowed is not None and group not in allowed:
                continue
            act = n.get("activity") or {}
            page = await page_of_notification(lookup, n)
            if page and not await visible(page["id"]):
                # 게스트 초대 요청은 페이지를 못 보는 워크스페이스 소유자에게도 간다: 항목은 남기고 페이지만 숨긴다
                if n.get("type") == "access_requested" and act.get("kind") == "guest_invite":
                    page = None
                else:
                    continue
            discussion = await lookup.get("discussion", n.get("discussion_id")) if n.get("discussion_id") else None
            if n.get("discussion_id") and not await property_thread_visible(lookup, discussion, uid):
                continue
            await rm.add("notification", n, "editor")
            if page:
                await rm.add("block", page)
                await add_ancestors(lookup, rm, page)
                if page.get("collection_id"):
                    await rm.add("collection", await lookup.collection(page["collection_id"]))
            nav = n.get("navigable_block_id")
            if nav and nav != (page or {}).get("id"):
                await rm.add("block", await lookup.block(nav))
            if n.get("actor_id"):
                await rm.add("lit_user", await lookup.get("lit_user", n["actor_id"]), "reader")
            # 토론과 마지막 댓글들: 받은 편지함에서 대화를 보여 주고 바로 답글을 달 수 있게
            if discussion and await visible(discussion.get("parent_id")):
                await rm.add("discussion", discussion)
                await rm.add("block", await lookup.block(discussion.get("parent_id")))
                comment_ids = discussion.get("comments") if isinstance(discussion.get("comments"), list) else []
                for cid in comment_ids[-20:]:
                    c = await lookup.get("comment", cid)
                    if not c:
                        continue
                    await rm.add("comment", c)
                    await rm.add("lit_user", await lookup.get("lit_user", c.get("created_by_id")), "reader")
            if act.get("team_id"):
                await rm.add("team", await lookup.team(act["team_id"]))
            if act.get("resolved_by_id"):
                await rm.add("lit_user", await lookup.get("lit_user", act["resolved_by_id"]), "reader")
            item: dict[str, Any] = {"id": n["id"], "pageId": page["id"] if page else None, "group": group}
            if n.get("type") == "access_requested" and page and n.get("actor_id"):
                item["requesterRole"] = await effective_role(lookup, page["id"], n["actor_id"])
            notification_ids.append(n["id"])
            items.append(item)

    # "모든 워크스페이스 업데이트": 워크스페이스에서 최근 편집된 페이지
    updates: list[dict] = []
    if st == "workspace":
        q = (
            select(records.c.data)
            .where(
                records.c.tbl == "block", records.c.space_id == sid, records.c.alive.is_not(False),
                records.c.data["type"].astext.in_(PAGE_TYPES),
            )
            .order_by(records.c.last_edited_time.desc().nulls_last())
            .limit(300)
        )
        for b in (await ctx.db.execute(q)).scalars():
            if b.get("parent_table") == "collection" or not await visible(b["id"]):
                continue
            await rm.add("block", b)
            await add_ancestors(lookup, rm, b)
            await rm.add("lit_user", await lookup.get("lit_user", b.get("last_edited_by_id")), "reader")
            edited, created = b.get("last_edited_time") or 0, b.get("created_time") or 0
            updates.append({
                "pageId": b["id"], "editorId": b.get("last_edited_by_id"), "time": edited,
                "created": abs(edited - created) < 60_000,
            })
            if len(updates) >= 100:
                break

    return {
        "notificationIds": notification_ids, "items": items, "updates": updates,
        "unreadCount": await unread_count(lookup, uid, sid), "recordMap": rm.map,
    }


@rpc("countUnreadInbox")
async def count_unread_inbox(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = _uid(ctx)
    return {"count": await unread_count(Lookup(ctx.db), uid, str(body.get("spaceId") or ""))}


async def _update_all(ctx: RpcContext, body: dict, keep, patch: dict) -> dict[str, Any]:
    """원본 updateNotifications: 고른 본인 알림에 patch를 공간별로 묶어 apply_as_user로 쓴다."""
    uid = _uid(ctx)
    targets = [n for n in await my_notifications(Lookup(ctx.db), uid, str(body.get("spaceId") or "")) if keep(n)]
    by_space: dict[str, list[dict]] = {}
    for n in targets:
        by_space.setdefault(n.get("space_id") or "", []).append(
            {"pointer": {"table": "notification", "id": n["id"], "spaceId": n.get("space_id")},
             "path": [], "command": "update", "args": patch}
        )
    for space_id, ops in by_space.items():
        await apply_as_user(ctx, uid, space_id, ops)
    return {"count": len(targets)}


@rpc("markAllNotificationsReadInSpace")
async def mark_all_read(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    return await _update_all(ctx, body, is_unread, {"read": True})


@rpc("archiveReadNotifications")
async def archive_read(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    return await _update_all(ctx, body, lambda n: n.get("read") and not n.get("archived"), {"archived": True})


@rpc("archiveAllNotifications")
async def archive_all(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    return await _update_all(ctx, body, lambda n: not n.get("archived"), {"archived": True})
