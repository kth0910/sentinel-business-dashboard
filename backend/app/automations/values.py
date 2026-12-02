"""저장된 속성 값 읽기·쓰기, 트리거 조건, 필터: 원본 shared/database/values.ts·filters.ts와 automation/triggers.ts 중
자동화가 쓰는 부분.

원본과 다른 점: 수식·롤업처럼 계산되는 값은 읽지 않는다(빈 값). 필터는 저장된 값으로 판정할 수 있는 연산자만 지원하고,
상대 날짜("오늘부터 1주") 같은 나머지는 `UnsupportedFilter`를 던진다(자동화 저장 때 막는다).
"""
import json
import math
import re
from typing import Any

from app.records.richtext import annotations_of, to_plain_text

# 원본 TRIGGER_PROPERTY_TYPES·EDITABLE_PROPERTY_TYPES
TRIGGER_PROPERTY_TYPES = frozenset({
    "title", "text", "number", "select", "multi_select", "status", "date", "person", "checkbox", "url", "email",
    "phone_number", "relation",
})
EDITABLE_PROPERTY_TYPES = TRIGGER_PROPERTY_TYPES | {"file"}
_COMPUTED = frozenset({"formula", "rollup", "created_time", "created_by", "last_edited_time", "last_edited_by", "button",
                       "auto_increment_id"})
TEXT_TYPES = frozenset({"title", "text", "url", "email", "phone_number"})
LIST_TYPES = frozenset({"multi_select", "person", "relation"})


class UnsupportedFilter(Exception):
    pass


def raw_of(b: dict | None, prop_id: str, prop: dict | None) -> Any:
    if not b:
        return None
    k = "title" if prop_id == "title" or (prop or {}).get("type") == "title" else prop_id
    props = b.get("properties") if isinstance(b.get("properties"), dict) else {}
    return props.get(k)


def split_multi(text: str) -> list[str]:
    return [s.strip() for s in text.split(",") if s.strip()]


def _atoms(rt: Any, kind: str) -> list:
    out = []
    for d in rt if isinstance(rt, list) else ():
        if not isinstance(d, list) or not d:
            continue
        anns = annotations_of(d)
        for a in anns if isinstance(anns, list) else ():
            if isinstance(a, list) and len(a) > 1 and a[0] == kind:
                out.append(a[1])
    return out


def _plain(rt: Any) -> str:
    try:
        return to_plain_text(rt) if isinstance(rt, list) else ""
    except (TypeError, IndexError, KeyError):
        return ""


def decode(rt: Any, prop: dict | None, block: dict | None = None) -> dict:
    """저장된 값 → {"kind": ..., ...}. kind: text·number·checkbox·select·person·relation·date·file·empty."""
    t = (prop or {}).get("type")
    if t in TEXT_TYPES:
        return {"kind": "text", "text": _plain(rt), "rich": rt if isinstance(rt, list) else []}
    if t == "number":
        s = _plain(rt).replace(",", "").strip()
        try:
            n = float(s) if s else None
        except ValueError:
            n = None
        return {"kind": "number", "number": n if n is None or math.isfinite(n) else None}
    if t == "checkbox":
        return {"kind": "checkbox", "checked": _plain(rt) == "Yes"}
    if t in ("select", "status"):
        names = [_plain(rt).strip()] if _plain(rt).strip() else []
        return {"kind": "select", "names": names}
    if t == "multi_select":
        return {"kind": "select", "names": split_multi(_plain(rt))}
    if t == "person":
        return {"kind": "person", "ids": list(dict.fromkeys(x for x in _atoms(rt, "u") if isinstance(x, str)))}
    if t == "relation":
        return {"kind": "relation", "ids": list(dict.fromkeys(x for x in _atoms(rt, "p") if isinstance(x, str)))}
    if t == "date":
        d = next((x for x in _atoms(rt, "d") if isinstance(x, dict)), None)
        return {"kind": "date", "date": d}
    if t == "file":
        return {"kind": "file", "text": _plain(rt)}
    if t in ("created_time", "last_edited_time") and block:
        ms = block.get(t)
        return {"kind": "date", "date": {"type": "date", "start_date": _ms_to_ymd(ms)} if isinstance(ms, (int, float)) else None}
    if t in ("created_by", "last_edited_by") and block:
        uid = block.get(f"{t}_id")
        return {"kind": "person", "ids": [uid] if isinstance(uid, str) else []}
    return {"kind": "empty"}


