"""데이터베이스 쓰기 규칙(1): 원본 litpage-ref/apps/server/src/dbaccess.ts의 잠금·내용 편집·만들기 권한·페이지 단위
접근 규칙 변경 부분. guard.TxGuard가 기존 레코드 수정(_decide)과 행 추가(_parent_problem)에서 부른다.

  - 데이터베이스 잠금(format.block_locked): 보기·스키마·데이터베이스 블록 구조를 못 바꾼다(잠금 토글·공유·댓글 제외).
    행은 그대로 편집할 수 있고, "새 페이지"는 보기의 수동 순서(page_sort) 끝에 붙일 수 있다.
  - 내용 편집 가능(content_only_editor)과 "페이지도 만들 수 있음"(만들기 권한): 데이터베이스 블록은 못 고쳐도 행을 더한다.
    내용 편집자는 page_sort도 고친다.
  - 페이지 단위 접근 규칙(collection.permission_rules): 전체 권한(editor)만 바꾼다.

guard를 import하지 않는다(순환 방지): 형 표시는 TYPE_CHECKING, 값 비교는 자체 `_same`.
결정값: 사유 문자열은 거절, None은 허락, UNDECIDED는 의견 없음(guard가 기존 표 규칙을 계속 본다).
  - 속성 접근 규칙(schema[p].property_permissions)은 전체 권한(editor)만 바꾼다. 규칙 있는 속성의 값·설정은 규칙을 따른다
    (행 수정, 새로 만들거나 옮겨 들어온 행, 삭제된 속성).
  - 스키마 검사: ID 속성은 하나, 속성 500개, 검증 속성 하나, ID 접두어. 하위 항목은 순환·자기 부모·깊이 제한, 관계는 10,000개.
  - 옮기기(원본에 없는 검사): 데이터 소스의 부모 변경은 전체 권한만. 데이터베이스를 떠나는 행은 들어올 때 검사의 거울
    (규칙 있는 속성의 값, 행 단위 규칙으로 얻은 역할). 규칙·제한 속성이 있는 데이터베이스 블록은 전체 권한만 옮긴다.
옮기지 않은 것(다음 계획): 스프린트 자동화(format.sprint_settings.automated_by). 클라이언트 쓰기만 있어 원본의 enforced는 항상 참이다.
"""
import json
import re
from typing import TYPE_CHECKING, Any

from app.databases.access import has_create_permission
from app.databases.rules import (
    MAX_RESTRICTED_PROPERTIES,
    can_edit_database_content,
    can_edit_property_settings,
    can_edit_property_values,
    can_restrict_property,
    group_ids_of,
    has_property_rule,
    is_database_block,
    is_database_locked,
    is_empty_property_value,
    page_access_rules_of,
    property_role_for,
    restricted_property_ids,
    row_rule_role,
    schema_with_deleted,
)
from app.databases.subitems import (
    SUBITEM_MAX_DEPTH,
    child_ids_of,
    parent_id_of,
    relation_ids,
    subitem_config_of,
    subitem_link_problem,
)
from app.records.permissions import role_at_least
from app.records.store import children_of

if TYPE_CHECKING:
    from app.records.guard import TxGuard

MAX_PROPERTIES = 500
MAX_RELATED_PAGES = 10_000
ID_PREFIX = re.compile(r"^[A-Za-z][A-Za-z0-9-]{1,9}$")
NO_PROPERTY_ACCESS = "You don’t have access to edit this property"
SCHEMA_SIZE_LIMIT = 1_572_864
FULL_ACCESS_PROPERTY_MESSAGE = "Only people with full access to this database can change property access."

LOCKED_MESSAGE = "This database is locked. Unlock it to change its views and properties."
FULL_ACCESS_MOVE_MESSAGE = "Only people with full access to this database can move it"
LEAVE_RULE_MESSAGE = "Only people with full access to this database can move this page out of it"
LEAVE_VALUES_MESSAGE = "This page has properties you can’t edit, so it can’t be moved out of its database"

# "의견 없음"(원본의 undefined)
UNDECIDED: Any = object()

# 잠긴 데이터베이스 블록에서도 바꿀 수 있는 format 키(잠금 자체)
_LOCK_KEYS = frozenset({"block_locked", "block_locked_by"})
# 데이터베이스 블록에서 "구조"로 치지 않는 키(공유, 댓글, 기록)
_FREE_BLOCK_KEYS = frozenset({
    "permissions", "discussions", "last_edited_time", "last_edited_by_id", "last_edited_by_table", "parent_id",
    "parent_table", "moved",
})


