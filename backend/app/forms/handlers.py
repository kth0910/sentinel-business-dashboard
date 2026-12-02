"""양식 RPC: 원본 api/modules/forms.ts의 getPublicForm·submitFormResponse·emailFormResponse.

원본과 다른 점:
- 로그인한 사람만 응답한다. "웹의 누구나"(permission "public") 양식도 로그인을 요구한다(그 밖의 공개 양식 규칙 —
  익명 응답, 사람·관계 질문 숨김 — 은 그대로). 로그인하지 않았으면 상태 `login`.
- 응답 사본 메일(emailFormResponse)은 메일 연동 전이라 한국어 오류로 거절한다.
- 응답을 쓰는 사람은 원본처럼 "응답자가 데이터베이스를 편집할 수 있으면 응답자, 아니면 양식 주인·데이터베이스를
  만든 사람·워크스페이스를 만든 사람·멤버" 순이다. 원본의 canWriteNewRow 대신 transaction guard가 받아 주는
  첫 사람으로 쓴다(제한된 속성을 쓸 수 없는 사람이면 다음 후보). 요청 횟수 제한·감사 기록은 옮기지 않았다.
- guard가 새 블록의 만든 사람을 쓰는 사람으로 정하므로, 응답자가 데이터베이스를 편집할 수 없어 양식 주인 등이 대신
  쓰면 응답 행의 "만든 사람"은 응답자가 아니라 대신 쓴 사람이다(원본은 응답자).
"""
import logging
from typing import Any

from app.databases.common import require_user
from app.databases.templates import template_of_row, template_ops
from app.forms.config import (
    PUBLIC_UNSUPPORTED_TYPES, encode_answer, form_config_of, question_name, questions_of, supports_question,
    validate_answer, visible_question_ids,
)
from app.records.apply import TransactionError, apply_transactions
from app.records.permissions import Lookup, effective_role, is_space_member, role_at_least
from app.records.recordmap import RecordMapBuilder, UserVisibility
from app.records.richtext import to_plain_text
from app.records.store import children_of, new_id, now_ms
from app.rpc.errors import NotFoundError, PermissionDenied, RpcError, UnauthorizedError, ValidationError
from app.rpc.registry import RpcContext, rpc

logger = logging.getLogger(__name__)

CLOSED = "이 양식은 닫혔거나 더 이상 쓸 수 없습니다."
MAX_ACTOR_TRIES = 10


async def _load(lookup: Lookup, view_id: Any) -> dict | None:
    view = await lookup.get("collection_view", view_id) if isinstance(view_id, str) and view_id else None
    if not view or view.get("alive") is False or view.get("type") != "form":
        return None
    block = await lookup.block(view.get("parent_id"))
    if not block or block.get("alive") is False or view["id"] not in (block.get("view_ids") or []):
        return None
    # 양식은 자기 블록이 가진 데이터 소스에만 쓴다(보기·블록 서식의 포인터는 사용자가 바꿀 수 있다)
    vfmt = view.get("format") if isinstance(view.get("format"), dict) else {}
    bfmt = block.get("format") if isinstance(block.get("format"), dict) else {}
    vp = vfmt.get("collection_pointer") if isinstance(vfmt.get("collection_pointer"), dict) else {}
    bp = bfmt.get("collection_pointer") if isinstance(bfmt.get("collection_pointer"), dict) else {}
    cid = vp.get("id") or block.get("collection_id") or bp.get("id")
    col = await lookup.collection(cid) if isinstance(cid, str) else None
    if not col or col.get("alive") is False or col.get("parent_id") != block["id"]:
        return None
    form = form_config_of(vfmt)
    if not form:
        return None
    return {"view": view, "block": block, "collection": col, "space": await lookup.space(col.get("space_id")), "form": form}


async def _can_edit(lookup: Lookup, form: dict, uid: str | None) -> bool:
    if not uid:
        return False
    return role_at_least(await effective_role(lookup, form["collection"]["parent_id"], uid), "read_and_write") \
        and role_at_least(await effective_role(lookup, form["block"]["id"], uid), "read_and_write")


async def _access(lookup: Lookup, f: dict, uid: str | None, preview: bool) -> str:
    if preview and await _can_edit(lookup, f, uid):
        return "ok"
    perm = f["form"].get("permission") or "space"
    if perm == "closed":
        return "closed"
    if not uid:
        return "login"  # 로그인한 사람만(원본은 공개 양식이면 누구나)
    if perm == "public":
        return "denied" if (f["space"] or {}).get("disable_public_access") else "ok"
    return "ok" if is_space_member(f["space"], uid) or await _can_edit(lookup, f, uid) else "denied"


async def _is_public(lookup: Lookup, f: dict, uid: str | None, preview: bool) -> bool:
    return (f["form"].get("permission") or "space") == "public" and not (preview and await _can_edit(lookup, f, uid))


def _user_name(u: dict | None) -> str:
    u = u or {}
    return u.get("name") or " ".join(x for x in (u.get("given_name"), u.get("family_name")) if x) or "알 수 없음"


