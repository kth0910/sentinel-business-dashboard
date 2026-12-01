"""리마인더(본문 @리마인더·데이터베이스 날짜 알림): 원본 apps/server/src/reminders.ts를 옮긴 것.

날짜 멘션 주석 ["d", {start_date, start_time?, time_zone?, reminder: {unit, value, time?}}]과 데이터베이스 날짜 속성의
기본 리마인더(schema[prop].default_reminder)를 예약 작업으로 맞춘다. 원본은 커밋 뒤(onCommit)에 맞추지만 여기서는
applyChanges의 저장 직전 단계에서 같은 트랜잭션으로 맞춘다(거절된 호출은 아무것도 예약하지 않는다).
시간대 기본값은 Asia/Seoul이다(원본은 UTC): 날짜 값의 time_zone → 리마인더의 defaultTimeZone → 건 사람의 시간대.
"""
import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import BigInteger, Column, String, Table, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Base
from app.members.people import effective_time_zone
from app.notifications.notify import mentioned_user_ids, push_notification, readable
from app.notifications.scheduler import Job, cancel_job, get_job, list_jobs, register_job_handler, schedule_job
from app.records.pages import page_id_of
from app.records.permissions import Lookup, effective_role
from app.records.serverwrite import ServerWrite
from app.records.store import now_ms, records

reminder_log = Table(
    "reminder_log",
    Base.metadata,
    Column("key", String, primary_key=True),
    Column("fire_at", BigInteger, primary_key=True),
    Column("fired_time", BigInteger, nullable=False),
)

DEFAULT_TIME_ZONE = "Asia/Seoul"
UNITS = frozenset({"minute", "hour", "day", "week"})
PAST_GRACE_MS = 60_000


@dataclass(frozen=True)
class FoundReminder:
    key: str
    prop: str
    date: dict


def _valid(r: Any) -> bool:
    return isinstance(r, dict) and r.get("unit") in UNITS


def _date_values(rt: Any, fallback: dict | None) -> list[dict]:
    out: list[dict] = []
    for d in rt if isinstance(rt, list) else []:
        for a in d[1] if isinstance(d, list) and len(d) > 1 and isinstance(d[1], list) else []:
            if not isinstance(a, list) or len(a) < 2 or a[0] != "d" or not isinstance(a[1], dict):
                continue
            v = a[1]
            if not isinstance(v.get("start_date"), str):
                continue
            if _valid(v.get("reminder")):
                out.append(v)
            elif fallback and v.get("reminder") is None:
                out.append({**v, "reminder": fallback})
    return out


def reminders_in(block: dict | None, defaults: dict[str, dict] | None = None) -> list[FoundReminder]:
    """원본 remindersIn: 블록의 모든 속성에 걸린 리마인더(키는 날짜·리마인더 값의 해시)."""
    props = (block or {}).get("properties")
    if not isinstance(props, dict):
        return []
    out: dict[str, FoundReminder] = {}
    for prop, value in props.items():
        for v in _date_values(value, (defaults or {}).get(prop)):
            r = v["reminder"]
            sig = json.dumps([prop, v["start_date"], v.get("start_time"), v.get("time_zone"), r["unit"],
                              r.get("value") or 0, r.get("time")], separators=(",", ":"), ensure_ascii=False)
            key = f"reminder:{block['id']}:{hashlib.sha1(sig.encode()).hexdigest()[:16]}"
            out[key] = FoundReminder(key, prop, v)
    return list(out.values())


async def default_reminders(lookup: Lookup, block: dict | None) -> dict[str, dict]:
    """데이터베이스 행이면 그 collection의 날짜 속성 기본 리마인더."""
    if not block or block.get("parent_table") != "collection":
        return {}
    return _defaults_of(await lookup.collection(block.get("parent_id")))


def _defaults_of(col: dict | None) -> dict[str, dict]:
    schema = (col or {}).get("schema")
    return {k: p["default_reminder"] for k, p in (schema.items() if isinstance(schema, dict) else [])
            if isinstance(p, dict) and p.get("type") == "date" and _valid(p.get("default_reminder"))}


def zoned_time_to_utc(y: int, mo: int, d: int, h: int, mi: int, tz: str) -> int:
    """그 시간대 벽시계 시각의 UTC 밀리초. 시간대가 잘못되면 UTC."""
    try:
        zone = ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        zone = timezone.utc
    return int(datetime(y, mo, d, h, mi, tzinfo=zone).timestamp() * 1000)


