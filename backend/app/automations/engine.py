"""데이터베이스 자동화 실행: 원본 server automations/engine.ts.

- 감지: applyChanges가 저장하기 직전(같은 트랜잭션) 활성 이벤트 자동화가 있는 데이터베이스의 행마다 감지 창 작업
  `automation-window:<페이지 ID>`를 예약한다(약 3초, 계속 바뀌면 미루되 첫 변경부터 4창을 넘기지 않는다). 창이 끝나면
  창 전의 값과 지금 값을 비교해 순변경만 본다. 예약 작업 실행기가 15초마다 돌므로 실제 지연은 최대 십수 초다.
- 실행: 자동화를 만든 사람 권한으로 계획한 연산을 한 번에 `apply_transactions`로 적용한다. 그동안 `WRITE_SOURCE`를
  켜서 자동화가 쓴 변경은 다시 자동화를 부르지 않는다(무한 반복 방지). 만든 사람이 데이터베이스 전체 권한이나
  워크스페이스 멤버 자격을 잃었으면 실행하지 않고 멈춘 뒤 만든 사람에게 알린다.
- 반복("매 …마다")·반복 템플릿: 예약 작업 `automation:<자동화 ID>`(종류 automation.recurrence).
- 복제한 데이터베이스: 같은 자리에서 작업 `automation-copy:<블록 ID>`를 예약해 커밋 뒤 원본 자동화를 복사한다.
"""
import json
import logging
import time
from contextvars import ContextVar
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.automations.model import (
    FILTER_MESSAGE, AutomationError, Look, automation_name, automations_of, edit_problem, record_run, validate_automation,
)
from app.automations.planner import Planner, plan_data_steps
from app.automations.recurrence import next_occurrence
from app.automations.values import UnsupportedFilter, matches_filter, trigger_matches, view_filter
from app.databases.rules import DATABASE_BLOCK_TYPES
from app.databases.templates import TemplateTooLarge, _time_zone_of, template_of_row, template_ops
from app.notifications.notify import push_notification
from app.notifications.scheduler import cancel_job, get_job, register_job_handler, schedule_job
from app.records.apply import Change, TransactionError, apply_transactions
from app.records.archive import is_archived_record
from app.records.permissions import Lookup, effective_role, is_space_member, role_at_least
from app.records.serverwrite import ServerWrite
from app.records.store import get_record, new_id, now_ms
from app.rpc.errors import PayloadTooLargeError, RpcError

logger = logging.getLogger(__name__)

# 자동화·반복 템플릿이 쓰는 중이면 그 출처("automation"·"recurring_template"). 켜져 있으면 감지하지 않는다
WRITE_SOURCE: ContextVar[str | None] = ContextVar("automation_write_source", default=None)

WINDOW_MS = 3000
WINDOW_KIND = "automation.window"
COPY_KIND = "automation.copy"
RECURRENCE_KIND = "automation.recurrence"
PERMISSION_LOST = "이 자동화는 대상에 접근할 권한을 잃어 멈췄습니다. 대상을 고친 뒤 다시 켜세요."


def window_key(page_id: str) -> str:
    return f"automation-window:{page_id}"


def job_key(automation_id: str) -> str:
    return f"automation:{automation_id}"


# ---------- 감지(applyChanges 저장 직전) ----------

