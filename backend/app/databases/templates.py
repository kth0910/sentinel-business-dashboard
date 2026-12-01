"""데이터베이스 템플릿 적용: 원본 shared/automation/templateVars.ts(템플릿 변수), server/automations/templates.ts
(templateOps·templateOfRow), api/modules/database.ts의 applyDatabaseTemplate RPC를 옮긴 것.

템플릿 변수("오늘"·"지금"·"나")는 날짜 멘션의 `template_variable: "today"|"now"`와 예약된 사람 ID `TEMPLATE_ME`로
저장되고, 템플릿을 쓸 때 그 시각·그 사람으로 바뀐다. 시간대는 쓰는 사람의 `user_settings.settings.time_zone`
(없거나 올바르지 않으면 `Asia/Seoul`, 원본은 서버 시스템 시간대).

본문 하위 트리 복사는 `copy.TreeCopier`가 한다(새 ID, 인라인 데이터베이스는 새 데이터 소스·행·보기, 볼 수 없는
속성 값은 남김, 복사본끼리와 템플릿 → 행 참조를 새 ID로). 쓰기는 `apply_as_user` 한 번(출처 없이 방송).

원본과 다른 점:
- 인라인 데이터베이스는 `TreeCopier`대로 블록이 가진 모든 데이터 소스와 블록 아래 모든 보기, 그 데이터베이스의
  템플릿까지 복사한다(원본은 `collection_id`의 데이터 소스와 `view_ids`의 보기만, 템플릿은 빼고 복사했다).
  복사된 템플릿 안의 템플릿 변수는 그대로 둔다.
- 템플릿 → 새 페이지 ID 바꾸기는 보기뿐 아니라 복사된 모든 레코드에 적용된다(원본은 보기만).
- 템플릿 속성 값은 이 사람이 템플릿에서 볼 수 있고 행에서 편집할 수 있는 것만 채운다(원본은 모두 넣고 guard에 맡겼다).
"""
import json
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from app.databases.budget import spend_copy_budget
from app.databases.common import apply_as_user, record_map_of, require_user
from app.databases.copy import CopyTooLarge, TreeCopier
from app.databases.propaccess import redact_database_record, row_value_role
from app.databases.rules import can_edit_property_values
from app.records.pages import child_blocks
from app.records.permissions import Lookup, effective_role, role_at_least
from app.records.richtext import to_plain_text
from app.records.store import get_record, now_ms as current_ms
from app.rpc.errors import NotFoundError, PayloadTooLargeError, PermissionDenied
from app.rpc.registry import RpcContext, rpc

TEMPLATE_ME = "template-variable:me"
DEFAULT_TIME_ZONE = "Asia/Seoul"
MAX_TEMPLATE_OPS = 20_000
TOO_LARGE = "템플릿이 너무 커서 적용할 수 없습니다."
# 템플릿에서 행으로 가져가는 페이지 모양
_FORMAT_KEYS = ("page_icon", "page_cover", "page_cover_position", "page_full_width", "page_small_text", "page_font")


class TemplateTooLarge(Exception):
    """템플릿 적용 연산이 `MAX_TEMPLATE_OPS`를 넘었다."""


# ---------- 템플릿 변수 (원본 templateVars.ts) ----------

def _zone(time_zone: str | None) -> ZoneInfo:
    if isinstance(time_zone, str) and time_zone:
        try:
            return ZoneInfo(time_zone)
        except (ValueError, OSError, LookupError):
            pass
    return ZoneInfo(DEFAULT_TIME_ZONE)


def template_date(kind: str, now_ms: int, time_zone: str | None) -> dict:
    """`today` → 그 시간대의 날짜, `now` → 날짜·시각·시간대 이름(원본 dateFromMs·datetimeFromMs)."""
    zone = _zone(time_zone)
    local = datetime.fromtimestamp(now_ms / 1000, tz=timezone.utc).astimezone(zone)
    if kind == "now":
        return {"type": "datetime", "start_date": local.date().isoformat(), "start_time": local.strftime("%H:%M"),
                "time_zone": zone.key}
    return {"type": "date", "start_date": local.date().isoformat()}


def _is_date_variable(v: Any) -> bool:
    return isinstance(v, dict) and v.get("template_variable") in ("today", "now")


def _is_variable(a: Any) -> bool:
    if not isinstance(a, list) or len(a) < 2:
        return False
    return (a[0] == "d" and _is_date_variable(a[1])) or (a[0] == "u" and a[1] == TEMPLATE_ME)


def _annotations(d: Any) -> list | None:
    anns = d[1] if isinstance(d, list) and len(d) > 1 else None
    return anns if isinstance(anns, list) and anns else None