def _ms_to_ymd(ms: float) -> str:
    from datetime import datetime, timezone

    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%d")


def is_empty(v: dict) -> bool:
    k = v["kind"]
    if k == "text" or k == "file":
        return not v["text"].strip()
    if k == "number":
        return v["number"] is None
    if k == "checkbox":
        return not v["checked"]
    if k == "select":
        return not v["names"]
    if k in ("person", "relation"):
        return not v["ids"]
    if k == "date":
        return not v["date"]
    return True


def value_text(v: dict) -> str:
    k = v["kind"]
    if k in ("text", "file"):
        return v["text"]
    if k == "number":
        return "" if v["number"] is None else number_text(v["number"])
    if k == "checkbox":
        return "true" if v["checked"] else "false"
    if k == "select":
        return ", ".join(v["names"])
    if k in ("person", "relation"):
        return ", ".join(v["ids"])
    if k == "date":
        d = v["date"] or {}
        return str(d.get("start_date") or "")
    return ""


def number_text(n: float) -> str:
    """JS String(n)처럼: 정수면 소수점 없이."""
    if isinstance(n, float) and n.is_integer() and abs(n) < 1e21:
        return str(int(n))
    return str(n)


# ---------- 바뀐 속성·트리거 조건(원본 triggers.ts) ----------

def _stable(v: Any) -> str:
    if v is None or v == []:
        return ""
    return json.dumps(v, sort_keys=True, ensure_ascii=False)


def is_live_row(b: dict | None, collection_id: str) -> bool:
    return bool(b) and b.get("alive") is not False and b.get("parent_table") == "collection" \
        and b.get("parent_id") == collection_id and not b.get("is_template")


def changed_properties(before: dict | None, after: dict, schema: dict) -> list[str]:
    return [pid for pid, prop in schema.items() if isinstance(prop, dict) and prop.get("type") not in _COMPUTED
            and _stable(raw_of(before, pid, prop)) != _stable(raw_of(after, pid, prop))]


def _list_keys(v: dict) -> list[str]:
    if v["kind"] == "select":
        return v["names"]
    if v["kind"] in ("person", "relation"):
        return v["ids"]
    return []


def condition_holds(cond: dict, v: dict) -> bool:
    vals = [str(x) for x in cond.get("values") or []]
    op = cond.get("op")
    if op == "edited":
        return True
    if op == "cleared":
        return is_empty(v)
    if op in ("is", "is_not"):
        if v["kind"] == "checkbox":
            hit = any((x == "checked") == v["checked"] for x in vals) if vals else True
        elif v["kind"] == "select":
            hit = any(k in vals for k in _list_keys(v)) if vals else True
        else:
            t = value_text(v).strip().lower()
            hit = any(x.strip().lower() == t for x in vals) if vals else True
        return hit if op == "is" else not hit
    if op in ("contains", "does_not_contain"):
        if v["kind"] in ("select", "person", "relation"):
            hit = any(k in vals for k in _list_keys(v)) if vals else not is_empty(v)
        else:
            t = value_text(v).lower()
            hit = any(x and x.lower() in t for x in vals) if vals else True
        return hit if op == "contains" else not hit
    if op == "starts_with":
        return value_text(v).lower().startswith((vals[0] if vals else "").lower())
    if op == "ends_with":
        return value_text(v).lower().endswith((vals[0] if vals else "").lower())
    if v["kind"] != "number" or v["number"] is None:
        return False
    try:
        n = float(vals[0]) if vals else math.nan
    except ValueError:
        return False
    if not math.isfinite(n):
        return False
    x = v["number"]
    return {"equals": x == n, "not_equals": x != n, "greater_than": x > n, "less_than": x < n,
            "greater_than_or_equal_to": x >= n, "less_than_or_equal_to": x <= n}.get(op, False)


