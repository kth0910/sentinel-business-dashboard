"""본문 @멘션 알림: 원본 apps/server/src/api/modules/mentions.ts의 notifyMentions를 옮긴 것.

화면이 멘션을 넣은 블록을 저장한 뒤 부른다. 서버는 블록 본문에 실제로 멘션되어 있고 그 블록을 볼 수 있는
사람에게만, 본인은 빼고, (받는 사람, 블록, 보낸 사람)마다 1분에 한 번 알린다(되돌리기·다시 하기 폭주 방지).
그룹 멘션 ["g", 그룹 ID]은 그 권한 그룹(space.settings.groups)의 멤버에게 같은 규칙으로 간다.
사람을 직접 멘션해 알림이 간 경우 메일도 보낸다(mail_mentions). 그룹 멘션은 메일을 보내지 않는다(수백 명).
"""
import logging
from typing import Any

from sqlalchemy import BigInteger, cast, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import User
from app.auth.users import COMPANY_SOURCE
from app.automations.handlers import _mail_document, _page_html
from app.config import get_settings
from app.databases.templates import _time_zone_of
from app.mail import send_mail

from app.notifications.notify import mentioned_group_ids, mentioned_user_ids, push_notification, readable
from app.records.pages import page_id_of
from app.records.permissions import Lookup, effective_role, role_at_least
from app.records.serverwrite import ServerWrite
from app.records.store import now_ms, records
from app.rpc.errors import NotFoundError, PermissionDenied, UnauthorizedError
from app.rpc.registry import RpcContext, rpc

MENTION_DEDUPE_MS = 60_000
log = logging.getLogger(__name__)


async def recent_mention(db: AsyncSession, target: str, block_id: str, actor_id: str, since_ms: int) -> bool:
    """since_ms 뒤에 같은 (받는 사람, 블록, 보낸 사람)의 멘션 알림이 있나."""
    data = records.c.data
    q = select(records.c.id).where(
        records.c.tbl == "notification", data["user_id"].astext == target,
        data["navigable_block_id"].astext == block_id, data["actor_id"].astext == actor_id,
        data["type"].astext == "mention", cast(data["created_time"].astext, BigInteger) > since_ms,
    ).limit(1)
    return (await db.execute(q)).first() is not None


async def mail_mentions(db: AsyncSession, lookup: Lookup, uid: str, block: dict, page_id: str | None,
                        space_id: str | None, targets: list[str], open_toggles: frozenset[str] | None = None) -> int:
    """멘션 메일: 멘션한 사람(A)의 하이웍스 아이디로 멘션된 사람(B)에게 페이지 제목을 제목으로 하는 메일과
    B가 읽을 수 있는 페이지 내용을 보낸다. A가 사내 계정이 아니면 보내지 않는다.
    A 화면에서 접힌 토글(open_toggles에 없는 것)은 제목만 담는다.
    메일이 실패해도 알림과 저장은 그대로 둔다(로그만). 보낸 수를 돌려준다."""
    if not targets or not page_id:
        return 0
    users = {u.id: u for u in (await db.scalars(select(User).where(User.id.in_([uid, *targets])))).all()}
    me = users.get(uid)
    if not me or me.auth_source != COMPANY_SOURCE or not me.external_id:
        return 0
    page = await lookup.block(page_id) or {}
    title = (await readable(lookup, (page.get("properties") or {}).get("title"), 200, space_id=space_id)).strip() or "제목 없음"
    base = (get_settings().public_url or "").rstrip("/")
    # 화면 라우터는 /<32자리 페이지 ID>를 페이지로, #<블록 ID>를 그 블록으로 스크롤로 읽는다(lib/router.ts)
    anchor = f"#{block['id'].replace('-', '')}" if block.get("id") and block["id"] != page_id else ""
    link = f"{base}/{page_id.replace('-', '')}{anchor}" if base else ""
    sent = 0
    for t in targets:
        u = users.get(t)
        if not u or not u.email:
            continue
        try:
            doc = await _page_html(lookup, t, page_id, await _time_zone_of(lookup, t), open_toggles)
            await send_mail(sender_id=me.external_id, to=[u.email], subject=title[:200],
                            html=_mail_document(title, "", doc, link))  # 메일 제목·본문 머리 모두 페이지 제목만
            sent += 1
        except Exception:  # 메일 서버·페이지 크기 문제로 알림까지 실패하지 않게
            log.warning("mention mail failed: block=%s target=%s", block.get("id"), t, exc_info=True)
    return sent


