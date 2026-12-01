"""데이터베이스 공유 규칙: 원본 shared/database/access.ts·propertyAccess.ts를 옮긴 순수 함수.

DB를 열지 않고 입력 dict를 바꾸지도 않는다(바뀐 결과는 새 dict로 돌려주고, 바꿀 것이 없으면 받은 객체 그대로).
옮기지 않은 것: 역할 상한(roleCaps, 에이전트용), 화면용 문구·옵션 목록, propertyAccessSource.
"""
from collections.abc import Sequence
from typing import Any

from app.records.permissions import max_role, role_at_least

DATABASE_BLOCK_TYPES = frozenset({"collection_view", "collection_view_page"})
UNTITLED = "제목 없음"
DEFAULT_TIME_ZONE = "Asia/Seoul"

# 속성 권한의 역할 순위(원본 propertyAccess.ts RANK). schema_only가 reader보다 낮다.
PROPERTY_RANK: dict[str, float] = {
    "none": 0, "schema_only": 0.5, "reader": 1, "comment_only": 2,
    "content_only_editor": 2.5, "read_and_write": 3, "editor": 4,
}

# 데이터베이스마다 접근 규칙을 둘 수 있는 속성의 최대 개수
MAX_RESTRICTED_PROPERTIES = 20

# 접근 규칙을 둘 수 없는 속성 종류(제목, ID, 생성·수정, 장소)
NON_RESTRICTABLE_TYPES = frozenset({
    "title", "created_by", "created_time", "last_edited_by", "last_edited_time",
    "auto_increment_id", "location", "place",
})


def _rank(role: Any) -> float:
    return PROPERTY_RANK.get(role, 0) if isinstance(role, str) else 0


def _dict(v: Any) -> dict:
    return v if isinstance(v, dict) else {}


# ------------------------------------------------------------------ 잠금·내용 편집 (access.ts)

def is_database_block(b: dict | None) -> bool:
    """원본 isDatabaseBlock."""
    return isinstance(b, dict) and str(b.get("type")) in DATABASE_BLOCK_TYPES


def is_database_locked(block: dict | None) -> bool:
    """원본 isDatabaseLocked: 데이터베이스 잠금(format.block_locked)이 켜져 있다."""
    return bool(_dict(_dict(block).get("format")).get("block_locked"))


def can_edit_database_content(role: str | None) -> bool:
    """원본 canEditDatabaseContent: 행을 추가·편집·삭제할 수 있다(내용 편집 가능 이상, 잠금은 상관없다)."""
    return role == "content_only_editor" or role_at_least(role, "read_and_write")


# ------------------------------------------------------------------ 만들기 권한 (access.ts)

def create_permission_of(db_block: dict | None, user_id: str | None, space_member: bool) -> dict | None:
    """원본 createPermissionOf: user_id가 페이지를 만들 수 있게 해 주는 권한 항목(본인 항목 또는 워크스페이스 항목)."""
    if not isinstance(db_block, dict) or not user_id:
        return None
    perms = db_block.get("permissions")
    for p in perms if isinstance(perms, list) else []:
        if not isinstance(p, dict) or p.get("can_create_pages_in_collection") is not True:
            continue
        if (p.get("type") == "user_permission" and p.get("user_id") == user_id) or (
            p.get("type") == "space_permission" and space_member
        ):
            return p
    return None


# ------------------------------------------------------------------ 페이지 단위 접근 규칙 (access.ts)

def page_access_rules_of(c: dict | None) -> list[dict]:
    """원본 pageAccessRulesOf: permission_rules 중 property·role이 문자열이고 property가 schema에 있는 것."""
    c = _dict(c)
    rules = c.get("permission_rules")
    if not isinstance(rules, list):
        return []
    schema = _dict(c.get("schema"))
    return [
        r for r in rules
        if isinstance(r, dict) and isinstance(r.get("property"), str) and isinstance(r.get("role"), str)
        and bool(schema.get(r["property"]))
    ]


def row_people(row: dict, prop: dict | None, prop_id: str) -> list[str]:
    """원본 rowPeople: 사람 속성 안의 사용자 id(person 값, created_by, last_edited_by)."""
    if not prop:
        return []
    kind = prop.get("type")
    if kind == "created_by":
        return [row["created_by_id"]] if row.get("created_by_id") else []
    if kind == "last_edited_by":
        return [row["last_edited_by_id"]] if row.get("last_edited_by_id") else []
    if kind != "person":
        return []
    value = _dict(row.get("properties")).get(prop_id)
    out: list[str] = []
    for d in value if isinstance(value, list) else []:
        anns = d[1] if isinstance(d, list) and len(d) > 1 and isinstance(d[1], list) else []
        for a in anns:
            if isinstance(a, list) and len(a) > 1 and a[0] == "u" and isinstance(a[1], str):
                out.append(a[1])
    return out