def event_matches(ev: dict, before: dict | None, after: dict, collection: dict, changed: list[str]) -> bool:
    cid = collection["id"]
    if not is_live_row(after, cid):
        return False  # 지운 행·템플릿은 트리거하지 않는다
    added = not is_live_row(before, cid)
    t = ev.get("type")
    if t == "page_added":
        return added
    if t == "any_property_edited":
        return not added and bool(changed)
    if t == "property_edited":
        schema = collection.get("schema") or {}
        pid = ev.get("property")
        prop = schema.get(pid)
        if not prop or pid not in changed:
            return False
        cond = ev.get("condition") or {"op": "edited"}
        if not condition_holds(cond, decode(raw_of(after, pid, prop), prop, after)):
            return False
        # 목록 조건은 참이 될 때 한 번("담당자에 홍길동 포함"은 홍길동이 더해질 때)
        if prop.get("type") in LIST_TYPES and cond.get("op") in ("contains", "does_not_contain"):
            return not condition_holds(cond, decode(raw_of(before, pid, prop), prop, before))
        return True
    return False


def trigger_matches(trigger: dict, before: dict | None, after: dict, collection: dict) -> bool:
    events = trigger.get("events") or []
    if trigger.get("type") != "event" or not events:
        return False
    changed = changed_properties(before, after, collection.get("schema") or {})
    results = [event_matches(ev, before, after, collection, changed) for ev in events]
    return all(results) if trigger.get("mode") == "all" else any(results)


# ---------- 필터(원본 filters.ts의 일부) ----------

def _filter_values(fv: Any) -> list[dict]:
    if fv is None:
        return []
    items = fv if isinstance(fv, list) else [fv]
    out = []
    for v in items:
        if not isinstance(v, dict):
            continue
        if v.get("type") not in (None, "exact"):
            raise UnsupportedFilter
        if v.get("value") in (None, ""):
            continue
        out.append(v)
    return out


def _day(d: Any) -> str | None:
    if isinstance(d, dict) and isinstance(d.get("start_date"), str):
        return d["start_date"]
    return None


_KNOWN_OPS = frozenset({
    "string_is", "string_is_not", "string_contains", "string_does_not_contain", "string_starts_with", "string_ends_with",
    "number_equals", "number_does_not_equal", "number_greater_than", "number_less_than",
    "number_greater_than_or_equal_to", "number_less_than_or_equal_to", "checkbox_is", "checkbox_is_not",
    "enum_is", "enum_is_not", "enum_contains", "enum_does_not_contain", "enum_contains_all", "status_is", "status_is_not",
    "person_contains", "person_does_not_contain", "relation_contains", "relation_does_not_contain",
    "date_is", "date_is_before", "date_is_after", "date_is_on_or_before", "date_is_on_or_after",
})