def _ids(value: Any, limit: int) -> list[str]:
    return list(dict.fromkeys(str(v) for v in value))[:limit] if isinstance(value, list) else []


@rpc("notifyMentions")
async def notify_mentions(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = ctx.user_id
    if not uid:
        raise UnauthorizedError("로그인이 필요합니다.")
    lookup = Lookup(ctx.db)
    block = await lookup.block(str(body.get("blockId") or ""))
    if not block or block.get("alive") is False:
        raise NotFoundError("블록을 찾을 수 없습니다.")
    if not role_at_least(await effective_role(lookup, block["id"], uid), "read_and_write"):
        raise PermissionDenied("이 블록을 편집할 권한이 없습니다.")
    props = block.get("properties") if isinstance(block.get("properties"), dict) else {}
    present_users = {u for v in props.values() for u in mentioned_user_ids(v)}
    present_groups = {g for v in props.values() for g in mentioned_group_ids(v)}
    space_id = block.get("space_id")
    title = (props or {}).get("title")
    page_id = await page_id_of(lookup, block)
    text = await readable(lookup, title, 400, space_id=space_id)
    since = now_ms() - MENTION_DEDUPE_MS
    notified = 0
    mail_to: list[str] = []

    async def ok(target: str) -> bool:
        return (await effective_role(lookup, block["id"], target) != "none"
                and not await recent_mention(ctx.db, target, block["id"], uid, since))

    async with ServerWrite(ctx.db) as w:
        for target in _ids(body.get("userIds"), 20):
            if target == uid or target not in present_users or not await ok(target):
                continue
            await push_notification(w, user_id=target, space_id=space_id, type="mention", navigable_block_id=block["id"],
                                    actor_id=uid, activity={"page_id": page_id, "text": text, "kind": "mention"})
            notified += 1
            mail_to.append(target)
        # 그룹 멘션: 멘션된 그룹마다 멤버에게 한 번씩(직접 멘션도 된 사람은 1분 규칙이 거른다)
        groups = ((await lookup.space(space_id) or {}).get("settings") or {}).get("groups")
        groups = {g.get("id"): g for g in groups if isinstance(g, dict)} if isinstance(groups, list) else {}
        seen: set[str] = set()
        for gid in _ids(body.get("groupIds"), 5):
            g = groups.get(gid)
            if gid not in present_groups or not g:
                continue
            for target in _ids(g.get("member_ids"), 500):
                if target == uid or target in seen:
                    continue
                seen.add(target)
                if not await ok(target):
                    continue
                await push_notification(
                    w, user_id=target, space_id=space_id, type="mention", navigable_block_id=block["id"], actor_id=uid,
                    activity={"page_id": page_id, "text": text, "kind": "group_mention", "group_id": gid,
                              "group_name": g.get("name") or ""},
                )
                notified += 1
    # 펼침 상태는 브라우저에만 있어 화면이 보낸다. 안 보낸 예전 화면이면 None(모두 펼침)
    raw_open = body.get("openToggles")
    open_toggles = frozenset(_ids(raw_open, 5000)) if isinstance(raw_open, list) else None
    await mail_mentions(ctx.db, lookup, uid, block, page_id, space_id, mail_to, open_toggles)  # 알림을 저장한 뒤에
    return {"notified": notified}
