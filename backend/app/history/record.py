"""저장 경로에서 페이지 기록 쌓기: 원본 history.ts의 maybeSnapshot·recordActivity와 api/modules/pages.ts의 idle
snapshot·snapshotIfChanged를 옮긴 것.

`apply_transactions`가 레코드를 저장하기 직전(같은 DB 트랜잭션, 거절된 호출은 아무것도 남기지 않음)에 `note_history`를
부른다. 바뀐 레코드가 속한 페이지마다:

1. 버전: 그 페이지에 아직 버전으로 남지 않은 편집이 있고, 마지막 편집 뒤 IDLE_MS가 지났거나(앞 편집 묶음이 끝남)
   마지막 버전이 SNAPSHOT_INTERVAL_MS보다 오래됐으면 **이번 쓰기 전 상태**를 버전으로 남긴다(시각 = 그 상태를 만든
   마지막 편집). 버전이 하나도 없던 페이지는 편집 전 상태를 기준 버전으로 남긴다. 원본은 15초 타이머가 편집 1분 뒤 버전을
   남기지만 이 서버는 타이머 없이 다음 쓰기·버전 기록 열기(`snapshot_if_changed`) 때 남긴다(기록·휴지통 계획 결정).
2. 활동: 편집은 사람·페이지별로 5분 안이면 한 줄로 묶는다(원본과 같음). 권한 필드만 바뀐 블록은 "permissions" 활동으로
   바뀐 항목(사람·그룹·워크스페이스·팀의 이전/새 역할, 상속 끊기·되살리기)을 남긴다(원본은 감사 기록에만 남김).

한 호출이 많은 페이지를 건드려도 버전은 MAX_SNAPSHOT_PAGES, 활동은 MAX_ACTIVITY_PAGES 페이지까지만 쓴다.
기록이 실패해도 편집은 저장되도록 SAVEPOINT 안에서 쓰고, 실패는 로그로만 남긴다.
"""
import logging
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.history.serialize import content_key, history_page_of, serialize_page
from app.history.store import (
    EDIT_TYPES,
    authors_since,
    burst_start,
    last_edit_time,
    latest_snapshot,
    page_activity,
    page_snapshots,
)
from app.records.pages import PAGE_TYPES, page_id_of
from app.records.permissions import Lookup
from app.records.store import new_id, now_ms

logger = logging.getLogger(__name__)

IDLE_MS = 60_000  # 마지막 편집 뒤 이만큼 지나면 앞 편집 묶음을 버전으로 남긴다(원본 IDLE_SNAPSHOT_MS)
SNAPSHOT_INTERVAL_MS = 10 * 60_000  # 쉬지 않고 편집해도 이만큼마다 버전 하나(원본 SNAPSHOT_INTERVAL_MS)
GROUP_MS = 5 * 60_000  # 같은 사람·페이지의 활동을 한 줄로 묶는 시간(원본과 같음)
MAX_SNAPSHOT_PAGES = 20
MAX_ACTIVITY_PAGES = 200
MAX_ACTIVITY_BLOCKS = 200
MAX_PERMISSION_CHANGES = 100

# 편집으로 보지 않는 필드(편집 표시·서버 관리, 댓글 토론 목록 — 댓글은 업데이트에 따로 나온다)
_STAMP_KEYS = frozenset({
    "version", "applied_tx_ids", "last_edited_time", "last_edited_by_id", "last_edited_by_table", "discussions",
})
# 공유 필드: 이것만 바뀌면 "permissions" 활동이다(버전 내용과 상관없음 — 복원은 지금 공유를 지킨다)
_PERMISSION_KEYS = frozenset({"permissions", "permissions_unlinked", "permissions_pre_unlink"})
_HISTORY_TABLES = ("block", "collection", "collection_view")


@dataclass
class _PageNote:
    space_id: str | None = None
    blocks: list[str] = field(default_factory=list)
    created: bool = False
    edited: bool = False
    permission_changes: list[dict] = field(default_factory=list)
    unlinked: bool | None = None

    def add_block(self, block_id: str) -> None:
        self.edited = True
        if block_id not in self.blocks:
            self.blocks.append(block_id)