async def note_automation_events(lookup: Lookup, db: AsyncSession, user_id: str, changed: dict[str, Change],
                                 stored: dict[str, dict | None], now: int | None = None) -> None:
    if WRITE_SOURCE.get():
        return  # 자동화는 자동화를 부르지 않는다
    now = now or now_ms()
    # 복제한 데이터베이스는 원본의 자동화를 가져온다(커밋 뒤 작업으로)
    for key, ch in changed.items():
        b = ch.record
        if ch.table == "block" and stored.get(key) is None and b.get("copied_from") and b.get("collection_id") \
                and b.get("type") in DATABASE_BLOCK_TYPES and b.get("alive") is not False:
            await schedule_job(db, COPY_KIND, f"automation-copy:{b['id']}", now, {"blockId": b["id"], "userId": user_id})
    # 이번 호출이 만든 데이터베이스의 행(복제한 페이지, 템플릿 안 데이터베이스)은 누가 추가한 페이지가 아니다
    new_collections = {ch.record["id"] for key, ch in changed.items() if ch.table == "collection" and stored.get(key) is None}
    has_events: dict[str, bool] = {}
    for key, ch in changed.items():
        if ch.table != "block":
            continue
        after, before = ch.record, stored.get(key)
        if after.get("parent_table") == "collection":
            col_id = after.get("parent_id")
        elif before and before.get("parent_table") == "collection":
            col_id = before.get("parent_id")
        else:
            continue
        if not isinstance(col_id, str) or after.get("is_template") or col_id in new_collections:
            continue
        # 활성 이벤트 자동화가 없는 데이터베이스는 작업을 찾지도 않는다(행을 많이 가져올 때 쿼리가 늘지 않게)
        if col_id not in has_events:
            has_events[col_id] = any(
                a.get("status") == "active" and (a.get("trigger") or {}).get("type") == "event"
                and (a.get("trigger") or {}).get("events")
                for a in await automations_of(db, col_id))
        if not has_events[col_id]:
            continue
        if key not in stored:
            # 서버 단계(행 기본값 정리 등)가 바꾼 기존 행: 저장 전 값은 DB에 있다(없으면 이번에 생긴 행)
            before = await get_record(db, "block", after["id"])
        k = window_key(after["id"])
        job = await get_job(db, k)
        if job is None:
            payload = {"pageId": after["id"], "collectionId": col_id, "baseline": before, "actorId": user_id, "firstAt": now}
        else:
            payload = {**(job.payload or {}), "actorId": user_id}
        first = payload.get("firstAt") or now
        await schedule_job(db, WINDOW_KIND, k, max(now, min(now + WINDOW_MS, first + 4 * WINDOW_MS)), payload)


async def fire_window(db: AsyncSession, payload: Any, job: Any = None) -> None:
    """감지 창이 끝났다: 창 전 값과 비교해 맞는 자동화를 실행한다."""
    if not isinstance(payload, dict):
        return
    after = await get_record(db, "block", str(payload.get("pageId") or ""))
    col = await get_record(db, "collection", str(payload.get("collectionId") or ""))
    if not after or not col:
        return
    host = await get_record(db, "block", col.get("parent_id"))
    if not host or host.get("alive") is False:
        return
    # 잠긴 데이터베이스는 자동화를 부르지 않는다
    if ((host.get("format") or {}) if isinstance(host.get("format"), dict) else {}).get("block_locked"):
        return
    if is_archived_record(after):
        return
    baseline = payload.get("baseline") if isinstance(payload.get("baseline"), dict) else None
    actor = payload.get("actorId") if isinstance(payload.get("actorId"), str) else None
    for a in await automations_of(db, col["id"]):
        trig = a.get("trigger") or {}
        if a.get("status") != "active" or trig.get("type") != "event":
            continue
        try:
            if not trigger_matches(trig, baseline, after, col):
                continue
            scope = a.get("scope") or {}
            if scope.get("type") == "view":
                view = await get_record(db, "collection_view", scope.get("view_id"))
                if not view or view.get("alive") is False:
                    continue
                f = view_filter(view)
                if f:
                    try:
                        if not matches_filter(after, f, col.get("schema") or {}):
                            continue
                    except UnsupportedFilter:
                        await record_run(db, a["id"], "skipped", page_id=after["id"], message=FILTER_MESSAGE)
                        continue
            await run_automation(db, a, page=after, actor_id=actor or a.get("created_by_id"))
        except Exception:
            await db.rollback()
            logger.exception("자동화 트리거 확인 실패 (automation=%s)", a.get("id"))


# ---------- 실행 ----------

async def _save_automation(db: AsyncSession, automation_id: str, patch: dict) -> dict | None:
    async with ServerWrite(db) as w:
        cur = await w.get("automation", automation_id)
        if not cur:
            return None
        return await w.save("automation", {**cur, **patch})