def _same(a: Any, b: Any) -> bool:
    return json.dumps(a, sort_keys=True, separators=(",", ":")) == json.dumps(b, sort_keys=True, separators=(",", ":"))


def schema_size(schema: dict | None) -> int:
    """스키마를 압축 JSON으로 적었을 때의 UTF-8 바이트 수(원본 schemaSize)."""
    return len(json.dumps(schema or {}, ensure_ascii=False, separators=(",", ":")).encode("utf-8", "surrogatepass"))


def _d(v: Any) -> dict:
    return v if isinstance(v, dict) else {}


def _l(v: Any) -> list:
    return v if isinstance(v, list) else []


def _type_of(p: Any) -> Any:
    return p.get("type") if isinstance(p, dict) else None


def _format_changed_beyond_lock(before: Any, after: Any) -> bool:
    b = before if isinstance(before, dict) else {}
    a = after if isinstance(after, dict) else {}
    return any(k not in _LOCK_KEYS and not _same(b.get(k), a.get(k)) for k in {*b.keys(), *a.keys()})


def _only_appends_created_rows(g: "TxGuard", before: Any, after: Any) -> bool:
    prev = before if isinstance(before, list) else []
    nxt = after if isinstance(after, list) else []
    kept = [i for i in nxt if not (isinstance(i, str) and f"block:{i}" in g.created and i not in prev)]
    return len(kept) == len(prev) and all(i == prev[n] for n, i in enumerate(kept))


async def can_add_database_rows(g: "TxGuard", c: dict) -> bool:
    """새 행(또는 옮겨 들어오는 행): 이번 호출에서 만든 collection이거나, 내용 편집 가능 이상이거나, 호스트 블록에 만들기 권한."""
    if f"collection:{c.get('id')}" in g.created:
        return True
    if can_edit_database_content(await g.role(c.get("parent_id"))):
        return True
    return await has_create_permission(g.lookup, await g.get("block", c.get("parent_id")), g.user_id)


async def database_update_decision(g: "TxGuard", table: str, before: dict, after: dict, keys: set[str]) -> Any:
    """기존 collection·collection_view·데이터베이스 블록 수정에 대한 결정(모듈 설명 참고)."""
    if table == "collection":
        host = await g.get("block", before.get("parent_id"))
        # 페이지 단위 접근 규칙은 공유와 같다: 전체 권한만, 잠겨 있어도 된다
        if "permission_rules" in keys and not role_at_least(await g.role(before.get("parent_id")), "editor"):
            return "Only people with full access can change page-level access"
        # 데이터 소스를 다른 블록 아래로 옮기면 행 역할이 새 자리에서 상속된다(숨긴 값·규칙 변경 권한): 지금 데이터베이스의
        # 전체 권한만. 잠금 검사는 아래에서 그대로 한다
        moving = "parent_id" in keys or "parent_table" in keys
        if moving and not role_at_least(await g.role(before.get("parent_id")), "editor"):
            return FULL_ACCESS_MOVE_MESSAGE
        if "schema" in keys:
            problem = unique_id_schema_problem(before, after) or await property_schema_problem(g, before, after)
            if problem:
                return problem
        # 삭제된 속성도 접근 규칙을 지닌다: 규칙 변경은 전체 권한만
        if "deleted_schema" in keys:
            problem = await deleted_schema_problem(g, before, after)
            if problem:
                return problem
        sharing_only = all(k == "permission_rules" for k in keys)
        if not sharing_only and is_database_locked(host) and f"block:{(host or {}).get('id')}" not in g.created:
            return LOCKED_MESSAGE
        return UNDECIDED
    if table == "collection_view":
        host = await g.get("block", before.get("parent_id"))
        if all(k == "page_sort" for k in keys):
            # 손으로 정한 행 순서는 데이터 입력이다: 내용 편집자, 그리고 잠겨 있어도
            if can_edit_database_content(await g.role(before.get("parent_id"))):
                return None
            col = await g.get("collection", (host or {}).get("collection_id")) if host else None
            if col and await can_add_database_rows(g, col) and _only_appends_created_rows(
                g, before.get("page_sort"), after.get("page_sort"),
            ):
                return None
            return UNDECIDED
        if is_database_locked(host):
            return LOCKED_MESSAGE
        return UNDECIDED
    moving = "parent_id" in keys or "parent_table" in keys
    if table == "block" and before.get("parent_table") == "collection" and moving:
        # 부모가 바뀌면 이 데이터 소스를 떠난다(다른 블록·데이터 소스·공간 어디로든)
        problem = await leaving_row_problem(g, before)
        if problem:
            return problem
    # 타입과 상관없이 모든 블록 이동에 적용한다(type을 잠깐 page로 바꿨다 되돌리는 우회를 막는다). type을 바꾸는
    # 수정도, 규칙·제한 속성이 있는 데이터 소스를 호스트하면 같은 검사를 거친다
    if table == "block" and (moving or "type" in keys):
        problem = await database_block_move_problem(g, before)
        if problem:
            return problem
    if table == "block" and before.get("parent_table") == "collection" and "properties" in keys:
        problem = (
            await subitem_problem(g, before, after)
            or await relation_limit_problem(g, before, after)
            or await property_value_problem(g, before, after)
        )
        if problem:
            return problem
    if table == "block" and is_database_block(before) and is_database_locked(before):
        for k in keys:
            if k in _FREE_BLOCK_KEYS:
                continue
            if k == "format":
                if _format_changed_beyond_lock(before.get("format"), after.get("format")):
                    return LOCKED_MESSAGE
                continue
            if k == "alive":
                return "Unlock this database before moving it to Trash."
            return LOCKED_MESSAGE
    return UNDECIDED