def _changed_keys(before: dict, after: dict) -> set[str]:
    keys = set(before) | set(after)
    return {k for k in keys if k not in _STAMP_KEYS and before.get(k) != after.get(k)}


def _perm_key(p: dict) -> tuple[str, str] | None:
    kind = p.get("type")
    if kind == "user_permission" and isinstance(p.get("user_id"), str):
        return kind, p["user_id"]
    if kind == "group_permission" and isinstance(p.get("group_id"), str):
        return kind, p["group_id"]
    if kind == "team_permission" and isinstance(p.get("team_id"), str):
        return kind, p["team_id"]
    if kind == "space_permission":
        return kind, ""
    return None  # public_permission 등은 쓰지 않는다(공유 계획 결정)


def _roles(perms: Any) -> dict[tuple[str, str], str]:
    out: dict[tuple[str, str], str] = {}
    for p in perms if isinstance(perms, list) else []:
        if not isinstance(p, dict):
            continue
        key = _perm_key(p)
        if key is None:
            continue
        role = p.get("role") if isinstance(p.get("role"), str) else "none"
        out[key] = role
    return out


_ID_FIELD = {"user_permission": "userId", "group_permission": "groupId", "team_permission": "teamId"}


def permission_changes(before: Any, after: Any) -> list[dict]:
    """두 권한 목록의 차이: [{"type", "userId"|"groupId"|"teamId", "before", "after"}] (역할 없음은 "none")."""
    b, a = _roles(before), _roles(after)
    out: list[dict] = []
    for key in sorted(set(b) | set(a)):
        r0, r1 = b.get(key, "none"), a.get(key, "none")
        if r0 == r1:
            continue
        item: dict[str, Any] = {"type": key[0], "before": r0, "after": r1}
        if key[0] in _ID_FIELD:
            item[_ID_FIELD[key[0]]] = key[1]
        out.append(item)
    return out


def _merge_permission_changes(old: list, new: list) -> list[dict]:
    """같은 대상은 처음 이전 역할과 마지막 새 역할로 합치고, 결국 같아진 것은 뺀다."""
    def key(c: dict) -> tuple:
        return c.get("type"), c.get("userId") or c.get("groupId") or c.get("teamId") or ""

    merged: dict[tuple, dict] = {}
    for c in [*(x for x in old if isinstance(x, dict)), *new]:
        k = key(c)
        merged[k] = {**c, "before": merged[k]["before"]} if k in merged else dict(c)
    return [c for c in merged.values() if c.get("before") != c.get("after")][:MAX_PERMISSION_CHANGES]


async def _collect(lookup: Lookup, stored: Lookup, changed: dict) -> dict[str, _PageNote]:
    pages: dict[str, _PageNote] = {}

    def note(page_id: str | None, space_id: str | None) -> _PageNote | None:
        if not page_id:
            return None
        if page_id not in pages:
            if len(pages) >= MAX_ACTIVITY_PAGES:
                return None
            pages[page_id] = _PageNote(space_id=space_id)
        return pages[page_id]

    # 저장 전 값을 표마다 한 번에 읽어 둔다(바뀐 레코드마다 질의하지 않게)
    for table in _HISTORY_TABLES:
        await stored.get_many(table, [ch.record.get("id") for ch in changed.values() if ch.table == table])
    for ch in changed.values():
        if ch.table not in _HISTORY_TABLES:
            continue
        rec = ch.record
        prev = await stored.get(ch.table, rec.get("id"))
        keys = _changed_keys(prev or {}, rec) if prev else None
        if keys is not None and not keys:
            continue
        host = await history_page_of(lookup, ch.table, rec)
        if ch.table != "block":
            n = note(host, ch.space_id)
            if n:
                n.edited = True
            continue
        if keys is not None and keys <= _PERMISSION_KEYS:
            # 공유만 바꿈: 그 블록이 속한 페이지의 공유 변경
            n = note(await page_id_of(lookup, rec), ch.space_id)
            if n:
                changes = permission_changes(prev.get("permissions"), rec.get("permissions"))
                n.permission_changes = _merge_permission_changes(n.permission_changes, changes)
                if bool(prev.get("permissions_unlinked")) != bool(rec.get("permissions_unlinked")):
                    n.unlinked = bool(rec.get("permissions_unlinked"))
            continue
        page_id = await page_id_of(lookup, rec)
        n = note(page_id, ch.space_id)
        if n:
            n.add_block(rec["id"])
            if prev is None and rec["id"] == page_id and rec.get("type") in PAGE_TYPES:
                n.created = True
        if host and host != page_id:
            n = note(host, ch.space_id)
            if n:
                n.add_block(rec["id"])
        if prev is not None and prev.get("parent_id") != rec.get("parent_id"):
            # 다른 페이지로 옮긴 블록은 떠난 페이지의 기록이기도 하다
            old_page = await page_id_of(stored, prev)
            if old_page != page_id:
                n = note(old_page, ch.space_id)
                if n:
                    n.add_block(rec["id"])
    return pages