async def pause_for(db: AsyncSession, a: dict, reason: str, message: str, step_id: str | None = None) -> None:
    """자동화를 멈추고 오류를 남긴 뒤 만든 사람에게 알린다(원본 pauseFor)."""
    lookup = Lookup(db)
    col = await lookup.collection(a.get("parent_id"))
    host = await lookup.block(col.get("parent_id")) if col else None
    creator = a.get("created_by_id")
    notify = bool(host and isinstance(creator, str) and await effective_role(lookup, host["id"], creator) != "none")
    name = await automation_name(lookup, a)
    error = {"message": message, "time": now_ms(), **({"step_id": step_id} if step_id else {})}
    async with ServerWrite(db) as w:
        cur = await w.get("automation", a["id"]) or a
        await w.save("automation", {**cur, "status": "paused", "paused_reason": reason, "last_error": error})
        await cancel_job(db, job_key(a["id"]))
        if notify and host and col:
            await push_notification(
                w, user_id=creator, space_id=host.get("space_id"), type="automation", navigable_block_id=host["id"],
                activity={"kind": "paused", "automation_id": a["id"], "automation_name": name, "message": message,
                          "page_id": host["id"], "collection_id": col["id"]},
            )


async def _apply(db: AsyncSession, user_id: str, space_id: str, ops: list[dict], source: str) -> list[Change]:
    token = WRITE_SOURCE.set(source)
    try:
        return await apply_transactions(db, user_id, [{"id": new_id(), "spaceId": space_id, "operations": ops}], None)
    finally:
        WRITE_SOURCE.reset(token)


async def _send_notifications(db: AsyncSession, a: dict, step: dict, planner: Planner, host: dict, name: str) -> None:
    targets = (await planner.notify_targets(step))[:20]
    rich = await planner.message(step["message"])
    text = await planner.plain_of(planner.from_value({"kind": "text", "text": "", "rich": rich}))
    page_id = planner.page["id"] if planner.page else host["id"]
    lookup = Lookup(db)
    # 페이지를 열 수 있는 사람만 알림을 받는다
    allowed = [u for u in targets if await effective_role(lookup, page_id, u) != "none"]
    if not allowed:
        return
    async with ServerWrite(db) as w:
        for uid in allowed:
            await push_notification(
                w, user_id=uid, space_id=host.get("space_id"), type="automation", navigable_block_id=page_id,
                actor_id=planner.actor_id,
                activity={"kind": "message", "automation_id": a["id"], "automation_name": name,
                          "message": text[:2000], "message_rich": rich, "page_id": page_id},
            )


