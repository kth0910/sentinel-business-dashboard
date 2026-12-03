"""자동화 설정 정리·검사와 레코드·실행 기록: 원본 server api/modules/automations.ts의 clean*, shared/automation/validate.ts,
server automations/engine.ts의 automationsOf·automationEditProblem·listRuns·recordRun.

원본과 다른 점(이 저장소에서 막은 단계): 웹훅·메일·Slack·에이전트 단계와 수식·변수(define_variables, 수식·변수 값)는
저장·실행하지 않는다. 자동화 화면은 저장할 때 첫 문제를 한국어로 보여 준다.
"""
import json
import re
from typing import Any

from sqlalchemy import BigInteger, Column, Index, String, Table, Text, delete, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.automations.recurrence import clean_recurrence, recurrence_valid
from app.automations.values import EDITABLE_PROPERTY_TYPES, TRIGGER_PROPERTY_TYPES, UnsupportedFilter, check_filter
from app.db import Base
from app.records.permissions import Lookup, effective_role, is_space_member, role_at_least
from app.records.store import children_of, new_id, now_ms

# 원본 LIMITS
LIMITS = {
    "steps": 25, "notify_users": 20, "pages_per_action": 1000, "name_length": 200, "message_length": 2000,
    "runs_kept": 100,
}
CONTEXT_KEYS = frozenset({"page", "actor", "page_creator", "now", "today"})
CONDITION_OPS = frozenset({
    "edited", "cleared", "is", "is_not", "contains", "does_not_contain", "starts_with", "ends_with", "equals",
    "not_equals", "greater_than", "less_than", "greater_than_or_equal_to", "less_than_or_equal_to",
})
EDIT_OPS = frozenset({"set", "clear", "add", "remove", "toggle"})
_ID = re.compile(r"^[\w-]{1,100}$")
_SHORT_ID = re.compile(r"^[\w-]{1,64}$")
_YMD = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# 막은 단계의 문구
WEBHOOK_MESSAGE = "웹훅 보내기는 아직 쓸 수 없습니다."
FORMULA_MESSAGE = "수식과 변수는 아직 자동화에서 쓸 수 없습니다."
FILTER_MESSAGE = "이 필터 조건은 자동화에서 아직 쓸 수 없습니다."
UNSUPPORTED_MESSAGES = {
    "webhook": WEBHOOK_MESSAGE,
    "define_variables": FORMULA_MESSAGE,
    "mail": "메일은 버튼에서만 보낼 수 있습니다.",
    "slack": "Slack 알림은 쓸 수 없습니다.",
    "agent": "에이전트 단계는 쓸 수 없습니다.",
}

automation_runs = Table(
    "automation_runs",
    Base.metadata,
    Column("id", String, primary_key=True),
    Column("automation_id", String, nullable=False),
    Column("time", BigInteger, nullable=False),
    Column("status", String, nullable=False),
    Column("page_id", String),
    Column("step_id", String),
    Column("message", Text),
    Column("duration_ms", BigInteger),
    Index("ix_automation_runs_automation", "automation_id", "time"),
)


class AutomationError(Exception):
    """실행·계획 중 단계 하나의 문제(원본 AutomationError). 자동화를 멈추고 기록한다."""

    def __init__(self, message: str, step_id: str | None = None):
        super().__init__(message)
        self.message = message
        self.step_id = step_id


def is_id(v: Any) -> bool:
    return isinstance(v, str) and bool(_ID.match(v))


def _str(v: Any, limit: int = 2000) -> str:
    return v[:limit] if isinstance(v, str) else ""


# ---------- 입력 정리(원본 clean*) ----------

def _clean_date(v: Any) -> dict | None:
    if not isinstance(v, dict) or not _YMD.match(str(v.get("start_date") or "")):
        return None
    out = {"type": v.get("type") if v.get("type") in ("date", "datetime", "daterange", "datetimerange") else "date",
           "start_date": str(v["start_date"])}
    for k in ("start_time", "end_date", "end_time", "time_zone", "date_format", "time_format"):
        if isinstance(v.get(k), str):
            out[k] = v[k][:64]
    return out