def row_rule_role(row: dict, collection: dict, user_id: str) -> str:
    """원본 rowRuleRole: collection의 페이지 단위 규칙이 user_id에게 row에서 주는 가장 높은 역할(없으면 none)."""
    role = "none"
    schema = _dict(collection.get("schema"))
    for rule in page_access_rules_of(collection):
        if user_id in row_people(row, schema.get(rule["property"]), rule["property"]):
            role = max_role(role, rule["role"])
    return role


# ------------------------------------------------------------------ 속성 권한 (propertyAccess.ts)

def _property_permissions_of(prop: dict | None) -> dict | None:
    """원본 propertyPermissionsOf."""
    v = _dict(prop).get("property_permissions")
    if not isinstance(v, dict) or not isinstance(v.get("default_access"), str):
        return None
    return v


def _overrides_of(rules: dict | None) -> list[dict]:
    o = (rules or {}).get("overrides")
    return [x for x in o if isinstance(x, dict)] if isinstance(o, list) else []


def has_property_rule(prop: dict | None) -> bool:
    """원본 hasPropertyRule: 누군가의 접근을 바꾸는 규칙이 있다(기본값이 inherit가 아니거나 예외가 있다)."""
    p = _property_permissions_of(prop)
    return p is not None and (p["default_access"] != "inherit" or len(_overrides_of(p)) > 0)


def restricted_property_ids(schema: dict | None) -> list[str]:
    """원본 restrictedPropertyIds."""
    return [pid for pid, p in _dict(schema).items() if has_property_rule(p)]


def can_restrict_property(prop: dict | None, prop_id: str, subitem_ids: Sequence[str] = ()) -> bool:
    """원본 canRestrictProperty: 이 속성에 접근 규칙을 둘 수 있나(제목·ID·생성/수정·장소와 하위 항목 관계 쌍은 안 된다)."""
    if not prop or prop_id == "title":
        return False
    if prop.get("type") in NON_RESTRICTABLE_TYPES:
        return False
    return prop_id not in subitem_ids


def group_ids_of(space: dict | None, user_id: str | None) -> list[str]:
    """원본 groupIdsOf: user_id가 속한 워크스페이스 그룹 id들(space.settings.groups)."""
    if not isinstance(space, dict) or not user_id:
        return []
    groups = _dict(space.get("settings")).get("groups")
    out: list[str] = []
    for g in groups if isinstance(groups, list) else []:
        if isinstance(g, dict) and g.get("id") and user_id in (g.get("member_ids") or []):
            out.append(g["id"])
    return out


def _inherit_role(role: str | None) -> str:
    if not role or role == "none":
        return "none"
    if role in ("editor", "owner", "membership_admin"):
        return "editor"
    if role in ("read_and_write", "content_only_editor", "comment_only", "reader"):
        return role
    return "none"


def property_role_for(
    prop: dict | None,
    *,
    user_id: str | None,
    database_role: str,
    row_role: str | None = None,
    group_ids: Sequence[str] = (),
    row: dict | None = None,
    schema: dict | None = None,
) -> str:
    """원본 propertyRoleFor/ownPropertyRole: 속성(row가 있으면 그 행의 값)에 대한 사람의 역할. 역할 상한은 옮기지 않았다.

    데이터베이스 전체 권한(editor)이면 항상 editor. 아니면 가장 높은 예외(사람·그룹, 행에서는 사람 속성·만든 사람)가
    이기고, 예외가 없으면 기본값("데이터베이스 권한 따르기" = 데이터베이스/행에서의 역할)이다.
    """
    base = (row_role if row_role is not None else database_role) if row is not None else database_role
    if role_at_least(str(database_role), "editor"):
        return "editor"
    if not user_id or (database_role == "none" and base == "none"):
        return "none"
    rules = _property_permissions_of(prop)
    if rules is None or not has_property_rule(prop):
        return _inherit_role(str(base))
    fallback = _inherit_role(str(base)) if rules["default_access"] == "inherit" else rules["default_access"]
    best: str | None = None
    groups = set(group_ids)
    overrides = _overrides_of(rules)
    for o in overrides:
        hit = (o.get("type") == "user_permission" and o.get("user_id") == user_id) or (
            o.get("type") == "group_permission" and o.get("group_id") and o.get("group_id") in groups
        )
        if hit and (best is None or _rank(o.get("role")) > _rank(best)):
            best = o.get("role")
    static = best if best is not None else fallback
    if row is None or static == "none":
        return static
    # 사람 속성·만든 사람 예외(속성이 보이는 사람에게만 적용)
    dyn: str | None = None
    for o in overrides:
        info = o.get("property_info")
        if o.get("type") != "collection_property_permission" or not isinstance(info, dict):
            continue
        pid = info.get("property_id")
        if info.get("type") == "created_by":
            people = [row["created_by_id"]] if row.get("created_by_id") else []
        else:
            people = row_people(row, _dict(schema).get(pid) or {"name": "", "type": "person"}, pid)
        if user_id in people and (dyn is None or _rank(o.get("role")) > _rank(dyn)):
            dyn = o.get("role")
    return dyn if dyn is not None and _rank(dyn) > _rank(static) else static