def _parse_date(s: Any) -> tuple[int, int, int] | None:
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", s) if isinstance(s, str) else None
    if not m:
        return None
    try:
        date(int(m[1]), int(m[2]), int(m[3]))
    except ValueError:
        return None
    return int(m[1]), int(m[2]), int(m[3])


def _parse_time(s: Any) -> tuple[int, int] | None:
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", s) if isinstance(s, str) else None
    if not m:
        return None
    h, mi = int(m[1]), int(m[2])
    return (h, mi) if h < 24 and mi < 60 else None


def reminder_fire_time(v: dict, owner_tz: str) -> int | None:
    """원본 reminderFireTime: 리마인더가 울릴 시각(ms), 날짜 모양이 틀리면 None."""
    r = v.get("reminder") if isinstance(v, dict) else None
    ymd = _parse_date((v or {}).get("start_date"))
    if not _valid(r) or not ymd:
        return None
    tz = v.get("time_zone") or r.get("defaultTimeZone") or owner_tz
    try:
        value = max(0, min(int(float(r.get("value") or 0)), 10_000))
    except (TypeError, ValueError):
        value = 0
    if r["unit"] in ("minute", "hour"):
        h, mi = _parse_time(v.get("start_time")) or (0, 0)
        event = zoned_time_to_utc(*ymd, h, mi, tz)
        return event - value * (60_000 if r["unit"] == "minute" else 3_600_000)
    day = date(*ymd) - timedelta(days=value * 7 if r["unit"] == "week" else value)
    h, mi = _parse_time(r.get("time")) or _parse_time(v.get("start_time")) or (9, 0)
    return zoned_time_to_utc(day.year, day.month, day.day, h, mi, tz)


def date_text(v: dict | None) -> str:
    """알림에 보일 날짜: 2026년 12월 10일 오후 2:30."""
    ymd = _parse_date((v or {}).get("start_date"))
    if not ymd:
        return ""
    s = f"{ymd[0]}년 {ymd[1]}월 {ymd[2]}일"
    hm = _parse_time(v.get("start_time"))
    if hm:
        s += f" {'오후' if hm[0] >= 12 else '오전'} {hm[0] % 12 or 12}:{hm[1]:02d}"
    return s


async def _owner_tz(lookup: Lookup, user_id: str) -> str:
    rec = await lookup.get("user_settings", user_id) or {}
    return effective_time_zone(rec.get("settings") if isinstance(rec.get("settings"), dict) else {}, DEFAULT_TIME_ZONE)


async def _sync_block(lookup: Lookup, db: AsyncSession, block: dict | None, prev: dict | None, user_id: str, now: int,
                      defaults: dict[str, dict]) -> None:
    """원본 syncBlockReminders: 한 블록의 예약을 지금 값에 맞춘다."""
    bid = (block or prev or {}).get("id")
    if not bid:
        return
    current = reminders_in(block, defaults) if block and block.get("alive") is not False else []
    keys = {r.key for r in current}
    for r in reminders_in(prev, defaults):
        if r.key not in keys:
            await cancel_job(db, r.key)
    if block and block.get("alive") is False:
        for j in await list_jobs(db, f"reminder:{bid}:"):
            await cancel_job(db, j.key)
    for r in current:
        existing = await get_job(db, r.key)
        owner = ((existing.payload if existing else None) or {}).get("ownerId") or user_id
        fire_at = reminder_fire_time(r.date, await _owner_tz(lookup, owner))
        if fire_at is None or (existing and existing.run_at == fire_at):
            continue
        fired = await db.execute(select(reminder_log.c.key).where(reminder_log.c.key == r.key, reminder_log.c.fire_at == fire_at))
        if fired.first():
            continue  # 이미 보냈다
        if fire_at < now - PAST_GRACE_MS:
            if existing:
                await cancel_job(db, r.key)
            continue  # 지난 시각의 리마인더는 울리지 않는다
        await schedule_job(db, "reminder", r.key, fire_at, {"blockId": bid, "key": r.key, "ownerId": owner, "fireAt": fire_at})


def _has_reminder(b: dict | None) -> bool:
    return bool(b) and isinstance(b.get("properties"), dict) and '"reminder"' in json.dumps(b["properties"])