def evaluate_operator(v: dict, op: str, fv: Any) -> bool:
    if op == "is_empty":
        return is_empty(v)
    if op == "is_not_empty":
        return not is_empty(v)
    if op not in _KNOWN_OPS:
        raise UnsupportedFilter
    vals = _filter_values(fv)
    if not vals:
        return True
    first = vals[0]["value"]
    if op.startswith("string_"):
        a, b = value_text(v).strip().lower(), str(first).strip().lower()
        return {"string_is": a == b, "string_is_not": a != b, "string_contains": b in a,
                "string_does_not_contain": b not in a, "string_starts_with": a.startswith(b),
                "string_ends_with": a.endswith(b)}.get(op, True)
    if op.startswith("number_"):
        n = v["number"] if v["kind"] == "number" else None
        try:
            t = float(first)
        except (TypeError, ValueError):
            return True
        if n is None:
            return op == "number_does_not_equal"
        return {"number_equals": n == t, "number_does_not_equal": n != t, "number_greater_than": n > t,
                "number_less_than": n < t, "number_greater_than_or_equal_to": n >= t,
                "number_less_than_or_equal_to": n <= t}.get(op, True)
    if op in ("checkbox_is", "checkbox_is_not"):
        checked = v["checked"] if v["kind"] == "checkbox" else not is_empty(v)
        t = first is True or first in ("true", "Yes")
        return checked == t if op == "checkbox_is" else checked != t
    if op in ("enum_is", "enum_is_not", "enum_contains", "enum_does_not_contain", "enum_contains_all", "status_is", "status_is_not"):
        names = [x.lower() for x in v["names"]] if v["kind"] == "select" else ([value_text(v).strip().lower()] if value_text(v).strip() else [])
        targets = [str(x["value"]).strip().lower() for x in vals]
        hit = any(t in names for t in targets)
        if op == "enum_contains_all":
            return all(t in names for t in targets)
        return hit if op in ("enum_is", "enum_contains", "status_is") else not hit
    if op in ("person_contains", "person_does_not_contain", "relation_contains", "relation_does_not_contain"):
        ids = v["ids"] if v["kind"] in ("person", "relation") else []
        hit = any((x["value"].get("id") if isinstance(x["value"], dict) else str(x["value"])) in ids for x in vals)
        return hit if op.endswith("_contains") else not hit
    if op in ("date_is", "date_is_before", "date_is_after", "date_is_on_or_before", "date_is_on_or_after"):
        day = _day(v.get("date")) if v["kind"] == "date" else None
        target = _day(first) if isinstance(first, dict) else (first if isinstance(first, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", first) else None)
        if day is None:
            return False
        if target is None:
            raise UnsupportedFilter
        return {"date_is": day == target, "date_is_before": day < target, "date_is_after": day > target,
                "date_is_on_or_before": day <= target, "date_is_on_or_after": day >= target}[op]
    raise UnsupportedFilter


def matches_filter(row: dict, node: Any, schema: dict) -> bool:
    """원본 matchesFilter(저장된 값만). 지원하지 않는 조건이면 UnsupportedFilter."""
    if not isinstance(node, dict):
        return True
    if isinstance(node.get("filters"), list):
        kids = node["filters"]
        if not kids:
            return True
        if node.get("operator") == "or":
            return any(matches_filter(row, k, schema) for k in kids)
        return all(matches_filter(row, k, schema) for k in kids)
    prop = schema.get(node.get("property"))
    f = node.get("filter") if isinstance(node.get("filter"), dict) else None
    if not prop or not f or not f.get("operator"):
        return True
    if prop.get("type") in ("formula", "rollup", "button", "auto_increment_id", "verification") or f["operator"] in ("any", "none", "every"):
        raise UnsupportedFilter
    return evaluate_operator(decode(raw_of(row, node["property"], prop), prop, row), f["operator"], f.get("value"))


def check_filter(node: Any, schema: dict) -> None:
    """저장할 때: 지원하는 조건만 있는지(빈 행으로 한 번 판정해 본다)."""
    matches_filter({"properties": {}}, node, schema)


def view_filter(view: dict | None) -> dict | None:
    """보기의 필터(원본 combinedFilter): 서식의 property_filters와 query2.filter를 모두 만족."""
    if not view:
        return None
    parts = []
    fmt = view.get("format") if isinstance(view.get("format"), dict) else {}
    for pf in fmt.get("property_filters") or []:
        if isinstance(pf, dict) and isinstance(pf.get("filter"), dict):
            parts.append(pf["filter"])
    q = view.get("query2") if isinstance(view.get("query2"), dict) else {}
    if isinstance(q.get("filter"), dict) and q["filter"].get("filters"):
        parts.append(q["filter"])
    return {"operator": "and", "filters": parts} if parts else None
