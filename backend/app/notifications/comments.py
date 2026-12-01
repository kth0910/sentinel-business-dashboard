"""댓글·답글·반응 알림: 원본 apps/server/src/api/modules/comments.ts의 notifyComment·notifyReaction을 옮긴 것.

댓글 레코드는 화면이 applyChanges로 쓰고, 저장한 뒤 이 RPC를 불러 받은 편지함 알림을 만든다.
원본의 워크스페이스 밖 사람 요청 횟수 제한(hit)은 옮기지 않았다.
"""
from typing import Any

from app.databases.propaccess import property_thread_visible
from app.notifications.follows import find_follow, followers_of
from app.notifications.notify import mentioned_user_ids, push_notification, readable
from app.records.pages import page_id_of
from app.records.permissions import Lookup, effective_role
from app.records.serverwrite import ServerWrite
from app.records.suggest import summarize_suggestion, suggestion_text
from app.rpc.errors import NotFoundError, PermissionDenied, UnauthorizedError
from app.rpc.registry import RpcContext, rpc

_COMMENT_LEVELS = ("all_comments", "all_updates", "important_updates")


def _uid(ctx: RpcContext) -> str:
    if not ctx.user_id:
        raise UnauthorizedError("로그인이 필요합니다.")
    return ctx.user_id


async def comment_preview(lookup: Lookup, rt, max_len: int = 200, *, space_id: str | None = None) -> str:
    """원본 preview: 받은 편지함이 인용하는 댓글 본문(멘션은 이름, 남은 원자 글자는 @)."""
    text = await readable(lookup, rt, 100_000, space_id=space_id)
    return text.replace("‣", "@").replace("⁍", "@")[:max_len]


@rpc("notifyComment")
async def notify_comment(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = _uid(ctx)
    lookup = Lookup(ctx.db)
    c = await lookup.get("comment", str(body.get("commentId") or ""))
    if not c or c.get("alive") is False:
        raise NotFoundError("댓글을 찾을 수 없습니다.")
    if c.get("created_by_id") != uid:
        raise PermissionDenied("내가 쓴 댓글만 알릴 수 있습니다.")
    d = await lookup.get("discussion", c.get("parent_id"))
    block = await lookup.block(d.get("parent_id")) if d else None
    if not d or not block or await effective_role(lookup, block["id"], uid) == "none":
        raise NotFoundError("댓글을 찾을 수 없습니다.")
    page = await lookup.block(await page_id_of(lookup, block)) or block
    comment_ids = d.get("comments") if isinstance(d.get("comments"), list) else []
    first = bool(comment_ids) and comment_ids[0] == c["id"]
    suggestion = bool(c.get("suggestion")) and d.get("type") == "suggestion" and first

    recipients: dict[str, str] = {}
    for u in mentioned_user_ids(c.get("text")):
        recipients[u] = "mention"
    if not body.get("editedMentionsOnly"):
        # 답글은 그 토론에 댓글을 쓴 사람 모두에게
        for cid in comment_ids:
            pc = await lookup.get("comment", cid)
            if pc and pc["id"] != c["id"] and pc.get("alive") is not False and pc.get("created_by_id"):
                recipients.setdefault(pc["created_by_id"], "comment")
        # "알림 받기: 모든 댓글" 구독자(데이터베이스 행의 업데이트 수준도 댓글을 포함한다)
        for f in await followers_of(ctx.db, page["id"]):
            level = (f.get("follow_settings") or {}).get("level") or "all_comments"
            if level in _COMMENT_LEVELS and f.get("user_id"):
                recipients.setdefault(f["user_id"], "comment")
        # 구독 기록이 없으면 페이지를 만든 사람은 기본으로 모든 댓글을 받는다
        creator = page.get("created_by_id")
        if creator and not await find_follow(ctx.db, creator, page["id"]):
            recipients.setdefault(creator, "comment")

    muted = d.get("muted_user_ids") if isinstance(d.get("muted_user_ids"), list) else []
    space_id = block.get("space_id")
    if suggestion:
        activity = {"page_id": page["id"], "text": suggestion_text(summarize_suggestion(
            (block.get("properties") or {}).get("title"), d["id"])), "kind": "suggestion"}
    else:
        activity = {
            "page_id": page["id"], "text": await comment_preview(lookup, c.get("text"), 400, space_id=space_id),
            "context": await comment_preview(lookup, d.get("context"), space_id=space_id),
            "kind": "comment" if first else "reply",
        }
    n = 0
    async with ServerWrite(ctx.db) as w:
        for target, type in recipients.items():
            if target == uid or (type != "mention" and target in muted):
                continue
            if await effective_role(lookup, block["id"], target) == "none":
                continue
            # 데이터베이스 속성 값의 토론은 그 값을 볼 수 있는 사람에게만
            if not await property_thread_visible(lookup, d, target):
                continue
            await push_notification(
                w, user_id=target, space_id=space_id, type=type, navigable_block_id=block["id"], actor_id=uid,
                discussion_id=d["id"], comment_id=c["id"], activity=activity,
            )
            n += 1
    return {"notified": n}


@rpc("notifyReaction")
async def notify_reaction(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = _uid(ctx)
    lookup = Lookup(ctx.db)
    c = await lookup.get("comment", str(body.get("commentId") or ""))
    author = (c or {}).get("created_by_id")
    if not c or not author or author == uid:
        return {"notified": 0}
    d = await lookup.get("discussion", c.get("parent_id"))
    block = await lookup.block(d.get("parent_id")) if d else None
    if (not d or not block or await effective_role(lookup, block["id"], author) == "none"
            or not await property_thread_visible(lookup, d, author)):
        return {"notified": 0}
    # 그 토론을 볼 수 있고 실제로 그 이모지로 반응한 사람만 작성자에게 알린다
    e = str(body.get("emoji") or "")[:64]
    reactions = c.get("reactions") if isinstance(c.get("reactions"), dict) else {}
    who = reactions.get(e) if isinstance(reactions.get(e), list) else []
    if await effective_role(lookup, block["id"], uid) == "none" or uid not in who:
        return {"notified": 0}
    async with ServerWrite(ctx.db) as w:
        await push_notification(
            w, user_id=author, space_id=block.get("space_id"), type="comment", navigable_block_id=block["id"],
            actor_id=uid, discussion_id=d["id"], comment_id=c["id"],
            activity={"page_id": await page_id_of(lookup, block), "reaction": e,
                      "text": await comment_preview(lookup, c.get("text"), space_id=block.get("space_id")),
                      "kind": "reaction"},
        )
    return {"notified": 1}