async def run_automation(db: AsyncSession, a: dict, *, page: dict | None, actor_id: str, now: int | None = None,
                         source: str = "automation") -> str:
    """자동화 하나를 한 번 실행한다. 결과 상태(success·error·skipped)를 돌려주고 예외는 밖으로 내지 않는다."""
    started = time.monotonic()
    now = now or now_ms()
    lookup = Lookup(db)
    col = await lookup.collection(a.get("parent_id"))
    host = await lookup.block(col.get("parent_id")) if col else None
    if not col or not host or host.get("alive") is False or col.get("alive") is False:
        return "skipped"
    creator = a.get("created_by_id")
    page_id = page["id"] if page else None
    role = await effective_role(lookup, host["id"], creator) if isinstance(creator, str) else "none"
    # 만든 사람이 데이터베이스 전체 권한·멤버 자격을 잃었으면 그 권한을 계속 쓰지 않는다
    if not role_at_least(role, "editor") or not is_space_member(await lookup.space(host.get("space_id")), creator):
        await pause_for(db, a, "permission", PERMISSION_LOST)
        await record_run(db, a["id"], "error", page_id=page_id, message="권한을 잃었습니다.")
        return "error"
    if page and await effective_role(lookup, page["id"], creator) == "none":
        await record_run(db, a["id"], "skipped", page_id=page_id, message="자동화를 만든 사람이 열 수 없는 페이지입니다.")
        return "skipped"
    issues = await validate_automation(a.get("trigger") or {}, a.get("actions") or [], Look(lookup, col))
    if issues:
        await pause_for(db, a, "error", issues[0]["message"], issues[0].get("stepId"))
        await record_run(db, a["id"], "error", page_id=page_id, step_id=issues[0].get("stepId"), message=issues[0]["message"])
        return "error"
    planner = Planner(lookup, run_as=creator, actor_id=actor_id, page=page, now=now,
                      time_zone=await _time_zone_of(lookup, creator), space_id=host.get("space_id") or "")
    name = await automation_name(lookup, a)
    try:
        await plan_data_steps(planner, a.get("actions") or [])
        if planner.ops:
            await _apply(db, creator, host.get("space_id") or "", planner.ops, source)
        for row_id, tpl_id in planner.templates:
            fresh = Lookup(db)
            row = await fresh.block(row_id)
            tpl = await template_of_row(fresh, row, tpl_id, creator) if row else None
            if not tpl:
                raise AutomationError("페이지 템플릿이 올바르지 않습니다.")
            ops = await template_ops(fresh, row, tpl, creator, override=True, now_ms=now)
            if ops:
                await _apply(db, creator, row.get("space_id") or "", ops, source)
        for step in a.get("actions") or []:
            if step.get("type") == "notify":
                await _send_notifications(db, a, step, planner, host, name)
        cur = await get_record(db, "automation", a["id"]) or a
        await _save_automation(db, a["id"], {"last_run_time": now_ms(), "run_count": (cur.get("run_count") or 0) + 1})
        await record_run(db, a["id"], "success", page_id=page_id, duration_ms=int((time.monotonic() - started) * 1000))
        return "success"
    except Exception as e:  # noqa: BLE001  (실패한 실행은 자동화를 멈추고 기록한다)
        await db.rollback()
        reason, step_id = "error", None
        if isinstance(e, AutomationError):
            message, step_id = e.message, e.step_id
        elif isinstance(e, TransactionError):
            if e.status == 403:
                reason, message = "permission", "이 작업이 기록 중 하나에 접근할 수 없습니다."
            else:
                message = "자동화가 데이터를 바꾸지 못했습니다."
            logger.info("자동화 쓰기 거절 (automation=%s): %s", a.get("id"), e.message)
        elif isinstance(e, (TemplateTooLarge, PayloadTooLargeError)):
            message = "새 페이지 템플릿을 쓸 수 없습니다."
        elif isinstance(e, RpcError):
            message = e.message
        else:
            message = "예상하지 못한 오류로 자동화가 멈췄습니다."
            logger.exception("자동화 실행 실패 (automation=%s)", a.get("id"))
        await pause_for(db, a, reason, message, step_id)
        await record_run(db, a["id"], "error", page_id=page_id, step_id=step_id, message=message,
                         duration_ms=int((time.monotonic() - started) * 1000))
        return "error"


# ---------- 반복 ----------

async def schedule_recurrence(w: ServerWrite, a: dict, from_ms: int | None = None) -> dict:
    """반복 자동화의 다음 실행을 계산해 예약한다(ServerWrite 안에서). 바뀐 레코드를 돌려준다."""
    from_ms = from_ms if from_ms is not None else now_ms()
    await cancel_job(w.db, job_key(a["id"]))
    trig = a.get("trigger") or {}
    if a.get("alive") is False or a.get("status") != "active" or trig.get("type") != "recurrence" or not trig.get("recurrence"):
        if a.get("next_run_time"):
            return await w.save("automation", {**a, "next_run_time": None})
        return a
    nxt = next_occurrence(trig["recurrence"], from_ms, a.get("recurrence_runs") or 0)
    if nxt is None:
        return await w.save("automation", {**a, "status": "completed", "next_run_time": None})
    await schedule_job(w.db, RECURRENCE_KIND, job_key(a["id"]), nxt, {"id": a["id"], "at": nxt})
    return a if a.get("next_run_time") == nxt else await w.save("automation", {**a, "next_run_time": nxt})