def clean_ref(r: Any) -> dict | None:
    if not isinstance(r, dict):
        return None
    t = r.get("type")
    if t == "text":
        return {"type": "text", "text": _str(r.get("text"), LIMITS["message_length"])}
    if t == "option":
        return {"type": "option", "name": _str(r.get("name"), 200)}
    if t in ("user", "page"):
        return {"type": t, "id": r["id"]} if is_id(r.get("id")) else None
    if t == "date":
        d = _clean_date(r.get("date"))
        return {"type": "date", "date": d} if d else None
    if t == "checkbox":
        return {"type": "checkbox", "checked": bool(r.get("checked"))}
    if t == "context":
        return {"type": "context", "key": r["key"]} if r.get("key") in CONTEXT_KEYS else None
    if t == "relative_date":
        try:
            amount = float(r.get("amount"))
        except (TypeError, ValueError):
            return None
        if r.get("unit") not in ("day", "week", "month", "year") or amount != amount or amount in (float("inf"), float("-inf")):
            return None
        return {"type": "relative_date", "amount": max(-1000, min(1000, int(amount))), "unit": r["unit"]}
    if t == "property":
        return {"type": "property", "property": _str(r.get("property"), 100)} if isinstance(r.get("property"), str) else None
    if t == "step":
        return {"type": "step", "step": r["step"]} if is_id(r.get("step")) else None
    if t == "variable":
        return {"type": "variable", "step": r["step"], "variable": r["variable"]} \
            if is_id(r.get("step")) and is_id(r.get("variable")) else None
    if t == "formula":
        out = {"type": "formula", "formula": _str(r.get("formula"), 5000)}
        if isinstance(r.get("name"), str):
            out["name"] = r["name"][:100]
        return out
    return None


def clean_refs(v: Any, limit: int = 50) -> list[dict]:
    return [x for x in (clean_ref(r) for r in (v if isinstance(v, list) else [])[:limit]) if x]


def clean_edits(v: Any) -> list[dict]:
    out = []
    for e in (v if isinstance(v, list) else [])[:50]:
        if isinstance(e, dict) and isinstance(e.get("property"), str) and e.get("op") in EDIT_OPS:
            out.append({"property": _str(e["property"], 100), "op": e["op"], "values": clean_refs(e.get("values"))})
    return out


def clean_filter(f: Any) -> dict | None:
    if not isinstance(f, dict) or not isinstance(f.get("filters"), list):
        return None
    s = json.dumps(f, ensure_ascii=False)
    if len(s) > 50_000:
        from app.rpc.errors import ValidationError

        raise ValidationError("필터가 너무 큽니다.")
    return json.loads(s)


def clean_trigger(t: Any) -> dict:
    t = t if isinstance(t, dict) else {}
    if t.get("type") == "recurrence":
        return {"type": "recurrence", "recurrence": clean_recurrence(t.get("recurrence"))}
    if t.get("type") == "button":
        return {"type": "button"}
    events = []
    for e in (t.get("events") if isinstance(t.get("events"), list) else [])[:20]:
        if not isinstance(e, dict):
            continue
        eid = e["id"] if is_id(e.get("id")) else new_id()
        if e.get("type") in ("page_added", "any_property_edited"):
            events.append({"id": eid, "type": e["type"]})
        elif e.get("type") == "property_edited" and isinstance(e.get("property"), str):
            cond = e.get("condition") if isinstance(e.get("condition"), dict) else {}
            op = cond.get("op") if cond.get("op") in CONDITION_OPS else "edited"
            values = cond.get("values") if isinstance(cond.get("values"), list) else []
            events.append({"id": eid, "type": "property_edited", "property": _str(e["property"], 100),
                           "condition": {"op": op, "values": [_js_str(x)[:500] for x in values[:50]]}})
    return {"type": "event", "mode": "all" if t.get("mode") == "all" else "any", "events": events}


def _js_str(x: Any) -> str:
    if x is True:
        return "true"
    if x is False:
        return "false"
    if x is None:
        return "null"
    if isinstance(x, float) and x.is_integer():
        return str(int(x))
    return str(x)


def _clean_users(tg: dict) -> dict:
    uids = [x for x in (tg.get("user_ids") if isinstance(tg.get("user_ids"), list) else [])
            if isinstance(x, str) and _SHORT_ID.match(x)][:LIMITS["notify_users"]]
    dyn = [k for k in (tg.get("dynamic") if isinstance(tg.get("dynamic"), list) else []) if k in CONTEXT_KEYS][:3]
    return {"user_ids": uids, "dynamic": dyn}