def _public_question(f: dict, q: dict, is_public: bool) -> dict | None:
    c = q["config"]
    p = (f["collection"].get("schema") or {}).get(c.get("propertyId"))
    if not supports_question(p) or (is_public and p.get("type") in PUBLIC_UNSUPPORTED_TYPES):
        return None
    t = p["type"]
    return {
        "id": q["id"], "propertyId": c.get("propertyId"), "type": t, "name": question_name(q, f["collection"].get("schema") or {}),
        "description": (c.get("description") or "") if c.get("hasDescription") else "",
        "required": bool(c.get("isRequired")), "longAnswer": bool(c.get("isLongAnswer")),
        "displayMode": c.get("displayMode") or ("list" if t in ("select", "multi_select") else None),
        "checkboxLabel": c.get("checkboxLabel") or "", "maxSelection": c.get("maxSelection"),
        "condition": c.get("condition"),
        "options": [{"id": o.get("id"), "value": o.get("value"), "color": o.get("color")}
                    for o in p.get("options") or [] if isinstance(o, dict)],
        "numberFormat": p.get("number_format"),
        "relationCollectionId": p.get("collection_id") if t == "relation" else None,
        "relationLimit": p.get("limit") if t == "relation" else None,
    }


@rpc("getPublicForm")
async def get_public_form(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """응답자 화면의 양식: {status, form?} — status ok·closed·login·denied·notfound."""
    uid = ctx.user_id
    lookup = Lookup(ctx.db)
    f = await _load(lookup, body.get("viewId"))
    if not f:
        return {"status": "notfound"}
    preview = bool(body.get("preview"))
    st = await _access(lookup, f, uid, preview)
    space_name = (f["space"] or {}).get("name") or "이 워크스페이스"
    if st != "ok":
        return {"status": st, "spaceName": space_name}
    is_public = await _is_public(lookup, f, uid, preview)
    anonymous = is_public or bool(f["form"].get("anonymous")) or not uid
    me = await lookup.get("lit_user", uid) if uid else None
    # 사람 질문은 워크스페이스 멤버 목록이, 관계 질문은 관계 행이 필요하다(공개 양식 제외)
    members: list[dict] = []
    if not is_public and f["space"]:
        vis = UserVisibility(lookup, uid)
        for p in f["space"].get("permissions") or []:
            if not isinstance(p, dict) or not p.get("user_id") or p.get("role") == "none":
                continue
            u = await lookup.get("lit_user", p["user_id"])
            if u:
                m = {"id": u["id"], "name": _user_name(u)}
                # 메일 주소는 같은 워크스페이스 멤버에게만
                if u.get("email") and await vis.can_see_email(u["id"]):
                    m["email"] = u["email"]
                members.append(m)
    questions = [x for x in (_public_question(f, q, is_public) for q in questions_of(f["form"])) if x]
    relation_rows: dict[str, list[dict]] = {}
    for q in questions:
        rcid = q.get("relationCollectionId")
        if q["type"] != "relation" or not isinstance(rcid, str) or rcid in relation_rows:
            continue
        target = await lookup.collection(rcid)
        if not target or not uid or await effective_role(lookup, target.get("parent_id"), uid) == "none":
            continue
        rows = [b for b in await children_of(ctx.db, "block", target["id"])
                if b.get("parent_table") == "collection" and b.get("alive") and not b.get("is_template")]
        relation_rows[rcid] = [{"id": b["id"], "title": to_plain_text((b.get("properties") or {}).get("title")) or "제목 없음"}
                               for b in rows[:500]]
    form = f["form"]
    return {
        "status": "ok", "spaceName": space_name,
        "form": {
            "viewId": f["view"]["id"], "blockId": f["block"]["id"], "collectionId": f["collection"]["id"],
            "spaceId": f["collection"].get("space_id"), "title": form.get("title") or "",
            "description": form.get("description") or "", "icon": form.get("icon"), "cover": form.get("cover"),
            "permission": form.get("permission") or "space", "anonymous": anonymous,
            "submitAs": None if anonymous or not me else {"id": me["id"], "name": _user_name(me), "photo": me.get("profile_photo")},
            "submitScreen": form.get("submitScreen") if isinstance(form.get("submitScreen"), dict) else {},
            "questions": questions, "members": members, "relationRows": relation_rows,
        },
        "recordMap": RecordMapBuilder(lookup, uid).map,
    }


@rpc("emailFormResponse")
async def email_form_response(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    # 메일 발송은 하이웍스 메일 연동 때 구현한다
    raise ValidationError("응답 사본 메일은 아직 보낼 수 없습니다.")


@rpc("submitFormResponse")
async def submit_form_response(ctx: RpcContext, body: dict[str, Any]) -> dict[str, Any]:
    """응답 행 만들기: {answers: {질문 ID: 값}} → {pageId, canView} 또는 {errors: {질문 ID: 문구}}."""
    lookup = Lookup(ctx.db)
    f = await _load(lookup, body.get("viewId"))
    if not f:
        raise NotFoundError(CLOSED)
    uid = ctx.user_id
    preview = bool(body.get("preview"))
    st = await _access(lookup, f, uid, preview)
    if st == "closed":
        raise PermissionDenied(CLOSED)
    if st == "login":
        raise UnauthorizedError("로그인한 뒤 제출하세요.")
    if st != "ok":
        raise PermissionDenied("이 양식에 응답할 수 없습니다.")
    uid = require_user(ctx)
    is_public = await _is_public(lookup, f, uid, preview)
    anonymous = is_public or bool(f["form"].get("anonymous"))
    col, space = f["collection"], f["space"] or {}
    schema = col.get("schema") or {}
    answers = body.get("answers") if isinstance(body.get("answers"), dict) else {}
    questions = questions_of(f["form"])
    shown = visible_question_ids(questions, answers)
    errors: dict[str, str] = {}
    properties: dict[str, Any] = {}
    for q in questions:
        if q["id"] not in shown:
            continue  # 조건부로 숨은 질문은 검사·저장하지 않는다
        pid = q["config"].get("propertyId")
        p = schema.get(pid)
        if not supports_question(p) or (is_public and p.get("type") in PUBLIC_UNSUPPORTED_TYPES):
            continue
        v = answers.get(q["id"])
        err = validate_answer(q, p, v)
        if err:
            errors[q["id"]] = err
            continue
        if p["type"] in ("select", "multi_select") and v is not None:
            # 응답자는 있는 선택지만 고른다
            allowed = {o.get("value") for o in p.get("options") or [] if isinstance(o, dict)}
            v = [x for x in (map(str, v) if isinstance(v, list) else [str(v)]) if x in allowed]
        if p["type"] == "person" and isinstance(v, list):
            v = [str(x) for x in v if is_space_member(space, str(x))]
        enc = encode_answer(p, v, col.get("space_id"))
        if enc is not None:
            properties[pid] = enc
    if errors:
        return {"errors": errors}
    respondent = None if anonymous else uid
    candidates: list[str] = []
    for c in [respondent, f["form"].get("ownerId"), f["block"].get("created_by_id"), space.get("created_by_id"),
              *[p.get("user_id") for p in space.get("permissions") or [] if isinstance(p, dict)]]:
        if len(candidates) >= MAX_ACTOR_TRIES:
            break
        if isinstance(c, str) and c and c not in candidates and await _can_edit(lookup, f, c):
            candidates.append(c)
    access = f["form"].get("submissionAccess")
    access = access if access in ("reader", "comment_only", "read_and_write", "editor") else "none"
    rid, now, space_id = new_id(), now_ms(), col.get("space_id")
    actor = None
    for cand in candidates:
        record: dict[str, Any] = {
            "id": rid, "type": "page", "properties": properties, "parent_id": col["id"], "parent_table": "collection",
            "space_id": space_id, "alive": True, "created_time": now, "created_by_id": respondent or cand,
            "created_by_table": "lit_user", "last_edited_time": now, "last_edited_by_id": respondent or cand,
            "last_edited_by_table": "lit_user", "format": {"form_response": {"form_view_id": f["view"]["id"], "anonymous": anonymous}},
        }
        if respondent and access != "none" and not await _can_edit(lookup, f, respondent):
            record["permissions"] = [{"type": "user_permission", "role": access, "user_id": respondent}]
        op = {"pointer": {"table": "block", "id": rid, "spaceId": space_id}, "path": [], "command": "set", "args": record}
        try:
            await apply_transactions(ctx.db, cand, [{"id": new_id(), "spaceId": space_id, "operations": [op]}], None)
        except TransactionError as e:
            logger.info("양식 응답 쓰기 거절 (actor=%s): %s", cand, e.message)
            continue
        actor = cand
        break
    if not actor:
        raise RpcError("요청을 처리하는 중 문제가 생겼습니다.")
    # 양식 설정 › 템플릿: 템플릿 내용과 값이 응답에 더해진다(답이 우선)
    tpl_id = f["form"].get("templateId")
    if isinstance(tpl_id, str) and tpl_id in (col.get("template_pages") or []):
        fresh = Lookup(ctx.db)
        row = await fresh.block(rid)
        tpl = await template_of_row(fresh, row, tpl_id, actor) if row else None
        if tpl:
            # 응답은 이미 저장됐다: 템플릿이 실패해도 응답자에게 오류를 돌려주지 않는다(다시 제출하면 응답이 겹친다)
            try:
                ops = await template_ops(fresh, row, tpl, actor)
                if ops:
                    await apply_transactions(ctx.db, actor, [{"id": new_id(), "spaceId": space_id, "operations": ops}], None)
            except Exception:  # noqa: BLE001
                await ctx.db.rollback()
                logger.exception("양식 응답에 템플릿을 적용하지 못했습니다 (view=%s)", f["view"]["id"])
    can_view = bool(respondent) and await effective_role(Lookup(ctx.db), rid, respondent) != "none"
    return {"pageId": rid, "canView": can_view}