async def sync_reminders(lookup: Lookup, db: AsyncSession, user_id: str, changed: dict, stored: dict,
                         now: int | None = None) -> None:
    """applyChanges 저장 직전 단계: 바뀐 블록과 날짜 기본 리마인더가 바뀐 데이터베이스의 행들의 예약을 맞춘다."""
    now = now or now_ms()
    for key, ch in list(changed.items()):
        if ch.table == "collection":
            col, prev = ch.record, stored.get(key)
            if _defaults_of(col) == _defaults_of(prev):
                continue
            q = select(records.c.data).where(records.c.tbl == "block", records.c.parent_id == col["id"],
                                             records.c.alive.is_not(False)).limit(5000)
            defaults = _defaults_of(col)
            for row in (await db.execute(q)).scalars():
                row = changed[f"block:{row['id']}"].record if f"block:{row['id']}" in changed else row
                if row.get("parent_table") != "collection":
                    continue
                keep = {r.key for r in reminders_in(row, defaults)}
                for j in await list_jobs(db, f"reminder:{row['id']}:"):
                    if j.key not in keep:
                        await cancel_job(db, j.key)
                await _sync_block(lookup, db, row, None, user_id, now, defaults)
            continue
        if ch.table != "block":
            continue
        b, prev = ch.record, stored.get(key)
        defaults = await default_reminders(lookup, b)
        if not _has_reminder(b) and not _has_reminder(prev) and not defaults:
            continue
        await _sync_block(lookup, db, b, prev, user_id, now, defaults)


async def _live_page(lookup: Lookup, block: dict) -> dict | None:
    """블록이 들어 있는 페이지(행). 블록이나 조상 페이지가 휴지통에 있으면 None."""
    cur: dict | None = block
    for _ in range(60):
        if not cur:
            break
        if cur.get("alive") is False:
            return None
        if cur.get("parent_table") != "block":
            break
        cur = await lookup.block(cur.get("parent_id"))
    return await lookup.block(await page_id_of(lookup, block))


async def fire_reminder(db: AsyncSession, payload: Any, job: Job | None = None) -> int:
    """예약 시각이 된 리마인더를 받은 편지함으로 보낸다(원본 fireReminder)."""
    if not isinstance(payload, dict) or not payload.get("blockId") or not payload.get("key"):
        return 0
    lookup = Lookup(db)
    block = await lookup.block(payload["blockId"])
    if not block or block.get("alive") is False:
        return 0
    r = next((x for x in reminders_in(block, await default_reminders(lookup, block)) if x.key == payload["key"]), None)
    if not r:
        return 0
    page = await _live_page(lookup, block)
    if not page:
        return 0
    is_row = block.get("parent_table") == "collection"
    owner = payload.get("ownerId") if await lookup.get("lit_user", payload.get("ownerId")) else block.get("last_edited_by_id")
    props = block.get("properties") or {}
    # 같은 블록에 @멘션과 @리마인더가 함께 있으면 멘션된 사람에게(페이지 본문만)
    recipients = [] if is_row else [u for u in mentioned_user_ids(props.get(r.prop)) if await lookup.get("lit_user", u)]
    if not recipients:
        recipients = [owner]
    prop_name = None
    if is_row:
        col = await lookup.collection(block.get("parent_id"))
        prop_name = (((col or {}).get("schema") or {}).get(r.prop) or {}).get("name")
    n = 0
    async with ServerWrite(db) as w:
        await db.execute(insert(reminder_log).values(
            key=payload["key"], fire_at=payload.get("fireAt") or 0, fired_time=now_ms()).on_conflict_do_nothing())
        for uid in dict.fromkeys(recipients):
            if not uid or await effective_role(lookup, block["id"], uid) == "none":
                continue
            await push_notification(
                w, user_id=uid, space_id=block.get("space_id"), type="reminder", navigable_block_id=block["id"],
                actor_id=owner, activity={
                    "page_id": page["id"], "kind": "reminder", "reminder_key": payload["key"], "property": r.prop,
                    "property_name": prop_name,
                    "text": None if is_row else await readable(lookup, props.get(r.prop), 300, space_id=block.get("space_id")),
                    "date": r.date, "date_text": date_text(r.date),
                },
            )
            n += 1
    return n


register_job_handler("reminder", fire_reminder)