def clean_actions(items: Any) -> list[dict]:
    out: list[dict] = []
    for a in (items if isinstance(items, list) else [])[:LIMITS["steps"]]:
        if not isinstance(a, dict):
            continue
        aid = a["id"] if is_id(a.get("id")) else new_id()
        t = a.get("type")
        if t == "edit_property":
            out.append({"id": aid, "type": t, "edits": clean_edits(a.get("edits"))})
        elif t == "add_page":
            out.append({"id": aid, "type": t, "collection_id": a["collection_id"] if is_id(a.get("collection_id")) else None,
                        "template_id": a["template_id"] if is_id(a.get("template_id")) else None,
                        "edits": clean_edits(a.get("edits"))})
        elif t == "edit_pages":
            src = a.get("source") if isinstance(a.get("source"), dict) else {}
            source = None
            if src.get("type") == "step" and is_id(src.get("step")):
                source = {"type": "step", "step": src["step"]}
            elif src.get("type") == "variable" and is_id(src.get("step")) and is_id(src.get("variable")):
                source = {"type": "variable", "step": src["step"], "variable": src["variable"]}
            out.append({"id": aid, "type": t, "collection_id": a["collection_id"] if is_id(a.get("collection_id")) else None,
                        "filter": clean_filter(a.get("filter")), "source": source, "edits": clean_edits(a.get("edits"))})
        elif t in ("notify", "mail"):
            tg = a.get("target") if isinstance(a.get("target"), dict) else {}
            if tg.get("type") == "property" and isinstance(tg.get("property"), str):
                target: dict = {"type": "property", "property": _str(tg["property"], 100)}
            else:
                target = {"type": "users", **_clean_users(tg)}
            step = {"id": aid, "type": t, "target": target, "message": clean_refs(a.get("message"))}
            if t == "mail":
                step["subject"] = clean_refs(a.get("subject"))
                for k in ("cc", "bcc"):  # 참조·숨은참조(사람만)
                    if isinstance(a.get(k), dict):
                        step[k] = _clean_users(a[k])
                names = a.get("names") if isinstance(a.get("names"), dict) else {}  # 이 메일에서 부를 이름(예: "홍길동 팀장님")
                step["names"] = dict(list({k: v.strip()[:100] for k, v in names.items()
                                           if isinstance(k, str) and _SHORT_ID.match(k) and isinstance(v, str) and v.strip()}.items())[:100])
            out.append(step)
        elif t in ("webhook", "define_variables", "slack", "agent", "open", "confirm", "insert_blocks"):
            # 저장은 하되(화면이 보낸 단계를 알리기 위해) 검사에서 거절된다
            out.append({"id": aid, "type": t})
    return out


# ---------- 검사(원본 validate.ts) ----------

class Look:
    """검사에 쓰는 조회: 자동화가 속한 데이터 소스의 스키마와 레코드 읽기."""

    def __init__(self, lookup: Lookup, collection: dict | None):
        self.lookup = lookup
        self.collection_id = collection["id"] if collection else None
        self.schema = (collection or {}).get("schema") or {}

    async def collection(self, cid: str | None) -> dict | None:
        return await self.lookup.collection(cid) if cid else None

    async def block(self, bid: str | None) -> dict | None:
        return await self.lookup.block(bid) if bid else None


def _refs_problem(refs: list[dict], seen: set[str]) -> str | None:
    for r in refs or []:
        if r.get("type") in ("formula", "variable"):
            return FORMULA_MESSAGE
        if r.get("type") == "step" and r.get("step") not in seen:
            return "참조한 값을 쓸 수 없습니다."
    return None


_FREE_SET = ("title", "text", "url", "email", "phone_number", "checkbox")


def _edits_problem(edits: list[dict], schema: dict, seen: set[str]) -> str | None:
    if not edits:
        return "속성을 추가하거나 이 단계를 지우세요."
    for e in edits:
        prop = schema.get(e["property"])
        if not isinstance(prop, dict):
            return "속성이 더 이상 없습니다."
        if prop.get("type") not in EDITABLE_PROPERTY_TYPES:
            return "여기에는 이 종류의 속성을 쓸 수 없습니다."
        needs = e["op"] in ("add", "remove") or (e["op"] == "set" and prop.get("type") not in _FREE_SET)
        if needs and not e["values"]:
            return "속성을 추가하거나 이 단계를 지우세요."
        p = _refs_problem(e["values"], seen)
        if p:
            return p
    return None