# ------------------------------------------------------------------ 관계 상한

def _limit_message(row: dict) -> str:
    title = "".join(
        str(x[0]) if isinstance(x, list) and x else "" for x in _l(_d(row.get("properties")).get("title"))
    ) or "Untitled"
    return f"{title} has reached the 10,000 related-page limit"


async def relation_limit_problem(g: "TxGuard", before: dict, after: dict) -> str | None:
    """페이지·관계마다 연결 페이지는 10,000개까지."""
    col = await g.get("collection", before.get("parent_id"))
    props_a, props_b = _d(after.get("properties")), _d(before.get("properties"))
    for pid, p in _d(_d(col).get("schema")).items():
        if _type_of(p) != "relation":
            continue
        v = props_a.get(pid)
        if not isinstance(v, list) or _same(v, props_b.get(pid)):
            continue
        n = len(relation_ids(after, pid))  # 항목 수가 아니라 연결된 페이지("p" 주석) 수. 한 항목에 여럿 담아도 센다(원본보다 엄격)
        if n > MAX_RELATED_PAGES:
            return _limit_message(after)
    return None


# ------------------------------------------------------------------ 하위 항목

async def subitem_problem(g: "TxGuard", before: dict, after: dict) -> str | None:
    """하위 항목 무결성: 자기 자신을 부모·자식으로 삼기, 순환, 깊이 제한."""
    col = await g.get("collection", before.get("parent_id"))
    cfg = subitem_config_of(col)
    if not cfg:
        return None
    rid = after.get("id")
    # 자기 자신을 부모나 자식에 넣는 것은 곧바로 거절한다(원래 들어 있던 것은 그대로 둔다)
    if rid in relation_ids(after, cfg.inverse) or rid in relation_ids(after, cfg.property):
        if rid not in relation_ids(before, cfg.inverse) and rid not in relation_ids(before, cfg.property):
            return "An item cannot be its own parent or child."
    prev_parent = parent_id_of(before, cfg)
    next_parent = parent_id_of(after, cfg)
    prev_kids = set(child_ids_of(before, cfg))
    new_kids = [k for k in child_ids_of(after, cfg) if k not in prev_kids]
    if len(new_kids) > MAX_RELATED_PAGES:
        # 새 자식이 한도를 넘으면 어차피 거절이다: 행을 하나도 읽기 전에 관계 상한과 같은 문구로 거절한다
        return _limit_message(after)

    # 행은 한 번만 읽는다: 지나가는 부모 사슬과, 높이를 재는 하위 트리(깊이 제한까지만)
    rows: dict[str, dict | None] = {rid: after}
    seen_up: set[str] = set()
    seen_down: set[str] = set()

    async def load(i: str) -> dict | None:
        if i not in rows:
            rows[i] = await g.get("block", i)
        return rows[i]

    async def load_ancestors(start: str) -> None:
        cur: str | None = start
        for _ in range(SUBITEM_MAX_DEPTH + 3):
            if not cur or cur in seen_up:
                return
            seen_up.add(cur)
            cur = parent_id_of(await load(cur), cfg)

    async def load_subtree(start: str) -> None:
        # 한 단계의 행은 한 번에 읽는다(읽기 횟수는 단계 수에 비례하고 행 수에는 비례하지 않는다)
        level = [start]
        for _ in range(SUBITEM_MAX_DEPTH + 3):
            nxt: list[str] = []
            todo = [i for i in dict.fromkeys(level) if i not in seen_down]
            missing = [i for i in todo if i not in rows]
            if missing:
                rows.update(await g.get_many("block", missing))
            for i in todo:
                seen_down.add(i)
                nxt.extend(child_ids_of(rows.get(i), cfg))
            if not nxt:
                return
            level = nxt

    # 높이는 한 번만 계산해 기억한다(새 자식이 많아도 읽어 둔 트리에 비례). 깊이 제한을 넘는 높이는 같은 값으로 본다.
    cap = SUBITEM_MAX_DEPTH + 1
    heights: dict[str, int] = {}
    visiting: set[str] = set()

    def height_of(i: str) -> int:
        if i in heights:
            return heights[i]
        if i in visiting:
            return 0  # 순환은 끊는다
        visiting.add(i)
        h = 0
        for c in child_ids_of(rows.get(i), cfg):
            h = max(h, 1 + height_of(c))
            if h >= cap:
                h = cap
                break
        visiting.discard(i)
        heights[i] = h
        return h

    def parent_of(i: str) -> str | None:
        return parent_id_of(rows.get(i), cfg)

    if next_parent and next_parent != prev_parent:
        await load_ancestors(next_parent)
        await load_subtree(rid)
        problem = subitem_link_problem(rid, next_parent, lambda i: next_parent if i == rid else parent_of(i), height_of)
        if problem:
            return problem
    for k in new_kids:
        await load_ancestors(rid)
        await load_subtree(k)
        problem = subitem_link_problem(k, rid, lambda i, k=k: rid if i == k else parent_of(i), height_of)
        if problem:
            return problem
    return None


