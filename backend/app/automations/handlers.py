"""자동화·반복 템플릿·버튼 서버 단계 RPC: 원본 server api/modules/automations.ts.

자동화 레코드(`automation` 테이블, 부모는 데이터 소스)는 여기서만 쓴다(ServerWrite). 클라이언트는 레코드 맵과 실시간
방송으로 읽는다. 쓰기마다 "워크스페이스 멤버 + 데이터베이스 전체 권한"을 확인하고 설정을 다시 검사한다.
원본과 다른 점: 웹훅·Slack·에이전트 단계와 수식·변수는 거절한다(webhooksAllowed는 늘 false). 메일은 버튼에서만,
Gmail 대신 하이웍스로 누른 사람 이름으로 보낸다(자동화에서는 거절). 감사 기록·요청 수
제한은 이 저장소에 없어 옮기지 않았다.
"""
import html
import json
import re
from typing import Any

from sqlalchemy import select

from app.auth.models import User
from app.auth.users import COMPANY_SOURCE
from app.automations.engine import job_key, schedule_recurrence
from app.automations.model import (
    FILTER_MESSAGE, LIMITS, UNSUPPORTED_MESSAGES, WEBHOOK_MESSAGE, AutomationError, Look, automations_of, clean_actions, clean_trigger,
    edit_problem, is_id, list_runs, validate_automation,
)
from app.automations.planner import Planner
from app.automations.recurrence import clean_recurrence, recurrence_valid
from app.automations.values import UnsupportedFilter, check_filter, view_filter
from app.databases.common import require_user
from app.databases.templates import _time_zone_of
from app.mail import MailError, send_mail
from app.notifications.notify import push_notification
from app.notifications.scheduler import cancel_job
from app.records.pages import page_id_of
from app.records.permissions import Lookup, effective_role, is_space_member, role_at_least
from app.records.recordmap import RecordMapBuilder
from app.records.richtext import to_plain_text
from app.records.serverwrite import ServerWrite
from app.records.store import new_id, now_ms
from app.rpc.errors import NotFoundError, PayloadTooLargeError, PermissionDenied, ValidationError
from app.rpc.registry import RpcContext, rpc
from app.transfer.limits import run_heavy
from app.transfer.render import MAIL_FONT, Options, export_tree
from app.transfer.snapshot import SnapshotTooLarge, collect

NOT_FOUND = "데이터베이스를 찾을 수 없습니다."
_SHORT_ID = re.compile(r"^[\w-]{1,64}$")


def _ids(v: Any, limit: int = 100) -> list[str]:
    return [x for x in (v if isinstance(v, list) else []) if isinstance(x, str) and _SHORT_ID.match(x)][:limit]


async def _collection_or_raise(lookup: Lookup, collection_id: Any, uid: str) -> dict:
    col = await lookup.collection(collection_id) if isinstance(collection_id, str) and collection_id else None
    if not col or not isinstance(col.get("parent_id"), str) or await effective_role(lookup, col["parent_id"], uid) == "none":
        raise NotFoundError(NOT_FOUND)
    return col


async def _automation_or_raise(lookup: Lookup, automation_id: Any, uid: str) -> tuple[dict, dict]:
    a = await lookup.get("automation", automation_id) if isinstance(automation_id, str) and automation_id else None
    if not a or a.get("alive") is False:
        raise NotFoundError("자동화를 찾을 수 없습니다.")
    return a, await _collection_or_raise(lookup, a.get("parent_id"), uid)


async def _assert_can_edit(lookup: Lookup, col: dict, uid: str) -> None:
    p = await edit_problem(lookup, col, uid)
    if p:
        raise (NotFoundError if p[1] == 404 else PermissionDenied)(p[0])


async def _assert_targets(lookup: Lookup, actions: list[dict], uid: str) -> None:
    """페이지 추가·페이지 바꾸기의 대상 데이터베이스는 편집하는 사람이 고칠 수 있어야 한다."""
    for a in actions:
        if a["type"] in ("add_page", "edit_pages") and a.get("collection_id"):
            target = await lookup.collection(a["collection_id"])
            if not target or not role_at_least(await effective_role(lookup, target.get("parent_id"), uid), "read_and_write"):
                raise PermissionDenied("이 자동화를 고치려면 대상 데이터베이스를 모두 편집할 수 있어야 합니다.")


def _refuse_excluded(actions: list[dict]) -> None:
    for a in actions:
        if a["type"] in UNSUPPORTED_MESSAGES:
            raise ValidationError(UNSUPPORTED_MESSAGES[a["type"]])