def validate_trigger(trigger: dict, schema: dict) -> list[dict]:
    out: list[dict] = []
    if trigger.get("type") == "event":
        if not trigger.get("events"):
            out.append({"trigger": True, "message": "트리거를 추가하세요."})
        for ev in trigger.get("events") or []:
            if ev.get("type") != "property_edited":
                continue
            prop = schema.get(ev.get("property"))
            if not isinstance(prop, dict):
                out.append({"trigger": True, "message": "속성이 더 이상 없습니다."})
            elif prop.get("type") not in TRIGGER_PROPERTY_TYPES:
                out.append({"trigger": True, "message": "여기에는 이 종류의 속성을 쓸 수 없습니다."})
    elif trigger.get("type") == "recurrence":
        if not recurrence_valid(trigger.get("recurrence")):
            out.append({"trigger": True, "message": "필수 항목이 비어 있습니다."})
    else:
        out.append({"trigger": True, "message": "지원하지 않는 설정입니다."})
    return out


async def validate_steps(actions: list[dict], trigger: dict, look: Look) -> list[dict]:
    out: list[dict] = []
    seen: set[str] = set()
    if len(actions) > LIMITS["steps"]:
        out.append({"message": "단계가 너무 많습니다."})
    for a in actions:
        def issue(message: str) -> None:
            out.append({"stepId": a["id"], "message": message})

        t = a.get("type")
        if t == "edit_property":
            if trigger.get("type") == "recurrence":
                issue("대상을 고르세요.")
            p = _edits_problem(a["edits"], look.schema, seen)
            if p:
                issue(p)
        elif t == "add_page":
            col = await look.collection(a.get("collection_id"))
            if not a.get("collection_id"):
                issue("새 페이지를 넣을 데이터베이스를 고르세요.")
            elif not col:
                issue("데이터베이스를 찾을 수 없습니다.")
            elif col.get("alive") is False or (await look.block(col.get("parent_id")) or {}).get("alive") is False:
                issue("데이터베이스가 휴지통에 있습니다.")
            else:
                if a.get("template_id"):
                    tpl = await look.block(a["template_id"])
                    if not tpl or tpl.get("alive") is False:
                        issue("고른 템플릿이 휴지통에 있습니다.")
                    elif a["template_id"] not in (col.get("template_pages") or []):
                        issue("페이지 템플릿이 올바르지 않습니다.")
                if a["edits"]:
                    p = _edits_problem(a["edits"], col.get("schema") or {}, seen)
                    if p:
                        issue(p)
        elif t == "edit_pages":
            src = a.get("source")
            if src:
                if src.get("type") == "variable":
                    issue(FORMULA_MESSAGE)
                elif src.get("step") not in seen:
                    issue("참조한 값을 쓸 수 없습니다.")
                if not a["edits"]:
                    issue("속성을 추가하거나 이 단계를 지우세요.")
                else:
                    # 앞 단계 페이지는 여러 데이터베이스의 행일 수 있어 속성 확인은 실행 때 한다
                    for e in a["edits"]:
                        p = _refs_problem(e["values"], seen)
                        if p:
                            issue(p)
                            break
            else:
                col = await look.collection(a.get("collection_id"))
                if not a.get("collection_id"):
                    issue("이 단계의 데이터베이스를 고르세요.")
                elif not col:
                    issue("데이터베이스를 찾을 수 없습니다.")
                elif col.get("alive") is False or (await look.block(col.get("parent_id")) or {}).get("alive") is False:
                    issue("데이터베이스가 휴지통에 있습니다.")
                else:
                    schema = col.get("schema") or {}
                    f = a.get("filter")
                    if any(isinstance(x, dict) and x.get("property") and x["property"] not in schema
                           for x in (f or {}).get("filters") or []):
                        issue("필터에 지운 속성이 있습니다.")
                    else:
                        try:
                            check_filter(f, schema)
                        except UnsupportedFilter:
                            issue(FILTER_MESSAGE)
                    p = _edits_problem(a["edits"], schema, seen)
                    if p:
                        issue(p)
        elif t == "notify":
            tg = a["target"]
            if tg["type"] == "users":
                if not tg["user_ids"] and not tg.get("dynamic"):
                    issue("받는 사람을 한 명 이상 고르세요.")
            elif not isinstance(look.schema.get(tg["property"]), dict) or look.schema[tg["property"]].get("type") != "person":
                issue("대상 속성이 없습니다.")
            if not a["message"]:
                issue("알림 메시지를 쓰세요.")
            p = _refs_problem(a["message"], seen)
            if p:
                issue(p)
        else:
            issue(UNSUPPORTED_MESSAGES.get(t, "지원하지 않는 설정입니다."))
        seen.add(a["id"])
    return out