def instantiate_rich_text(rt: Any, *, now_ms: int, time_zone: str | None, user_id: str) -> Any:
    """템플릿 변수를 구체 값으로 바꾼 리치 텍스트. 바꿀 것이 없으면 받은 값 그대로(같은 객체)."""
    if not isinstance(rt, list) or not any(_is_variable(a) for d in rt for a in _annotations(d) or []):
        return rt
    out = []
    for d in rt:
        anns = _annotations(d)
        if not anns or not any(_is_variable(a) for a in anns):
            out.append(d)
            continue
        nxt = []
        for a in anns:
            if not _is_variable(a):
                nxt.append(a)
            elif a[0] == "d":
                v = a[1]
                concrete = template_date(v["template_variable"], now_ms, time_zone)
                # 작성자가 고른 표시 형식과 알림은 유지
                for k in ("date_format", "time_format", "reminder"):
                    if v.get(k):
                        concrete[k] = v[k]
                nxt.append(["d", concrete])
            else:
                nxt.append(["u", user_id])
        out.append([d[0], nxt])
    return out


def instantiate_properties(props: dict | None, **variables: Any) -> dict:
    """템플릿 페이지 속성 값들의 변수를 바꾼 것(`now_ms`, `time_zone`, `user_id`)."""
    return {k: instantiate_rich_text(v, **variables) for k, v in (props or {}).items()}


# ---------- templateOps ----------

def _empty(rt: Any) -> bool:
    if not isinstance(rt, list) or not rt:
        return True
    try:
        return to_plain_text(rt) == ""
    except (TypeError, IndexError, KeyError):
        return True


def _replace_id(value: Any, old: str, new: str) -> Any:
    s = json.dumps(value, ensure_ascii=False)
    return json.loads(s.replace(old, new)) if old in s else value


async def _time_zone_of(lookup: Lookup, user_id: str) -> str | None:
    us = await get_record(lookup.db, "user_settings", user_id)
    settings = us.get("settings") if isinstance(us, dict) else None
    tz = settings.get("time_zone") if isinstance(settings, dict) else None
    return tz if isinstance(tz, str) and tz else None


async def template_of_row(lookup: Lookup, row: dict, tpl_id: str, user_id: str) -> dict | None:
    """`tpl_id`가 `row`가 속한 데이터 소스의 살아 있는 템플릿이고 이 사람이 볼 수 있으면 그 블록. 보통 행은
    템플릿이 아니다(제한된 값까지 복사될 수 있다)."""
    tpl = await lookup.block(tpl_id) if isinstance(tpl_id, str) and tpl_id else None
    if not tpl or tpl.get("alive") is False or row.get("parent_table") != "collection":
        return None
    col = await lookup.collection(row.get("parent_id"))
    pages = col.get("template_pages") if col else None
    of_this_db = (
        (tpl.get("parent_table") == "collection" and tpl.get("parent_id") == row.get("parent_id") and bool(tpl.get("is_template")))
        or (isinstance(pages, list) and tpl["id"] in pages)
    )
    if not of_this_db or await effective_role(lookup, tpl["id"], user_id) == "none":
        return None
    return tpl


async def _filled_properties(lookup: Lookup, row: dict, tpl: dict, user_id: str, override: bool, variables: dict) -> dict:
    """바뀌는 속성만 {속성 ID: 값}으로 돌려준다(적용은 속성마다 `set`이라 그 사이 다른 사람이 바꾼 다른 속성은 덮지 않는다).
    원본 templateOps의 속성 채우기: 비어 있는 값은 템플릿 값으로(`override`면 템플릿 값이 비어 있지 않을 때 덮기).
    템플릿에서 볼 수 없는 값(가린 값·고아 값)은 가져오지 않고, 행에서 편집할 수 없는 속성은 그대로 둔다."""
    shown = await redact_database_record(lookup, "block", tpl, user_id)
    tpl_props = instantiate_properties(shown.get("properties") if isinstance(shown.get("properties"), dict) else {}, **variables)
    current = row.get("properties") if isinstance(row.get("properties"), dict) else {}
    props: dict = {}
    for k, v in tpl_props.items():
        cur = current.get(k)
        if not (_empty(cur) or (override and not _empty(v))):
            continue
        # 템플릿 자신을 가리키는 관계("이 템플릿")는 새 페이지를 가리킨다(템플릿에서 온 값에만)
        v = _replace_id(v, tpl["id"], row["id"])
        if v == cur or not can_edit_property_values(await row_value_role(lookup, row, k, user_id)):
            continue
        props[k] = v
    return props


