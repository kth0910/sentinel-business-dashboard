"""데이터베이스 활동 알림: 원본 apps/server/src/activityNotify.ts를 옮긴 것.

  - 사람 속성에 누군가를 넣으면 그 사람에게 알린다(속성의 notification_mode가 none이면 안 함).
  - 행을 "모든 업데이트"로 구독한 사람은 남이 바꾼 모든 속성, "중요 업데이트"는 상태·사람·날짜 변경만 받는다.
원본은 커밋 뒤(onCommit)에 돌지만 여기서는 applyChanges의 저장 직전 단계에서 같은 트랜잭션으로 만든다
(거절된 호출은 알림을 남기지 않는다). 알림 간격 기억은 원본처럼 프로세스 메모리다.
"""
from typing import TYPE_CHECKING

from app.notifications.follows import followers_of
from app.notifications.notify import make_notification
from app.records.guard import same
from app.records.permissions import Lookup, effective_role, is_space_member

if TYPE_CHECKING:
    from app.records.apply import Change

IMPORTANT_TYPES = frozenset({"status", "person", "date"})
ASSIGN_THROTTLE_MS = 60_000
UPDATE_THROTTLE_MS = 300_000

_recent: dict[str, int] = {}


def throttled(key: str, ms: int, now: int) -> bool:
    if _recent.get(key, 0) > now - ms:
        return True
    _recent[key] = now
    if len(_recent) > 10_000:
        _recent.clear()
    return False


def reset_throttle() -> None:
    _recent.clear()


def _ann_ids(v, kind: str) -> list[str]:
    out: list[str] = []
    for d in v if isinstance(v, list) else []:
        for a in d[1] if isinstance(d, list) and len(d) > 1 and isinstance(d[1], list) else []:
            if isinstance(a, list) and len(a) > 1 and a[0] == kind and isinstance(a[1], str) and a[1] not in out:
                out.append(a[1])
    return out


def person_ids(v) -> list[str]:
    """사람 속성 값의 사용자 ID(["u", id])."""
    return _ann_ids(v, "u")


def person_group_ids(v) -> list[str]:
    """사람 속성 값의 권한 그룹 ID(["g", id, space])."""
    return _ann_ids(v, "g")


def _group_members(space: dict | None, group_ids: list[str]) -> list[str]:
    groups = ((space or {}).get("settings") or {}).get("groups")
    out: list[str] = []
    for g in groups if isinstance(groups, list) else []:
        if isinstance(g, dict) and g.get("id") in group_ids:
            for m in g.get("member_ids") or []:
                if is_space_member(space, m) and m not in out:
                    out.append(m)
    return out


async def activity_notifications(
    lookup: Lookup, user_id: str, changed: "dict[str, Change]", stored: dict[str, dict | None], now: int | None = None,
) -> "list[Change]":
    """바뀐 데이터베이스 행에서 생기는 알림(property_mention·page_edit)을 Change 목록으로."""
    from app.records.apply import Change
    from app.records.store import now_ms

    now = now or now_ms()
    out: list[Change] = []

    def add(rec: dict) -> None:
        out.append(Change("notification", rec, rec["space_id"]))

    for key, ch in list(changed.items()):
        row = ch.record
        if ch.table != "block" or row.get("parent_table") != "collection" or row.get("alive") is False:
            continue
        col = await lookup.collection(row.get("parent_id"))
        if not col:
            continue
        schema = col.get("schema") if isinstance(col.get("schema"), dict) else {}
        prev = stored.get(key)
        props = row.get("properties") if isinstance(row.get("properties"), dict) else {}
        prev_props = (prev or {}).get("properties") if isinstance((prev or {}).get("properties"), dict) else {}
        space_id = row.get("space_id")

        async def can_see(uid: str) -> bool:
            return await effective_role(lookup, row["id"], uid) != "none"

        # ---- 사람 속성 지정
        for pid, p in schema.items():
            if not isinstance(p, dict) or p.get("type") != "person":
                continue
            mode = p.get("notification_mode") or "users"
            if mode == "none":
                continue
            before = set(person_ids(prev_props.get(pid)))
            added = [u for u in person_ids(props.get(pid)) if u not in before]
            # "사용자와 그룹": 새로 들어간 그룹의 멤버도 받는다
            if mode == "users_and_groups":
                had = set(person_group_ids(prev_props.get(pid)))
                new_groups = [g for g in person_group_ids(props.get(pid)) if g not in had]
                if new_groups:
                    for u in _group_members(await lookup.space(space_id), new_groups):
                        if u not in before and u not in added:
                            added.append(u)
            for uid in added:
                if uid == user_id or not await lookup.get("lit_user", uid) or not await can_see(uid):
                    continue
                if throttled(f"assign:{uid}:{row['id']}:{pid}", ASSIGN_THROTTLE_MS, now):
                    continue
                add(make_notification(
                    user_id=uid, space_id=space_id, type="property_mention", navigable_block_id=row["id"],
                    actor_id=user_id, now=now,
                    activity={"page_id": row["id"], "kind": "property_mention", "property": pid,
                              "property_name": p.get("name"), "collection_id": col["id"]},
                ))

        # ---- 행 구독: 모든 업데이트 / 중요 업데이트
        if prev is None:
            continue
        changes: list[dict] = []
        for k in dict.fromkeys([*prev_props, *props]):
            if same(prev_props.get(k), props.get(k)):
                continue
            if k == "title":
                p = {"name": (schema.get("title") or {}).get("name") or "이름", "type": "title"}
            else:
                p = schema.get(k)
            if isinstance(p, dict):
                changes.append({"id": k, "name": p.get("name") or k, "type": str(p.get("type"))})
        if not changes:
            continue
        important = any(c["type"] in IMPORTANT_TYPES for c in changes)
        for f in await followers_of(lookup.db, row["id"]):
            level = (f.get("follow_settings") or {}).get("level")
            fuid = f.get("user_id")
            if not fuid or fuid == user_id or (level != "all_updates" and not (level == "important_updates" and important)):
                continue
            if not await can_see(fuid):
                continue
            if throttled(f"update:{fuid}:{row['id']}:{user_id}", UPDATE_THROTTLE_MS, now):
                continue
            shown = [c for c in changes if c["type"] in IMPORTANT_TYPES] if level == "important_updates" else changes
            add(make_notification(
                user_id=fuid, space_id=space_id, type="page_edit", navigable_block_id=row["id"], actor_id=user_id,
                now=now, activity={"page_id": row["id"], "kind": "property_edit",
                                   "properties": [{"id": c["id"], "name": c["name"]} for c in shown[:10]]},
            ))
    return out