async def validate_automation(trigger: dict, actions: list[dict], look: Look) -> list[dict]:
    return [*validate_trigger(trigger, look.schema), *await validate_steps(actions, trigger, look)]


# ---------- 레코드·권한 ----------

async def automations_of(db: AsyncSession, collection_id: str) -> list[dict]:
    items = [a for a in await children_of(db, "automation", collection_id)
             if a.get("alive") is not False and a.get("parent_table") == "collection"]
    items.sort(key=lambda a: (a.get("created_time") or 0, a["id"]))
    return items


async def automation_name(lookup: Lookup, a: dict) -> str:
    name = (a.get("properties") or {}).get("name")
    if isinstance(name, str) and name:
        return name
    u = await lookup.get("lit_user", a.get("created_by_id"))
    return f"{u['name']}님의 자동화" if u and u.get("name") else "자동화"


async def edit_problem(lookup: Lookup, collection: dict | None, user_id: str | None) -> tuple[str, int] | None:
    """원본 automationEditProblem: 워크스페이스 멤버이고 데이터베이스 전체 권한이 있어야 자동화를 고친다."""
    not_found = ("데이터베이스를 찾을 수 없습니다.", 404)
    if not collection or not user_id:
        return not_found
    host = await lookup.block(collection.get("parent_id"))
    if not host:
        return not_found
    role = await effective_role(lookup, host["id"], user_id)
    if role == "none":
        return not_found
    if not is_space_member(await lookup.space(host.get("space_id")), user_id):
        return ("워크스페이스에 참여해야 자동화를 편집할 수 있습니다.", 403)
    if not role_at_least(role, "editor"):
        return ("자동화를 편집하려면 이 데이터베이스의 전체 권한이 필요합니다.", 403)
    if host.get("alive") is False:
        return ("휴지통에 있는 데이터베이스는 편집할 수 없습니다.", 403)
    return None


# ---------- 실행 기록 ----------

async def record_run(db: AsyncSession, automation_id: str, status: str, *, page_id: str | None = None,
                     step_id: str | None = None, message: str | None = None, duration_ms: int | None = None) -> None:
    """한 번의 실행을 남기고(최근 100개만 둔다) 커밋한다."""
    t = now_ms()
    await db.execute(insert(automation_runs).values(
        id=new_id(), automation_id=automation_id, time=t, status=status, page_id=page_id, step_id=step_id,
        message=message[:500] if message else None, duration_ms=duration_ms,
    ))
    keep = select(automation_runs.c.id).where(automation_runs.c.automation_id == automation_id) \
        .order_by(automation_runs.c.time.desc(), automation_runs.c.id.desc()).limit(LIMITS["runs_kept"])
    await db.execute(delete(automation_runs).where(
        automation_runs.c.automation_id == automation_id, automation_runs.c.id.not_in(keep)))
    await db.commit()


async def list_runs(db: AsyncSession, automation_id: str, limit: int = 50) -> list[dict]:
    q = select(automation_runs).where(automation_runs.c.automation_id == automation_id) \
        .order_by(automation_runs.c.time.desc(), automation_runs.c.id.desc()).limit(min(max(limit, 1), 100))
    out = []
    for r in (await db.execute(q)).all():
        run = {"id": r.id, "time": r.time, "status": r.status}
        for k in ("page_id", "step_id", "message", "duration_ms"):
            if getattr(r, k) is not None:
                run[k] = getattr(r, k)
        out.append(run)
    return out