async def _record_map(db, uid: str, items: list[dict]) -> dict:
    lookup = Lookup(db)
    rm = RecordMapBuilder(lookup, uid)
    for a in items:
        await rm.add("automation", a)
        creator = await lookup.get("lit_user", a.get("created_by_id"))
        if creator:
            await rm.add("lit_user", creator, "reader")
    return rm.map


@rpc("getAutomations")
async def get_automations(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """데이터 소스의 자동화 목록과 부른 사람이 고칠 수 있는지."""
    uid = require_user(ctx)
    lookup = Lookup(ctx.db)
    col = await _collection_or_raise(lookup, body.get("collectionId"), uid)
    items = await automations_of(ctx.db, col["id"])
    problem = await edit_problem(lookup, col, uid)
    return {
        "automationIds": [a["id"] for a in items], "canEdit": problem is None, "editProblem": problem[0] if problem else None,
        "role": await effective_role(lookup, col["parent_id"], uid), "webhooksAllowed": False,
        "recordMap": await _record_map(ctx.db, uid, items),
    }


@rpc("saveAutomation")
async def save_automation(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """자동화 만들기·고치기. 켜진 상태(status가 paused가 아님)로 저장하려면 설정에 문제가 없어야 한다."""
    uid = require_user(ctx)
    lookup = Lookup(ctx.db)
    col = await _collection_or_raise(lookup, body.get("collectionId"), uid)
    await _assert_can_edit(lookup, col, uid)
    auto = body.get("automation")
    if not isinstance(auto, dict):
        raise ValidationError("자동화 설정이 올바르지 않습니다.")
    if len(json.dumps(auto, ensure_ascii=False)) > 300_000:
        raise PayloadTooLargeError("자동화가 너무 큽니다.")
    trigger = clean_trigger(auto.get("trigger"))
    if trigger["type"] == "button":
        raise ValidationError("트리거가 올바르지 않습니다.")
    actions = clean_actions(auto.get("actions"))
    _refuse_excluded(actions)
    await _assert_targets(lookup, actions, uid)
    scope: dict = {"type": "collection"}
    sc = auto.get("scope") if isinstance(auto.get("scope"), dict) else {}
    if sc.get("type") == "view" and is_id(sc.get("view_id")):
        view = await lookup.get("collection_view", sc["view_id"])
        if view and isinstance(view.get("parent_id"), str) and await effective_role(lookup, view["parent_id"], uid) != "none":
            scope = {"type": "view", "view_id": view["id"]}
            # 실행 때 보기 필터를 저장된 값으로 판정한다: 판정할 수 없는 조건(상대 날짜 등)이면 늘 건너뛰게 되니 막는다
            try:
                check_filter(view_filter(view), col.get("schema") or {})
            except UnsupportedFilter:
                if auto.get("status") != "paused":
                    raise ValidationError(FILTER_MESSAGE) from None
    want_active = auto.get("status") != "paused"
    issues = await validate_automation(trigger, actions, Look(lookup, col))
    if want_active and issues:
        raise ValidationError(issues[0]["message"])
    host = await lookup.block(col["parent_id"]) or {}
    name = (auto.get("name") if isinstance(auto.get("name"), str) else "")[:LIMITS["name_length"]].strip()
    now = now_ms()
    async with ServerWrite(ctx.db) as w:
        existing = await w.get("automation", auto["id"]) if is_id(auto.get("id")) else None
        if existing and (existing.get("parent_id") != col["id"] or existing.get("alive") is False):
            raise NotFoundError("자동화를 찾을 수 없습니다.")
        if existing:
            rec = {**existing, "properties": {**(existing.get("properties") or {}), "name": name}, "scope": scope,
                   "trigger": trigger, "actions": actions, "status": "active" if want_active else "paused",
                   "paused_reason": None if want_active else existing.get("paused_reason"),
                   "last_error": None if want_active else existing.get("last_error"),
                   "last_edited_by_id": uid, "last_edited_time": now}
            if json.dumps(existing.get("trigger"), sort_keys=True) != json.dumps(trigger, sort_keys=True):
                rec.update(recurrence_runs=0, next_run_time=None)
        else:
            rec = {"id": new_id(), "space_id": host.get("space_id"), "parent_table": "collection", "parent_id": col["id"],
                   "alive": True, "status": "active" if want_active else "paused", "properties": {"name": name},
                   "scope": scope, "trigger": trigger, "actions": actions, "created_by_id": uid,
                   "created_by_table": "lit_user", "created_time": now, "last_edited_by_id": uid, "last_edited_time": now,
                   "run_count": 0}
        rec = await w.save("automation", rec)
        if trigger["type"] == "recurrence":
            rec = await schedule_recurrence(w, rec)
        else:
            await cancel_job(ctx.db, job_key(rec["id"]))
    return {"automationId": rec["id"], "recordMap": await _record_map(ctx.db, uid, [rec])}


@rpc("setAutomationStatus")
async def set_automation_status(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """켜기 ⇄ 멈추기. 다시 켜면 설정을 검사하고 오류를 지운다."""
    uid = require_user(ctx)
    lookup = Lookup(ctx.db)
    a, col = await _automation_or_raise(lookup, body.get("automationId"), uid)
    await _assert_can_edit(lookup, col, uid)
    if body.get("status") == "active":
        _refuse_excluded(a.get("actions") or [])
        issues = await validate_automation(a.get("trigger") or {}, a.get("actions") or [], Look(lookup, col))
        if issues:
            raise ValidationError(issues[0]["message"])
    async with ServerWrite(ctx.db) as w:
        cur = await w.get("automation", a["id"]) or a
        if body.get("status") == "active":
            rec = await w.save("automation", {**cur, "status": "active", "paused_reason": None, "last_error": None,
                                              "last_edited_by_id": uid, "last_edited_time": now_ms()})
            if (rec.get("trigger") or {}).get("type") == "recurrence":
                rec = await schedule_recurrence(w, rec)
        else:
            rec = await w.save("automation", {**cur, "status": "paused", "paused_reason": None,
                                              "last_edited_by_id": uid, "last_edited_time": now_ms()})
            await cancel_job(ctx.db, job_key(rec["id"]))
    return {"recordMap": await _record_map(ctx.db, uid, [rec])}


@rpc("deleteAutomation")
async def delete_automation(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    lookup = Lookup(ctx.db)
    a, col = await _automation_or_raise(lookup, body.get("automationId"), uid)
    await _assert_can_edit(lookup, col, uid)
    async with ServerWrite(ctx.db) as w:
        cur = await w.get("automation", a["id"]) or a
        rec = await w.save("automation", {**cur, "alive": False, "last_edited_by_id": uid, "last_edited_time": now_ms()})
        await cancel_job(ctx.db, job_key(rec["id"]))
    return {"recordMap": await _record_map(ctx.db, uid, [rec])}


@rpc("duplicateAutomation")
async def duplicate_automation(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    uid = require_user(ctx)
    lookup = Lookup(ctx.db)
    a, col = await _automation_or_raise(lookup, body.get("automationId"), uid)
    await _assert_can_edit(lookup, col, uid)
    now = now_ms()
    base_name = (a.get("properties") or {}).get("name") or ""
    if not base_name:
        u = await lookup.get("lit_user", a.get("created_by_id"))
        base_name = f"{u['name']}님의 자동화" if u and u.get("name") else "자동화"
    copy = {
        **{k: v for k, v in a.items() if k not in ("version", "applied_tx_ids")}, "id": new_id(),
        "properties": {**(a.get("properties") or {}), "name": f"{base_name} (1)"}, "created_by_id": uid,
        "created_by_table": "lit_user", "created_time": now, "last_edited_by_id": uid, "last_edited_time": now,
        "run_count": 0, "last_run_time": None, "last_error": None, "paused_reason": None, "next_run_time": None,
        "recurrence_runs": 0, "template_id": None, "actions": [dict(s) for s in a.get("actions") or []],
    }
    async with ServerWrite(ctx.db) as w:
        rec = await w.save("automation", copy)
        if (rec.get("trigger") or {}).get("type") == "recurrence":
            rec = await schedule_recurrence(w, rec)
    return {"automationId": rec["id"], "recordMap": await _record_map(ctx.db, uid, [rec])}


@rpc("getAutomationRuns")
async def get_automation_runs(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """실행 기록(최근 50개: 성공·오류·건너뜀, 실패한 단계)."""
    uid = require_user(ctx)
    a, _ = await _automation_or_raise(Lookup(ctx.db), body.get("automationId"), uid)
    try:
        limit = int(body.get("limit") or 50)
    except (TypeError, ValueError):
        limit = 50
    return {"runs": await list_runs(ctx.db, a["id"], limit)}


# ---------- 반복 템플릿 ----------

_FREQ_LABEL = {"hour": "매시간", "day": "매일", "week": "매주", "month": "매달", "year": "매년"}


async def _template_repeat(db, tpl: dict) -> dict | None:
    if tpl.get("parent_table") != "collection":
        return None
    return next((a for a in await automations_of(db, tpl.get("parent_id")) if a.get("template_id") == tpl["id"]), None)


async def _nesting_problem(lookup: Lookup, tpl: dict, rec: dict) -> str | None:
    """원본 nestingProblem: 반복 템플릿 안의 템플릿은 너무 자주·깊게 반복할 수 없다."""
    depth = 0
    cur: dict | None = tpl
    for _ in range(200):
        if not cur:
            break
        parent = None
        if cur.get("parent_table") == "block":
            parent = await lookup.block(cur.get("parent_id"))
        elif cur.get("parent_table") == "collection":
            c = await lookup.collection(cur.get("parent_id"))
            parent = await lookup.block(c.get("parent_id")) if c else None
        if parent and parent.get("is_template") and cur["id"] != tpl["id"]:
            outer = await _template_repeat(lookup.db, parent)
            outer_rec = ((outer or {}).get("trigger") or {}).get("recurrence") or {}
            if outer and outer.get("status") == "active" and (outer.get("trigger") or {}).get("type") == "recurrence":
                depth += 1
                if outer_rec.get("frequency") in ("day", "hour"):
                    return "다른 반복 템플릿이 이미 매일 만듭니다."
                if depth >= 3:
                    return "다른 반복 템플릿들이 이미 자동으로 만듭니다."
                if rec["frequency"] in ("day", "hour"):
                    return f"{_FREQ_LABEL.get(outer_rec.get('frequency'), '매주')} 반복되는 템플릿 안에 들어 있습니다."
        cur = parent
    return None


@rpc("setTemplateRecurrence")
async def set_template_recurrence(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """템플릿 ••• › 반복(null이면 끈다). 반복은 부른 사람이 만든 자동화다."""
    uid = require_user(ctx)
    lookup = Lookup(ctx.db)
    tid = body.get("templateId")
    tpl = await lookup.block(tid) if isinstance(tid, str) and tid else None
    if not tpl or tpl.get("alive") is False or not tpl.get("is_template") or tpl.get("parent_table") != "collection":
        raise NotFoundError("템플릿을 찾을 수 없습니다.")
    col = await _collection_or_raise(lookup, tpl.get("parent_id"), uid)
    host = await lookup.block(col["parent_id"]) or {}
    role = await effective_role(lookup, col["parent_id"], uid)
    if not role_at_least(role, "read_and_write") or not is_space_member(await lookup.space(host.get("space_id")), uid):
        raise PermissionDenied("이 자동화를 편집할 권한이 없습니다.")
    # 반복은 만든 사람의 전체 권한으로 실행되므로(없으면 첫 실행에서 멈춘다) 켤 때 미리 확인한다. 원본은 편집 권한만 본다
    if body.get("recurrence") is not None and not role_at_least(role, "editor"):
        raise PermissionDenied("반복 템플릿을 만들려면 이 데이터베이스의 전체 권한이 필요합니다.")
    existing = await _template_repeat(ctx.db, tpl)
    if body.get("recurrence") is None:
        if existing:
            async with ServerWrite(ctx.db) as w:
                cur = await w.get("automation", existing["id"]) or existing
                await cancel_job(ctx.db, job_key(cur["id"]))
                await w.save("automation", {**cur, "alive": False, "last_edited_by_id": uid, "last_edited_time": now_ms()})
        return {"automationId": None}
    rec = clean_recurrence(body.get("recurrence"))
    if not rec or not recurrence_valid(rec):
        raise ValidationError("필수 항목이 비어 있습니다.")
    nested = await _nesting_problem(lookup, tpl, rec)
    if nested:
        raise ValidationError(f"이 템플릿은 반복할 수 없습니다. {nested}")
    now = now_ms()
    trigger = {"type": "recurrence", "recurrence": rec}
    actions = [{"id": "repeat", "type": "add_page", "collection_id": col["id"], "template_id": tpl["id"], "edits": []}]
    async with ServerWrite(ctx.db) as w:
        cur = await w.get("automation", existing["id"]) if existing else None
        if cur:
            a = {**cur, "trigger": trigger, "actions": actions, "status": "active", "paused_reason": None, "last_error": None,
                 "created_by_id": uid, "last_edited_by_id": uid, "last_edited_time": now, "recurrence_runs": 0,
                 "next_run_time": None}
        else:
            a = {"id": new_id(), "space_id": host.get("space_id"), "parent_table": "collection", "parent_id": col["id"],
                 "alive": True, "status": "active", "properties": {"name": ""}, "scope": {"type": "collection"},
                 "trigger": trigger, "actions": actions, "created_by_id": uid, "created_by_table": "lit_user",
                 "created_time": now, "last_edited_by_id": uid, "last_edited_time": now, "run_count": 0,
                 "template_id": tpl["id"]}
        a = await w.save("automation", a)
        a = await schedule_recurrence(w, a)
    return {"automationId": a["id"], "nextRunTime": a.get("next_run_time"), "recordMap": await _record_map(ctx.db, uid, [a])}


# ---------- 버튼 서버 단계 ----------

_TOKEN = re.compile(r"@(today|now)\b", re.I)


def text_with_tokens(s: Any) -> list[dict]:
    """원본 textWithTokens: 예전 버튼 글자의 "@today"·"@now"를 값으로."""
    if not isinstance(s, str) or not s:
        return []
    out: list[dict] = []
    last = 0
    for m in _TOKEN.finditer(s):
        if m.start() > last:
            out.append({"type": "text", "text": s[last:m.start()]})
        out.append({"type": "context", "key": "now" if m[1].lower() == "now" else "today"})
        last = m.end()
    if last < len(s):
        out.append({"type": "text", "text": s[last:]})
    return out


def _legacy_steps(raw: list) -> list[dict]:
    out = []
    for i, a in enumerate(x for x in raw if isinstance(x, dict)):
        sid = a["id"] if isinstance(a.get("id"), str) else f"step-{i + 1}"
        if a.get("type") == "notify" and not isinstance(a.get("target"), dict):
            out.append({"id": sid, "type": "notify",
                        "target": {"type": "users", "user_ids": [str(x) for x in a.get("userIds") or []]},
                        "message": text_with_tokens(str(a["message"])) if a.get("message") else []})
        else:
            out.append({**a, "id": sid})
    return out


def button_block_steps(block: dict) -> list[dict]:
    fmt = block.get("format") if isinstance(block.get("format"), dict) else {}
    raw = fmt.get("button_automation") if isinstance(fmt.get("button_automation"), dict) else {}
    actions = raw.get("actions")
    if not isinstance(actions, list):
        return []
    return clean_actions(actions if raw.get("v") == 2 else _legacy_steps(actions))


def button_property_steps(prop: dict) -> list[dict]:
    v2 = prop.get("button_automation") if isinstance(prop.get("button_automation"), dict) else None
    if v2 and isinstance(v2.get("actions"), list):
        return clean_actions(v2["actions"])
    old = prop.get("button_actions") if isinstance(prop.get("button_actions"), list) else []
    return clean_actions([{**a, "id": a.get("id") or f"legacy-{i}"} for i, a in enumerate(old) if isinstance(a, dict)])


async def _button_source(lookup: Lookup, body: dict, uid: str) -> tuple[list[dict], dict | None, str, str]:
    """(단계, 버튼이 있는 페이지·누른 행, 공간 ID, 이름). 설정은 요청이 아니라 저장된 버튼에서 읽는다."""
    denied = "이 버튼을 쓰려면 편집 권한이 필요합니다."
    if body.get("blockId"):
        block = await lookup.block(str(body["blockId"]))
        if not block or block.get("alive") is False or block.get("type") != "button":
            raise NotFoundError("버튼을 찾을 수 없습니다.")
        if not role_at_least(await effective_role(lookup, block["id"], uid), "read_and_write"):
            raise PermissionDenied(denied)
        page = await lookup.block(await page_id_of(lookup, block))
        label = to_plain_text((block.get("properties") or {}).get("title")) or "새 버튼"
        return button_block_steps(block), page, block.get("space_id") or "", label
    row = await lookup.block(str(body.get("rowId") or ""))
    if not row or row.get("alive") is False or row.get("parent_table") != "collection":
        raise NotFoundError("버튼을 찾을 수 없습니다.")
    col = await lookup.collection(row.get("parent_id"))
    prop = ((col or {}).get("schema") or {}).get(str(body.get("propertyId") or ""))
    if not col or not isinstance(prop, dict) or prop.get("type") != "button":
        raise NotFoundError("버튼을 찾을 수 없습니다.")
    if not role_at_least(await effective_role(lookup, row["id"], uid), "read_and_write"):
        raise PermissionDenied(denied)
    label = str(prop.get("button_label") or prop.get("name") or "")
    return button_property_steps(prop), row, row.get("space_id") or "", label


async def _refs_text(planner: Planner, refs: list[dict], names: dict | None = None) -> str:
    rich = await planner.message(refs or [])
    return await planner.plain_of(planner.from_value({"kind": "text", "text": "", "rich": rich}), mail=True, names=names)


async def _page_html(lookup: Lookup, uid: str, page_id: str, time_zone: str | None,
                     open_toggles: frozenset[str] | None = None) -> str:
    """누른 사람이 읽을 수 있는 범위의 페이지 내용(메일용 HTML 내보내기: 제목 머리 없이 스타일을 태그마다, 하위 페이지·첨부 파일 제외).
    open_toggles를 주면 그 밖의 토글은 접어서(제목만) 담는다."""
    try:
        snap = await collect(lookup, uid, [page_id], include_subpages=False, include_files=False)
    except SnapshotTooLarge:
        raise AutomationError("페이지가 너무 커서 메일에 담을 수 없습니다.") from None
    got = await run_heavy(export_tree, snap, page_id, Options(format="html", time_zone=time_zone, mail=True, open_toggles=open_toggles))
    data = dict(got[0]).get(got[1]) if got else None
    doc = data.decode("utf-8") if isinstance(data, bytes) else ""
    return tab_align(doc) if page_id in TAB_ALIGN_PAGES else doc


# 메일에서 "공백+:"을 탭으로 바꿔 콜론을 세로로 맞출 페이지(사용자 요청: 이 페이지만, 다른 페이지는 원문 그대로).
# shortcut: 페이지 ID를 직접 적음, 이런 페이지가 늘면 페이지 설정으로 옮길 것
TAB_ALIGN_PAGES = {"a6f42fa0-a4a8-484b-b641-31d2d543b916"}  # 운영: 유현욱 실장 업무보고 - 2026년 12월15일(화)
# Outlook PC(워드 엔진)는 mso-tab-count만 탭으로 그린다(2026-12-15 실제 메일로 확인). 브라우저 메일은 white-space:pre + tab-size
_TAB = '<span style="white-space:pre;mso-tab-count:1">\t</span>:'
_TAB_BOX = '<div style="tab-size:7em;-moz-tab-size:7em;mso-tab-stops:7em">'


def tab_align(doc: str) -> str:
    """본문 글(태그 밖)의 "공백·&nbsp; 1개 이상 + :"을 탭 + ":"으로 바꾸고, 탭 간격 7em 상자로 본문을 감싼다."""
    m = re.search(r"(<body[^>]*>)(.*)(</body>)", doc, re.S)
    if not m:
        return doc
    body = re.sub(r">([^<]*)<", lambda t: ">" + re.sub(r"(?:[  ]|&nbsp;)+:", _TAB, t[1]) + "<", f">{m[2]}<")[1:-1]
    return doc[:m.start()] + m[1] + _TAB_BOX + body + "</div>" + m[3] + doc[m.end():]


def _mail_document(subject: str, message: str, page_doc: str, link: str = "") -> str:
    """연회색 바탕 가운데 흰 카드: 위에 제목(파란 띠, 시스템으로 가는 링크는 같은 줄 오른쪽), 메시지(꾸밈 없는 글), 페이지 내용, 바닥글.
    Outlook(워드 엔진)은 div 여백·max-width를 무시해서 틀은 표와 width·bgcolor 속성으로 짠다."""
    font = html.escape(MAIL_FONT)
    m = re.search(r"<body[^>]*>(.*)</body>", page_doc, re.S)
    body = m[1] if m else ""
    title = (f'<div style="font-family:{font};font-size:22px;line-height:1.45;font-weight:700;color:#09090b">'
             f"{html.escape(subject)}</div>") if subject else ""
    note = (f'<div style="font-family:{font};font-size:14px;line-height:1.5;color:#09090b;white-space:pre-wrap;'
            f'margin:0 0 20px">{html.escape(message)}</div>'
            if message.strip() else "")
    if link:
        title = ('<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"><tr>'
                 f'<td valign="middle">{title}</td>'
                 f'<td align="right" valign="middle" style="padding-left:16px;white-space:nowrap;font-family:{font};font-size:14px;line-height:1.5">'
                 f'<a href="{html.escape(link)}" style="color:#4f46e5;font-weight:700;text-decoration:underline">'
                 "클릭하여 시스템으로 바로가기</a></td></tr></table>")
    return (
        '<!doctype html>\n<html lang="ko"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '</head>'
        '<body style="margin:0;padding:0;background:#f4f4f5">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" bgcolor="#f4f4f5" style="background:#f4f4f5">'
        '<tr><td align="center" style="padding:28px 12px">'
        '<table role="presentation" width="960" cellpadding="0" cellspacing="0" border="0" bgcolor="#ffffff"'
        ' style="width:100%;max-width:960px;background:#ffffff;border:1px solid #e4e4e7;border-top:4px solid #4f46e5">'
        f'<tr><td style="padding:26px 32px 18px;border-bottom:1px solid #e4e4e7">{title}</td></tr>'
        f'<tr><td style="padding:22px 32px 30px">{note}{body}</td></tr>'
        f'<tr><td style="padding:14px 32px;background:#fafafa;border-top:1px solid #e4e4e7;font-family:{font};'
        'font-size:12px;line-height:1.6;color:#71717a">Sentinel Workspace에서 보낸 메일입니다.</td></tr>'
        '</table></td></tr></table></body></html>'
    )


async def _mail_people(ctx: RpcContext, planner: Planner, step: dict, uid: str) -> tuple[User, list[User], list[User], list[User]]:
    """(보내는 사람, 받는 사람, 참조, 숨은참조). 메일 주소가 겹치면 앞 칸에만 남긴다."""
    targets = await planner.notify_targets(step)
    if not targets:
        raise AutomationError("받는 사람을 한 명 이상 고르세요.")
    cc_ids = await planner.notify_targets({"id": step["id"], "target": {"type": "users", **step["cc"]}}) if step.get("cc") else []
    bcc_ids = await planner.notify_targets({"id": step["id"], "target": {"type": "users", **step["bcc"]}}) if step.get("bcc") else []
    users = {u.id: u for u in (await ctx.db.scalars(select(User).where(User.id.in_([uid, *targets, *cc_ids, *bcc_ids])))).all()}
    me = users.get(uid)
    if not me or me.auth_source != COMPANY_SOURCE or not me.external_id:
        raise AutomationError("사내 계정으로 로그인한 사람만 메일을 보낼 수 있습니다.")
    seen: set[str] = set()

    def pick(ids: list[str]) -> list[User]:
        out = []
        for t in ids:
            u = users.get(t)
            if u and u.email and u.email not in seen:
                seen.add(u.email)
                out.append(u)
        return out

    to, cc, bcc = pick(targets), pick(cc_ids), pick(bcc_ids)
    if not to:
        raise AutomationError("받는 사람의 메일 주소를 찾을 수 없습니다.")
    return me, to, cc, bcc


async def _send_mail_step(ctx: RpcContext, lookup: Lookup, planner: Planner, step: dict, page: dict | None, uid: str,
                          edit: Any = None) -> None:
    """누른 사람의 하이웍스 아이디(= 사내 아이디)로, 고른 받는 사람 모두에게 메시지와 페이지 내용을 보낸다.
    받는 사람의 페이지 권한은 보지 않는다(누른 사람이 골라 보내는 것이고, 내용은 누른 사람이 읽을 수 있는 범위).
    edit: 보내기 전 확인 창에서 이번 한 번만 고친 {subject, message}(재보고 등). 버튼 설정은 기본값.
    빈 제목은 설정한 제목, 빈 메시지는 메시지 없이."""
    me, to_u, cc_u, bcc_u = await _mail_people(ctx, planner, step, uid)
    to, cc, bcc = ([u.email for u in us] for us in (to_u, cc_u, bcc_u))
    page_id = page["id"] if page else None
    names = step.get("names") or {}
    subject = (await _refs_text(planner, step.get("subject") or [], names)).strip()
    message = await _refs_text(planner, step.get("message") or [], names)
    edit = edit if isinstance(edit, dict) else {}
    if isinstance(edit.get("subject"), str) and edit["subject"].strip():
        subject = " ".join(edit["subject"].split())  # 줄바꿈이 섞여 와도 한 줄로
    if isinstance(edit.get("message"), str):
        message = edit["message"][:10000]  # 메일 크기만 막는 넉넉한 상한
    page_doc = await _page_html(lookup, uid, page_id, planner.time_zone) if page_id else ""
    content = _mail_document(subject, message, page_doc)
    try:
        await send_mail(sender_id=me.external_id, to=to, cc=cc, bcc=bcc, subject=subject[:200], html=content)
    except MailError as e:
        raise AutomationError(e.message) from None


@rpc("previewButtonMail")
async def preview_button_mail(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """보내기 전 확인 창에 띄울 받는 사람·참조·숨은참조 이름(메일에서 부르는 이름). 보내지는 않는다."""
    uid = require_user(ctx)
    lookup = Lookup(ctx.db)
    steps, page, space_id, _ = await _button_source(lookup, body, uid)
    step = next((s for s in steps if s["id"] == body.get("stepId") and s["type"] == "mail"), None)
    if step is None:
        return {"ok": False, "message": "메일 단계를 찾을 수 없습니다."}
    planner = Planner(lookup, run_as=uid, actor_id=uid, page=page, now=now_ms(),
                      time_zone=await _time_zone_of(lookup, uid), space_id=space_id)
    try:
        _, to, cc, bcc = await _mail_people(ctx, planner, step, uid)
    except AutomationError as e:
        return {"ok": False, "message": e.message}
    names = step.get("names") or {}
    subject = (await _refs_text(planner, step.get("subject") or [], names)).strip()
    message = await _refs_text(planner, step.get("message") or [], names)
    return {"ok": True, "subject": subject, "body": message, **{k: [await planner.mail_name(u.id, names) or u.email for u in us]
                           for k, us in (("to", to), ("cc", cc), ("bcc", bcc))}}


@rpc("runButtonServerSteps")
async def run_button_server_steps(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """버튼의 서버 단계(알림 보내기). 누른 사람이 버튼이 있는 페이지를 편집할 수 있어야 한다.
    `context.pages`는 앞 단계(화면이 실행한 페이지 추가·바꾸기)가 만든·바꾼 페이지다."""
    uid = require_user(ctx)
    lookup = Lookup(ctx.db)
    steps, page, space_id, label = await _button_source(lookup, body, uid)
    wanted = set(_ids(body.get("stepIds"), LIMITS["steps"]))
    planner = Planner(lookup, run_as=uid, actor_id=uid, page=page, now=now_ms(),
                      time_zone=await _time_zone_of(lookup, uid), space_id=space_id)
    context = body.get("context") if isinstance(body.get("context"), dict) else {}
    edits = body.get("edits") if isinstance(body.get("edits"), dict) else {}  # 확인 창에서 고친 메일 제목·메시지
    step_pages = context.get("pages") if isinstance(context.get("pages"), dict) else {}
    results: list[dict] = []
    for step in steps:
        try:
            if step["type"] in ("add_page", "edit_pages", "edit_property") and isinstance(step_pages.get(step["id"]), list):
                readable = [i for i in _ids(step_pages[step["id"]], LIMITS["pages_per_action"])
                            if await effective_role(lookup, i, uid) != "none"]
                planner.step_pages[step["id"]] = (readable, step["type"] != "edit_pages")
            if step["id"] not in wanted:
                continue
            if step["type"] == "notify":
                targets = await planner.notify_targets(step)
                if not targets:
                    raise AutomationError("받는 사람을 한 명 이상 고르세요.")
                rich = await planner.message(step["message"])
                text = await planner.plain_of(planner.from_value({"kind": "text", "text": "", "rich": rich}))
                page_id = page["id"] if page else None
                allowed = [t for t in targets if not page_id or await effective_role(lookup, page_id, t) != "none"]
                if allowed:
                    async with ServerWrite(ctx.db) as w:
                        for target in allowed:
                            await push_notification(
                                w, user_id=target, space_id=space_id, type="automation", navigable_block_id=page_id,
                                actor_id=uid,
                                activity={"kind": "message", "button": True, "automation_name": label,
                                          "message": text[:LIMITS["message_length"]], "message_rich": rich,
                                          "page_id": page_id},
                            )
                results.append({"stepId": step["id"], "ok": True})
            elif step["type"] == "mail":
                await _send_mail_step(ctx, lookup, planner, step, page, uid, edits.get(step["id"]))
                results.append({"stepId": step["id"], "ok": True})
            elif step["type"] == "webhook":
                raise AutomationError(WEBHOOK_MESSAGE)
        except AutomationError as e:
            if step["id"] in wanted:
                results.append({"stepId": step["id"], "ok": False, "message": e.message})
                return {"ok": False, "message": e.message, "results": results}
    return {"ok": True, "results": results}