# ------------------------------------------------------------------ 데이터베이스 ID 속성

def unique_id_schema_problem(before: dict, after: dict) -> str | None:
    """ID 속성(auto_increment_id)·검증 속성 개수, 속성 개수 상한, ID 접두어."""
    bs, a_s = _d(before.get("schema")), _d(after.get("schema"))

    def count(s: dict, kind: str) -> int:
        return sum(1 for p in s.values() if _type_of(p) == kind)

    if count(a_s, "auto_increment_id") > 1 and count(a_s, "auto_increment_id") > count(bs, "auto_increment_id"):
        return "A database can have only one ID property"
    if len(a_s) > MAX_PROPERTIES and len(a_s) > len(bs):
        return "This database has reached its property limit. Delete one before adding another."
    if count(a_s, "verification") > 1 and count(a_s, "verification") > count(bs, "verification"):
        return "A database can have only one verification property."
    for pid, a in a_s.items():
        b = bs.get(pid)
        if not a or not b or _type_of(a) == _type_of(b):
            if (
                _type_of(a) == "auto_increment_id" and a.get("prefix")
                and a.get("prefix") != _d(b).get("prefix")
                and not ID_PREFIX.fullmatch(str(a["prefix"]))
            ):
                return "The prefix must begin with a letter, followed by up to 9 letters, numbers, or hyphens."
            continue
        if _type_of(b) == "auto_increment_id":
            return "The ID property cannot be changed to another property type"
        if _type_of(a) == "auto_increment_id":
            return "Other properties cannot be changed into an ID property"
    return None


# ------------------------------------------------------------------ 속성 접근 규칙

async def _groups_of(g: "TxGuard", space_id: Any) -> list[str]:
    return group_ids_of(await g.get("space", space_id) if space_id else None, g.user_id)


