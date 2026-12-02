"""양식 설정·답 검사·인코딩: 원본 packages/shared/src/form/index.ts.

양식은 `form` 보기 레코드에 산다: collection_view.format.form_config = {title, description, icon, cover,
questions: [{id, config}], permission, anonymous, submissionAccess, submitScreen, ownerId, templateId}.
"""
import math
import re
from typing import Any
from urllib.parse import urlparse

FORM_QUESTION_TYPES = frozenset({
    "title", "text", "number", "select", "multi_select", "date", "person", "file", "checkbox", "url", "email",
    "phone_number", "relation", "place",
})
# 공개("웹의 누구나") 양식이 보여 주지 않는 질문 종류
PUBLIC_UNSUPPORTED_TYPES = frozenset({"person", "relation"})
_EMAIL = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
_PHONE = re.compile(r"^[+()\-.\s\d]{3,}$")
_SCHEME = re.compile(r"^[a-z]+://", re.I)


def supports_question(p: Any) -> bool:
    return isinstance(p, dict) and p.get("type") in FORM_QUESTION_TYPES


def form_config_of(fmt: Any) -> dict | None:
    c = fmt.get("form_config") if isinstance(fmt, dict) else None
    if not isinstance(c, dict) or not isinstance(c.get("questions"), list):
        return None
    return c


def questions_of(form: dict) -> list[dict]:
    return [q for q in form.get("questions") or [] if isinstance(q, dict) and isinstance(q.get("config"), dict)
            and isinstance(q.get("id"), str)]


def question_name(q: dict, schema: dict) -> str:
    p = schema.get(q["config"].get("propertyId"))
    if q["config"].get("shouldSyncQuestionNameToPropertyName") is not False and isinstance(p, dict):
        return str(p.get("name") or "")
    return str(q["config"].get("name") or (p or {}).get("name") or "")


def _checked(v: Any) -> bool:
    return v is True or v in ("true", "Yes")


def condition_met(c: dict, answer: Any) -> bool:
    values = [str(x) for x in c.get("values") or []]
    if not values:
        return False
    if "checked" in values or "unchecked" in values:
        return ("checked" if _checked(answer) else "unchecked") in values
    if isinstance(answer, list):
        picked = {_js_str(x) for x in answer}
    elif answer is None or answer == "":
        picked = set()
    else:
        picked = {_js_str(answer)}
    return all(v in picked for v in values) if c.get("operator") == "all" else any(v in picked for v in values)


def _js_str(x: Any) -> str:
    if x is True:
        return "true"
    if x is False:
        return "false"
    if isinstance(x, float) and x.is_integer():
        return str(int(x))
    return str(x)


def visible_question_ids(questions: list[dict], answers: dict) -> set[str]:
    """조건부 질문은 조건이 맞고 그 조건의 질문도 보일 때만 묻는다(중첩)."""
    by_id = {q["id"]: q for q in questions}
    memo: dict[str, bool] = {}

    def shown(q: dict, depth: int = 0) -> bool:
        if q["id"] in memo:
            return memo[q["id"]]
        ok = True
        c = q["config"].get("condition")
        if isinstance(c, dict) and depth < 20:
            trigger = by_id.get(c.get("questionId"))
            ok = bool(trigger) and trigger["id"] != q["id"] and shown(trigger, depth + 1) \
                and condition_met(c, answers.get(trigger["id"]))
        memo[q["id"]] = ok
        return ok

    return {q["id"] for q in questions if shown(q)}


def is_empty_answer(v: Any) -> bool:
    if v is None or v is False:
        return True
    if isinstance(v, str):
        return not v.strip()
    if isinstance(v, list):
        return not v
    if isinstance(v, dict):
        return not v.get("start_date")
    return False


def _number(v: Any) -> float | None:
    try:
        n = float(str(v).replace(",", "").strip())
    except ValueError:
        return None
    return n if math.isfinite(n) else None


def validate_answer(q: dict, p: dict | None, v: Any) -> str | None:
    """질문마다의 검사 문구."""
    if not p:
        return None
    if is_empty_answer(v):
        return "이 질문에 답해 주세요." if q["config"].get("isRequired") else None
    t = p.get("type")
    if t == "email":
        return None if _EMAIL.match(str(v).strip()) else "올바른 이메일 주소가 아닙니다."
    if t == "number":
        return None if _number(v) is not None else "올바른 숫자가 아닙니다."
    if t == "url":
        s = str(v).strip()
        u = urlparse(s if _SCHEME.match(s) else f"https://{s}")
        return None if u.netloc and ("." in s or _SCHEME.match(s)) and " " not in s else "올바른 URL이 아닙니다."
    if t == "phone_number":
        return None if _PHONE.match(str(v).strip()) else "올바른 전화번호를 입력하세요."
    if t in ("multi_select", "person", "relation"):
        mx = q["config"].get("maxSelection")
        if isinstance(mx, int) and mx > 0 and isinstance(v, list) and len(v) > mx:
            return f"{mx}개까지만 고를 수 있습니다."
    return None


def encode_answer(p: dict, v: Any, space_id: str | None = None) -> list | None:
    """답을 속성의 저장 모양으로. 저장하지 않을 답이면 None."""
    t = p.get("type")
    if is_empty_answer(v):
        return [["No"]] if t == "checkbox" else None
    if t in ("title", "text", "url", "email", "phone_number"):
        return [[str(v).strip()]]
    if t == "place":
        s = str(v).strip()
        return [["‣", [["plc", {"name": s, "address": s}]]]]
    if t == "number":
        n = _number(v)
        if n is None:
            return None
        return [[str(int(n)) if n.is_integer() and abs(n) < 1e21 else str(n)]]
    if t == "select":
        s = str(v[0]) if isinstance(v, list) else str(v)
        return [[s]] if s else None
    if t == "multi_select":
        items = [str(x).replace(",", " ").strip() for x in (v if isinstance(v, list) else [v])]
        items = [x for x in items if x]
        return [[",".join(items)]] if items else None
    if t == "checkbox":
        return [["Yes" if v else "No"]]
    if t == "date":
        if not isinstance(v, dict):
            return None
        d = {k: str(v[k]) for k in ("start_date", "start_time", "end_date", "end_time", "time_zone") if isinstance(v.get(k), str)}
        kind = ("datetimerange" if d.get("start_time") else "daterange") if d.get("end_date") \
            else ("datetime" if d.get("start_time") else "date")
        return [["‣", [["d", {"type": kind, **d}]]]]
    if t in ("person", "relation"):
        ids = [str(x) for x in (v if isinstance(v, list) else [v])]
        out: list = []
        for i, x in enumerate(ids):
            if i:
                out.append([","])
            out.append(["‣", [["u", x]]] if t == "person" else ["‣", [["p", x, space_id or ""]]])
        return out or None
    if t == "file":
        out = []
        for i, f in enumerate(x for x in (v if isinstance(v, list) else []) if isinstance(x, dict)):
            if i:
                out.append([","])
            out.append([str(f.get("name") or ""), [["a", str(f.get("url") or "")]]])
        return out or None
    return None