async def run_recurrence(db: AsyncSession, payload: Any, job: Any = None) -> None:
    aid = str((payload or {}).get("id") or "") if isinstance(payload, dict) else ""
    a = await get_record(db, "automation", aid)
    if not a or a.get("alive") is False or a.get("status") != "active" or (a.get("trigger") or {}).get("type") != "recurrence":
        return
    now = now_ms()
    updated = await _save_automation(db, aid, {"recurrence_runs": (a.get("recurrence_runs") or 0) + 1}) or a
    # 반복 템플릿은 템플릿 주인이 만든 페이지이고 다른 자동화를 부르지 않는다
    await run_automation(db, updated, page=None, actor_id=a.get("created_by_id"), now=now,
                         source="recurring_template" if a.get("template_id") else "automation")
    # 실행한 뒤에는 예외를 밖으로 내지 않는다(예약 실행기가 다시 시도하면 같은 실행이 겹친다)
    try:
        fresh = await get_record(db, "automation", aid)
        if fresh and fresh.get("status") == "active":
            at = payload.get("at") if isinstance(payload.get("at"), int) else now
            async with ServerWrite(db) as w:
                latest = await w.get("automation", aid)
                if latest and latest.get("status") == "active":
                    await schedule_recurrence(w, latest, max(now, at))
    except Exception:
        await db.rollback()
        logger.exception("반복 자동화 다음 실행 예약 실패 (automation=%s)", aid)
        cur = await get_record(db, "automation", aid)
        if cur:
            await pause_for(db, cur, "error", "다음 실행 시각을 정하지 못해 자동화가 멈췄습니다.")


# ---------- 복제한 데이터베이스의 자동화(원본 copyAutomationsOfDuplicates) ----------

def _remap(value: Any, id_map: dict[str, str]) -> Any:
    s = json.dumps(value, ensure_ascii=False)
    for old, new in id_map.items():
        s = s.replace(json.dumps(old), json.dumps(new))
    return json.loads(s)


async def copy_automations(db: AsyncSession, payload: Any, job: Any = None) -> None:
    """복제한 데이터베이스(페이지 복제, 템플릿 안 데이터베이스)는 원본의 자동화를 가져온다. 복사본은 복제한 사람의
    것이고 복사본 데이터베이스·블록·보기를 가리킨다. 반복 템플릿 자동화는 옮기지 않는다(템플릿은 복사되지 않는다)."""
    if not isinstance(payload, dict):
        return
    uid = payload.get("userId")
    lookup = Lookup(db)
    b = await lookup.block(payload.get("blockId"))
    if not b or b.get("alive") is False or not isinstance(uid, str):
        return
    src = await lookup.block(b.get("copied_from"))
    if not src or not src.get("collection_id") or src.get("collection_id") == b.get("collection_id"):
        return
    col = await lookup.collection(b.get("collection_id"))
    if not col or col.get("parent_id") != b["id"]:
        return  # 연결된 보기: 자동화는 원래 데이터베이스에 남는다
    items = [a for a in await automations_of(db, src["collection_id"]) if not a.get("template_id")]
    if not items or await edit_problem(lookup, col, uid):
        return
    id_map = {src["collection_id"]: col["id"], src["id"]: b["id"]}
    src_views, new_views = src.get("view_ids") or [], b.get("view_ids") or []
    if len(src_views) == len(new_views):
        id_map.update(zip(src_views, new_views))
    copies: list[dict] = []
    for a in items:
        now = now_ms()
        scope = a.get("scope") or {"type": "collection"}
        scope = {"type": "collection"} if scope.get("type") == "view" and scope.get("view_id") not in id_map \
            else _remap(scope, id_map)
        rec = {
            "id": new_id(), "space_id": col.get("space_id"), "parent_table": "collection", "parent_id": col["id"],
            "alive": True, "status": "active" if a.get("status") == "active" else "paused",
            "properties": dict(a.get("properties") or {}), "scope": scope, "trigger": _remap(a.get("trigger"), id_map),
            "actions": _remap(a.get("actions") or [], id_map), "created_by_id": uid, "created_by_table": "lit_user",
            "created_time": now, "last_edited_by_id": uid, "last_edited_time": now, "run_count": 0,
        }
        if rec["status"] == "active" and await validate_automation(rec["trigger"], rec["actions"], Look(lookup, col)):
            rec["status"] = "paused"
        copies.append(rec)
    async with ServerWrite(db) as w:
        for rec in copies:
            saved = await w.save("automation", rec)
            if (saved.get("trigger") or {}).get("type") == "recurrence":
                await schedule_recurrence(w, saved)


register_job_handler(WINDOW_KIND, fire_window)
register_job_handler(RECURRENCE_KIND, run_recurrence)
register_job_handler(COPY_KIND, copy_automations)