async def property_schema_problem(g: "TxGuard", before: dict, after: dict) -> str | None:
    """스키마 변경: 접근 규칙은 전체 권한(규칙을 걸 수 있는 속성, 20개 이내), 규칙 있는 속성의 설정은 "값·설정 편집 가능"."""
    bs, a_s = _d(before.get("schema")), _d(after.get("schema"))
    deleted = _d(before.get("deleted_schema"))
    db_role = await g.role(before.get("parent_id"))
    full = role_at_least(db_role, "editor")
    cfg = subitem_config_of(after)
    subitem_ids = [cfg.property, cfg.inverse] if cfg else []
    groups: list[str] | None = None
    for pid in {**bs, **a_s}:
        # 삭제된 속성 ID를 같은 ID로 다시 만들어 규칙을 벗는 것을 막는다(원본보다 엄격): 삭제된 항목이 이전 모습이다
        b, a = bs.get(pid) or deleted.get(pid), a_s.get(pid)
        if _same(bs.get(pid), a):
            continue
        if not _same(_d(b).get("property_permissions"), _d(a).get("property_permissions")):
            if not full:
                return FULL_ACCESS_PROPERTY_MESSAGE
            if a and has_property_rule(a) and not can_restrict_property(a, pid, subitem_ids):
                return "This property can’t have an access rule"
        if not full and b and has_property_rule(b):
            if groups is None:
                groups = await _groups_of(g, before.get("space_id"))
            role = property_role_for(b, user_id=g.user_id, database_role=db_role, group_ids=groups)
            if not can_edit_property_settings(role):
                return NO_PROPERTY_ACCESS
    count_a = sum(1 for p in a_s.values() if has_property_rule(p))
    if count_a > MAX_RESTRICTED_PROPERTIES and count_a > sum(1 for p in bs.values() if has_property_rule(p)):
        return "The property access rule limit has been reached"
    return None


async def property_value_problem(g: "TxGuard", before: dict, after: dict, entering: bool = False) -> str | None:
    """규칙 있는 속성의 행 값은 "값 편집 가능" 이상인 사람만 바꾼다(전체 권한자는 항상). 삭제된 속성도 규칙대로.
    before는 바뀌기 전 행(새로 만들거나 옮겨 들어온 행은 빈 행, entering)."""
    col = await g.get("collection", after.get("parent_id"))
    allp = schema_with_deleted(_d(col).get("schema"), _d(col).get("deleted_schema"))
    ids = restricted_property_ids(allp)
    if not col or not ids:
        return None
    # 이번 호출에서 만든 collection(복사본, 템플릿의 인라인 데이터베이스)은 만든 사람의 것이다
    if f"collection:{col.get('id')}" in g.created:
        return None
    db_role = await g.role(col.get("parent_id"))
    if role_at_least(db_role, "editor"):
        return None
    row_role = await g.role(after.get("id"))
    groups = await _groups_of(g, col.get("space_id"))
    props_a, props_b = _d(after.get("properties")), _d(before.get("properties"))
    for pid in ids:
        unchanged = is_empty_property_value(props_a.get(pid)) if entering else _same(props_b.get(pid), props_a.get(pid))
        if unchanged:
            continue
        # 바뀌기 전 행이 기준이다(새 페이지는 만들어지는 모양: "페이지 만든 사람" 예외는 만든 사람에게)
        role = property_role_for(
            allp[pid], user_id=g.user_id, database_role=db_role, row_role=row_role, group_ids=groups,
            row=after if entering else before, schema=allp,
        )
        if not can_edit_property_values(role):
            return NO_PROPERTY_ACCESS
    return None


async def deleted_schema_problem(g: "TxGuard", before: dict, after: dict) -> str | None:
    """deleted_schema 변경: 삭제된 속성의 규칙은 전체 권한만 바꾸고, 항목은 살아 있던 스키마에서만 온다(지우기는 허락)."""
    bd, ad, bs = _d(before.get("deleted_schema")), _d(after.get("deleted_schema")), _d(before.get("schema"))
    full = role_at_least(await g.role(before.get("parent_id")), "editor")
    groups: list[str] | None = None
    # 규칙 있는 삭제된 속성을 지우는 것도 살아 있는 속성을 지우는 것과 같다: 설정 편집 권한이 있어야 한다(원본보다 엄격). None·{}·False처럼 비어 있는 값으로 바꾸는 것도 지우기다(schema_with_deleted가 버린다)
    for pid, old in bd.items():
        if ad.get(pid) or not old or not has_property_rule(old) or full:
            continue
        if groups is None:
            groups = await _groups_of(g, before.get("space_id"))
        db_role = await g.role(before.get("parent_id"))
        if not can_edit_property_settings(property_role_for(old, user_id=g.user_id, database_role=db_role, group_ids=groups)):
            return NO_PROPERTY_ACCESS
    for pid, a in ad.items():
        if not a or _same(a, bd.get(pid)):
            continue
        origin = bd.get(pid) if bd.get(pid) is not None else bs.get(pid)
        if not origin:
            return "This property can’t be restored"
        if not _same(_d(origin).get("property_permissions"), _d(a).get("property_permissions")) and not full:
            return FULL_ACCESS_PROPERTY_MESSAGE
    return None