async def take_snapshot(db: AsyncSession, lookup: Lookup, page_id: str, authors: list[str], at: int) -> bool:
    """`lookup`이 보는 상태로 버전 하나를 남긴다. 마지막 버전과 내용이 같거나 너무 크면 남기지 않는다."""
    page = await lookup.block(page_id)
    if not page:
        return False
    data = await serialize_page(lookup, page_id)
    if data is None:
        logger.info("블록이 너무 많아 버전을 남기지 않았습니다(page=%s)", page_id)
        return False
    last = await latest_snapshot(db, page_id, with_data=True)
    if last is not None and content_key(last.data) == content_key(data):
        return False
    authors = [a for a in dict.fromkeys(authors) if isinstance(a, str) and a]
    if not authors:
        fallback = page.get("last_edited_by_id") or page.get("created_by_id")
        authors = [fallback] if isinstance(fallback, str) and fallback else []
    if last is not None and at <= last.created_time:
        at = last.created_time + 1
    await db.execute(insert(page_snapshots).values(
        id=new_id(), page_id=page_id, space_id=page.get("space_id"), created_time=at, author_ids=authors, data=data,
    ))
    return True


async def snapshot_if_changed(db: AsyncSession, page_id: str, now: int, extra_authors: list[str] = ()) -> bool:
    """지금 상태가 마지막 버전과 다르면 버전 하나(작성자 = 마지막 버전 뒤 편집한 사람들). 원본 snapshotIfChanged."""
    last = await latest_snapshot(db, page_id)
    authors = await authors_since(db, page_id, last.created_time if last else 0)
    return await take_snapshot(db, Lookup(db), page_id, [*authors, *extra_authors], now)


async def _maybe_snapshot_before(db: AsyncSession, stored: Lookup, page_id: str, now: int) -> None:
    page = await stored.block(page_id)
    if not page or page.get("alive") is False:
        return  # 새로 만든 페이지(전 상태 없음)나 휴지통의 페이지
    tried = _skipped_at.get(page_id)
    if tried is not None and now - tried < SNAPSHOT_INTERVAL_MS:
        return  # 방금 버전을 남기지 못한 페이지(너무 큼·내용 같음)는 10분에 한 번만 다시 본다
    last = await latest_snapshot(db, page_id)
    edited = await last_edit_time(db, page_id)
    if last is None:
        at = min(edited or page.get("last_edited_time") or now - 1, now - 1)
        authors = await authors_since(db, page_id, 0)
        _note_attempt(page_id, now, await take_snapshot(db, stored, page_id, authors, int(at)))
        return
    if edited is None or edited <= last.created_time:
        return  # 마지막 버전 뒤 편집 없음
    if now - edited < IDLE_MS and now - await burst_start(db, page_id, last.created_time) < SNAPSHOT_INTERVAL_MS:
        return  # 아직 같은 편집 묶음(묶음이 시작된 지 10분이 안 됨)
    authors = await authors_since(db, page_id, last.created_time)
    _note_attempt(page_id, now, await take_snapshot(db, stored, page_id, authors, min(edited, now - 1)))