async def template_ops(lookup: Lookup, row: dict, tpl: dict, user_id: str, *, override: bool = False,
                       now_ms: int | None = None) -> list[dict]:
    """템플릿 `tpl`을 행 `row`에 적용하는 연산들(둘 다 호출한 쪽이 확인했다). 넘치면 TemplateTooLarge."""
    now = now_ms if now_ms is not None else current_ms()
    variables = {"now_ms": now, "time_zone": await _time_zone_of(lookup, user_id), "user_id": user_id}
    space_id = row.get("space_id")
    rid = row["id"]

    # 본문 하위 트리: 템플릿과 복사된 ID는 새 ID로(필터가 새 페이지를 가리키게)
    copier = TreeCopier(lookup, user_id, space_id or "", rows=True, max_blocks=MAX_TEMPLATE_OPS)
    copier.id_map[tpl["id"]] = rid
    content: list[str] = []
    try:
        for c in await child_blocks(lookup, tpl):
            # 이 사람에게서 공유를 끊은 하위 페이지는 남긴다(TreeCopier와 같은 규칙)
            if c.get("permissions_unlinked") and await effective_role(lookup, c["id"], user_id) == "none":
                continue
            content.append(await copier.block(c, rid, "block"))
    except CopyTooLarge:
        raise TemplateTooLarge from None
    records = list(copier.finish().values())
    if len(records) > MAX_TEMPLATE_OPS:
        raise TemplateTooLarge
    spend_copy_budget(user_id, copier.count)  # 쓰기 전에: 넘으면 아무것도 저장하지 않는다
    # 복사된 블록의 템플릿 변수를 바꾼다(인라인 데이터베이스가 가진 템플릿과 그 본문은 템플릿이므로 그대로).
    # 템플릿은 is_template 표시가 있거나 복사된 데이터 소스의 template_pages에 있는 행(TreeCopier와 같은 판정)
    in_template: set[str] = set()
    for table, rec in records:
        pages = rec.get("template_pages") if table == "collection" else None
        if isinstance(pages, list):
            in_template.update(i for i in pages if isinstance(i, str))
    for table, rec in records:
        if table != "block":
            continue
        if rec.get("is_template") or rec["id"] in in_template or rec.get("parent_id") in in_template:
            in_template.add(rec["id"])
        elif isinstance(rec.get("properties"), dict):
            rec["properties"] = instantiate_properties(rec["properties"], **variables)

    def pointer(table: str, id_: str) -> dict:
        return {"table": table, "id": id_, "spaceId": space_id}

    ops = [{"pointer": pointer(t, r["id"]), "path": [], "command": "set", "args": r} for t, r in records]
    for k, v in (await _filled_properties(lookup, row, tpl, user_id, override, variables)).items():
        ops.append({"pointer": pointer("block", rid), "path": ["properties", k], "command": "set", "args": v})
    tpl_fmt = tpl.get("format") if isinstance(tpl.get("format"), dict) else {}
    fmt = {k: tpl_fmt[k] for k in _FORMAT_KEYS if k in tpl_fmt}
    if fmt:
        row_fmt = row.get("format") if isinstance(row.get("format"), dict) else {}
        keep = {} if override else {k: v for k, v in row_fmt.items() if k in fmt}
        ops.append({"pointer": pointer("block", rid), "path": ["format"], "command": "update", "args": {**fmt, **keep}})
    # 본문은 지금 목록 끝에 하나씩 붙인다(통째로 쓰면 그 사이 다른 사람이 붙인 블록을 덮는다)
    ops.extend({"pointer": pointer("block", rid), "path": ["content"], "command": "listAfter", "args": {"id": c}}
               for c in content)
    ops.append({"pointer": pointer("block", rid), "path": [], "command": "update", "args": {
        "last_edited_time": now, "last_edited_by_id": user_id, "last_edited_by_table": "lit_user", "copied_from": tpl["id"],
    }})
    if len(ops) > MAX_TEMPLATE_OPS:
        raise TemplateTooLarge
    return ops


# ---------- RPC ----------

@rpc("applyDatabaseTemplate")
async def apply_database_template(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """데이터베이스 템플릿을 이미 있는 행에 적용한다(새 페이지 만들기 › 템플릿, 버튼 "… 템플릿으로 페이지 추가")."""
    uid = require_user(ctx)
    lookup = Lookup(ctx.db)
    row_id, tpl_id = body.get("rowId"), body.get("templateId")
    row = await lookup.block(row_id) if isinstance(row_id, str) and row_id else None
    role = await effective_role(lookup, row["id"], uid) if row and row.get("alive") else "none"
    if role == "none":
        raise NotFoundError("페이지를 찾을 수 없습니다.")
    if not role_at_least(role, "read_and_write"):
        raise PermissionDenied("이 페이지를 편집할 권한이 없습니다.")
    tpl = await template_of_row(lookup, row, tpl_id, uid)
    if not tpl:
        raise NotFoundError("템플릿을 찾을 수 없습니다.")
    try:
        ops = await template_ops(lookup, row, tpl, uid, override=body.get("override") is True)
    except TemplateTooLarge:
        raise PayloadTooLargeError(TOO_LARGE) from None
    changes = await apply_as_user(ctx, uid, row.get("space_id"), ops)
    return {"blockId": row["id"], "recordMap": await record_map_of(ctx.db, uid, changes)}