# ------------------------------------------------------------------ 데이터베이스를 떠나는 행, 데이터베이스 블록 옮기기

async def leaving_row_problem(g: "TxGuard", row: dict) -> str | None:
    """데이터 소스를 떠나는 행(`row`는 옮기기 전 모습): 들어올 때 검사(entering)의 거울. 데이터베이스 밖에서는 가리기와
    행 단위 규칙이 더는 적용되지 않으므로, 전체 권한이 아닌 사람은
      - 행 단위 규칙이 데이터베이스 역할보다 큰 역할을 주는 행을 꺼내지 못한다(규칙 대신 새 자리의 상속으로 더 큰 권한을
        얻는다. 규칙으로만 들어온 사람 포함, 원본보다 엄격)
      - 규칙 있는 속성(삭제된 속성 포함)에 편집할 수 없는 값이 있는 행을 꺼내지 못한다(편집할 수 있으면 볼 수도 있다).
    이번 호출에서 만든 데이터 소스는 만든 사람의 것이다."""
    col = await g.get("collection", row.get("parent_id"))
    if not col or f"collection:{col.get('id')}" in g.created:
        return None
    db_role = await g.role(col.get("parent_id"))
    if role_at_least(db_role, "editor"):
        return None
    if page_access_rules_of(col):
        rule = row_rule_role(row, col, g.user_id)
        if rule != "none" and not role_at_least(db_role, rule):
            return LEAVE_RULE_MESSAGE
    allp = schema_with_deleted(_d(col.get("schema")), _d(col.get("deleted_schema")))
    props = _d(row.get("properties"))
    filled = [pid for pid in restricted_property_ids(allp) if not is_empty_property_value(props.get(pid))]
    if not filled:
        return None
    row_role = await g.role(row.get("id"))
    groups = await _groups_of(g, col.get("space_id"))
    for pid in filled:
        role = property_role_for(
            allp[pid], user_id=g.user_id, database_role=db_role, row_role=row_role, group_ids=groups,
            row=row, schema=allp,
        )
        if not can_edit_property_values(role):
            return LEAVE_VALUES_MESSAGE
    return None


async def _hosted_collections(g: "TxGuard", block_id: str) -> list[dict]:
    """호출 안의 상태로 부모가 이 블록인 데이터 소스(저장된 것과 이번 호출에서 바뀐 것, 이번 호출에서 만든 것은 뺀다)."""
    ids = {c.get("id") for c in await children_of(g.lookup.db, "collection", block_id)}
    ids.update(ch.record.get("id") for ch in g.changed.values() if ch.table == "collection")
    out: list[dict] = []
    for cid in ids:
        if not isinstance(cid, str) or f"collection:{cid}" in g.created:
            continue
        c = await g.get("collection", cid)
        if c and c.get("parent_id") == block_id:
            out.append(c)
    return out


async def database_block_move_problem(g: "TxGuard", block: dict) -> str | None:
    """데이터베이스 블록 옮기기: 호스트하는 데이터 소스에 행 단위 규칙이나 접근이 제한된 속성이 있으면 전체 권한만
    (새 자리에서 상속으로 전체 권한을 얻어 숨긴 값·규칙 변경 권한을 얻지 못하게). 규칙 없는 데이터베이스는 지금처럼.
    조상 페이지를 옮기는 경우는 공유 계획에서 다룬다."""
    guarded = False
    for c in await _hosted_collections(g, block.get("id")):
        rules = c.get("permission_rules")
        allp = schema_with_deleted(_d(c.get("schema")), _d(c.get("deleted_schema")))
        if (isinstance(rules, list) and rules) or restricted_property_ids(allp):
            guarded = True
            break
    if guarded and not role_at_least(await g.role(block.get("id")), "editor"):
        return FULL_ACCESS_MOVE_MESSAGE
    return None


async def check_created_record(g: "TxGuard", table: str, rec: dict, moved: bool) -> str | None:
    """이번 호출에서 만들거나 옮겨 들어온 행: 규칙 있는 속성에는 쓸 수 있는 값만 담는다(빈 값은 통과).
    스프린트 자동화 정리(복사본이 남의 automated_by를 갖지 않게 하기)는 자동화 계획에서 옮긴다."""
    if table == "block" and rec.get("parent_table") == "collection":
        return await property_value_problem(g, {"properties": {}}, rec, entering=True)
    return None