# 버전을 남기지 못한 페이지와 그 시각(프로세스 안). 못 남긴 이유(블록 상한, 비교에 안 드는 변경)가 그대로면 쓰기마다
# 페이지 전체를 다시 읽게 되므로 10분에 한 번으로 줄인다. 서버는 프로세스 하나다.
_skipped_at: dict[str, int] = {}
MAX_SKIPPED = 10_000


def _note_attempt(page_id: str, now: int, taken: bool) -> None:
    if taken:
        _skipped_at.pop(page_id, None)
        return
    if len(_skipped_at) >= MAX_SKIPPED:
        _skipped_at.clear()
    _skipped_at[page_id] = now


async def _note_activity(db: AsyncSession, user_id: str, page_id: str, n: _PageNote, now: int) -> None:
    if n.edited:
        row = (await db.execute(
            select(page_activity.c.id, page_activity.c.data).where(
                page_activity.c.page_id == page_id, page_activity.c.user_id == user_id,
                page_activity.c.type.in_(EDIT_TYPES), page_activity.c.created_time > now - GROUP_MS,
            ).order_by(page_activity.c.created_time.desc()).limit(1)
        )).first()
        if row is not None:
            old = row.data.get("blocks") if isinstance(row.data, dict) else []
            blocks = list(dict.fromkeys([*(old if isinstance(old, list) else []), *n.blocks]))[:MAX_ACTIVITY_BLOCKS]
            await db.execute(update(page_activity).where(page_activity.c.id == row.id).values(
                last_time=now, data={**(row.data or {}), "blocks": blocks}))
        else:
            await db.execute(insert(page_activity).values(
                id=new_id(), space_id=n.space_id, page_id=page_id, block_id=n.blocks[0] if n.blocks else None,
                user_id=user_id, type="created" if n.created else "edited", created_time=now, last_time=now,
                data={"blocks": n.blocks[:MAX_ACTIVITY_BLOCKS]},
            ))
    if n.permission_changes or n.unlinked is not None:
        row = (await db.execute(
            select(page_activity.c.id, page_activity.c.data).where(
                page_activity.c.page_id == page_id, page_activity.c.user_id == user_id,
                page_activity.c.type == "permissions", page_activity.c.created_time > now - GROUP_MS,
            ).order_by(page_activity.c.created_time.desc()).limit(1)
        )).first()
        if row is not None:
            data = row.data if isinstance(row.data, dict) else {}
            changes = _merge_permission_changes(data.get("changes") or [], n.permission_changes)
            new = {**data, "changes": changes}
            if n.unlinked is not None:
                new["unlinked"] = n.unlinked
            await db.execute(update(page_activity).where(page_activity.c.id == row.id).values(last_time=now, data=new))
        else:
            data: dict[str, Any] = {"changes": n.permission_changes}
            if n.unlinked is not None:
                data["unlinked"] = n.unlinked
            await db.execute(insert(page_activity).values(
                id=new_id(), space_id=n.space_id, page_id=page_id, block_id=page_id, user_id=user_id,
                type="permissions", created_time=now, last_time=now, data=data,
            ))


async def note_history(db: AsyncSession, lookup: Lookup, user_id: str, changed: dict) -> None:
    """`apply_transactions`가 저장 직전에 부른다(`lookup` = 이번 호출의 바뀐 값을 덮어쓴 것). 커밋하지 않는다."""
    now = now_ms()
    try:
        async with db.begin_nested():
            stored = Lookup(db)  # 아직 저장 전이라 DB는 이번 쓰기 전 상태다
            pages = await _collect(lookup, stored, changed)
            if not pages:
                return
            snapshotted = 0
            for page_id, n in pages.items():
                if (n.edited or n.created) and snapshotted < MAX_SNAPSHOT_PAGES:
                    snapshotted += 1
                    await _maybe_snapshot_before(db, stored, page_id, now)
                await _note_activity(db, user_id, page_id, n, now)
            from app.history import trash_retention  # 순환 import 방지
            from app.history.retention import ensure_scheduled

            await ensure_scheduled(db, now)
            await trash_retention.ensure_scheduled(db, now)
    except Exception:
        logger.exception("페이지 기록을 남기지 못했습니다(user=%s)", user_id)
