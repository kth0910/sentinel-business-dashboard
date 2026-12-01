"""알림 레코드 만들기·고치기·조회: 원본 apps/server/src/notify.ts(pushNotification·updateNotification, 메일 제외)와
api/modules/inbox.ts의 조회 부분을 옮긴 것.

알림은 `notification` 레코드이고 받는 사람(`user_id`)만 볼 수 있다. 저장은 `ServerWrite`로 하므로 커밋 뒤 방송이
받는 사람에게만 간다(허브의 "본인 소유 레코드" 규칙과 record_role).
"""
from typing import Any

from sqlalchemy import BigInteger, cast, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.records.permissions import Lookup
from app.records.recordmap import member_space_ids
from app.records.richtext import to_plain_text, to_readable_text
from app.records.serverwrite import ServerWrite
from app.records.store import new_id, now_ms, records


def make_notification(
    *,
    user_id: str,
    space_id: str,
    type: str,
    navigable_block_id: str | None = None,
    actor_id: str | None = None,
    discussion_id: str | None = None,
    comment_id: str | None = None,
    activity: dict | None = None,
    now: int | None = None,
) -> dict:
    """원본 pushNotification의 레코드 모양. 값이 None인 필드(원본 JSON의 undefined)는 넣지 않는다."""
    rec: dict[str, Any] = {
        "id": new_id(), "user_id": user_id, "space_id": space_id, "type": type,
        "read": False, "archived": False, "created_time": now or now_ms(),
        "navigable_block_id": navigable_block_id, "actor_id": actor_id,
        "discussion_id": discussion_id, "comment_id": comment_id,
        "activity": {k: v for k, v in activity.items() if v is not None} if activity is not None else None,
    }
    return {k: v for k, v in rec.items() if v is not None}


async def push_notification(w: ServerWrite, **fields) -> dict:
    """원본 pushNotification(메일 제외)."""
    return await w.save("notification", make_notification(**fields))


async def update_notification(w: ServerWrite, id: str, patch: dict) -> dict | None:
    """원본 updateNotification: 최신 값에 patch를 덮되 activity는 얕게 합친다. 없으면 None."""
    cur = await w.get("notification", id)
    if not cur:
        return None
    rec = {**cur, **patch}
    if isinstance(patch.get("activity"), dict):
        rec["activity"] = {**(cur.get("activity") or {}), **patch["activity"]}
    return await w.save("notification", rec)


def _query(*conds, limit: int):
    return (
        select(records.c.data)
        .where(records.c.tbl == "notification", *conds)
        .order_by(cast(records.c.data["created_time"].astext, BigInteger).desc())
        .limit(limit)
    )


async def notifications_of(db: AsyncSession, user_id: str, space_id: str, limit: int = 1000) -> list[dict]:
    """원본 inbox.ts notificationsOf: 그 공간의 본인 알림, 최신순."""
    q = _query(records.c.space_id == space_id, records.c.data["user_id"].astext == user_id, limit=limit)
    return list((await db.execute(q)).scalars())


async def guest_notifications(lookup: Lookup, user_id: str, limit: int = 300) -> list[dict]:
    """원본 inbox.ts guestNotifications: 멤버가 아닌 공간에서 받은 본인 알림(게스트로 받은 초대·승인)."""
    spaces = await member_space_ids(lookup, user_id)
    conds = [records.c.data["user_id"].astext == user_id]
    if spaces:
        conds.append(records.c.space_id.not_in(spaces))
    return list((await lookup.db.execute(_query(*conds, limit=limit))).scalars())


async def my_notifications(lookup: Lookup, user_id: str, space_id: str) -> list[dict]:
    """원본 inbox.ts myNotifications: 그 공간의 알림과 게스트 알림을 합쳐 최신순 1000개."""
    own = await notifications_of(lookup.db, user_id, space_id)
    seen = {n["id"] for n in own}
    merged = own + [n for n in await guest_notifications(lookup, user_id) if n["id"] not in seen]
    merged.sort(key=lambda n: n.get("created_time") or 0, reverse=True)
    return merged[:1000]


def is_unread(n: dict) -> bool:
    return not n.get("read") and not n.get("archived")


async def unread_count(lookup: Lookup, user_id: str, space_id: str) -> int:
    """원본 inbox.ts countUnread: 그 공간의 안 읽은 알림 + 게스트 알림 중 안 읽은 것."""
    return sum(1 for n in await my_notifications(lookup, user_id, space_id) if is_unread(n))


async def notifications_by_activity(db: AsyncSession, key: str, value: str) -> list[dict]:
    """원본 notificationsByActivity: activity[key] == value인 알림(요청 ID로 승인자들의 알림 찾기)."""
    q = select(records.c.data).where(
        records.c.tbl == "notification", records.c.data["activity"][key].astext == value
    )
    return list((await db.execute(q)).scalars())


def _annotations(rt):
    for d in rt if isinstance(rt, list) else []:
        if isinstance(d, list) and len(d) > 1 and isinstance(d[1], list):
            for a in d[1]:
                if isinstance(a, list) and len(a) > 1:
                    yield a


def _ids_of(rt, kind: str) -> list[str]:
    out: list[str] = []
    for a in _annotations(rt):
        if a[0] == kind and isinstance(a[1], str) and a[1] not in out:
            out.append(a[1])
    return out


def mentioned_user_ids(rt) -> list[str]:
    """원본 mentionedUserIds: ["u", id] 주석, 처음 나온 순서, 중복 없음."""
    return _ids_of(rt, "u")


def mentioned_group_ids(rt) -> list[str]:
    """원본 mentionedGroupIds: ["g", id, space] 주석."""
    return _ids_of(rt, "g")


def _group_name(space: dict | None, group_id: str) -> str | None:
    groups = ((space or {}).get("settings") or {}).get("groups")
    for g in groups if isinstance(groups, list) else []:
        if isinstance(g, dict) and g.get("id") == group_id:
            return g.get("name") or None
    return None


async def readable(lookup: Lookup, rt, max_len: int = 400, *, space_id: str | None = None) -> str:
    """원본 notify.ts readable: 멘션을 이름으로 바꾼 읽을 수 있는 본문을 max_len자로."""
    names: dict[str, str] = {}
    for a in _annotations(rt):
        kind, val = a[0], a[1]
        key = f"{kind}:{val}"
        if key in names or not isinstance(val, str):
            continue
        if kind == "u":
            u = await lookup.get("lit_user", val)
            name = (u or {}).get("name")
            names[key] = f"@{name}" if name else "@알 수 없는 사용자"
        elif kind == "g":
            sid = a[2] if len(a) > 2 and isinstance(a[2], str) else space_id
            name = _group_name(await lookup.space(sid), val)
            names[key] = f"@{name}" if name else "@삭제된 그룹"
        elif kind == "p":
            b = await lookup.block(val)
            title = to_plain_text(((b or {}).get("properties") or {}).get("title"))
            names[key] = title or "제목 없음"

    def resolve(a) -> str:
        kind = a[0]
        val = a[1] if len(a) > 1 else None
        if kind == "d":
            return str(val.get("start_date") or "") if isinstance(val, dict) else ""
        if kind == "e":
            return str(val) if val is not None else ""
        if kind == "lm":
            return str(val.get("title") or val.get("href") or "") if isinstance(val, dict) else ""
        return names.get(f"{kind}:{val}", "")

    return to_readable_text(rt, resolve)[:max_len]