def is_empty_property_value(v: Any) -> bool:
    """원본 isEmptyPropertyValue: 아무것도 담지 않은 저장값([] / [[""]])."""
    if v is None:
        return True
    if not isinstance(v, list):
        return False
    return all(isinstance(d, list) and not (d[0] if d else None) and not (len(d) > 1 and isinstance(d[1], list) and d[1]) for d in v)


def can_see_property(r: str) -> bool:
    """원본 canSeeProperty: 속성(열)이 보인다."""
    return r != "none"


def can_see_property_values(r: str) -> bool:
    """원본 canSeePropertyValues: 값이 보인다."""
    return _rank(r) >= _rank("reader")


def can_edit_property_values(r: str) -> bool:
    """원본 canEditPropertyValues: 값을 바꿀 수 있다(페이지 편집 권한도 따로 필요하다)."""
    return r in ("editor", "read_and_write", "content_only_editor")


def can_edit_property_settings(r: str) -> bool:
    """원본 canEditPropertySettings: 속성 설정(이름·종류·옵션)을 바꿀 수 있다."""
    return r in ("editor", "read_and_write")


def schema_with_deleted(schema: dict | None, deleted: Any) -> dict:
    """원본 schemaWithDeleted: 살아 있는 스키마에 삭제된 속성(규칙 포함)을 더한 것. 더할 것이 없으면 받은 schema 그대로."""
    base = schema if schema is not None else {}
    if not deleted or not isinstance(deleted, dict):
        return base
    out: dict | None = None
    for pid, p in deleted.items():
        if not p or not isinstance(p, dict) or base.get(pid):
            continue
        if out is None:
            out = dict(base)
        out[pid] = p
    return out if out is not None else base


def redact_row_properties(
    row: dict,
    schema: dict,
    *,
    user_id: str | None,
    database_role: str,
    row_role: str | None = None,
    group_ids: Sequence[str] = (),
    deleted: Any = None,
    orphans: bool = False,
) -> dict:
    """원본 redactRowProperties: 볼 수 없는 속성의 값을 뺀 행. 가릴 것이 없으면 받은 row 그대로, 있으면 properties만 바꾼 사본.

    deleted(collection.deleted_schema)의 속성도 규칙대로 가린다. orphans면 어느 스키마에도 없는 속성의 값을 버린다.
    """
    props = row.get("properties")
    if not isinstance(props, dict):
        return row
    allp = schema_with_deleted(schema, deleted)
    out: dict | None = None
    for pid in restricted_property_ids(allp):
        if pid not in props:
            continue
        role = property_role_for(
            allp[pid], user_id=user_id, database_role=database_role, row_role=row_role,
            group_ids=group_ids, row=row, schema=allp,
        )
        if can_see_property_values(role):
            continue
        if out is None:
            out = dict(props)
        out.pop(pid, None)
    # 완전히 지워진 제한 속성은 값만 행에 남아 가릴 규칙이 없다
    if orphans:
        for pid in props:
            if pid == "title" or allp.get(pid):
                continue
            if out is None:
                out = dict(props)
            out.pop(pid, None)
    return {**row, "properties": out} if out is not None else row


def redact_schema(
    schema: dict,
    *,
    user_id: str | None,
    database_role: str,
    group_ids: Sequence[str] = (),
) -> dict:
    """원본 redactSchema: "접근 없음"인 속성을 뺀 스키마. 가릴 것이 없으면 같은 객체."""
    out: dict | None = None
    for pid in restricted_property_ids(schema):
        role = property_role_for(
            schema[pid], user_id=user_id, database_role=database_role, group_ids=group_ids, row=None,
        )
        if can_see_property(role):
            continue
        if out is None:
            out = dict(schema)
        out.pop(pid, None)
    return out if out is not None else schema
