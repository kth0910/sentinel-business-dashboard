"""속성 권한으로 보내는 레코드 가리기: 원본 server/propaccess.ts를 옮긴 것.

볼 수 없는 속성의 값은 데이터베이스 행에서, "접근 없음" 속성은 collection 스키마에서 빼고 보낸다(레코드 맵·실시간 방송).
삭제된 속성(collection.deleted_schema)도 규칙을 그대로 지닌다. 완전히 지워진 속성의 값(고아 값)은 아예 보내지 않는다.
쓰기 검사는 guard가 따로 한다. 받은 dict는 바꾸지 않고, 바뀌면 사본을 돌려준다(Lookup 캐시는 요청 안에서 공유된다).
계산 결과 기억은 모두 `lookup.memo`(한 요청 안에서만 산다)에 둔다.
"""
from typing import Any

from app.databases.access import collection_role
from app.databases.rules import (
    can_edit_property_values,
    can_see_property_values,
    group_ids_of,
    property_role_for,
    redact_row_properties,
    redact_schema,
    restricted_property_ids,
    schema_with_deleted,
)
from app.records.permissions import Lookup, effective_role, role_at_least


def deleted_schema_of(c: dict | None) -> dict | None:
    """collection.deleted_schema(삭제된 속성, 복원 가능)."""
    d = c.get("deleted_schema") if isinstance(c, dict) else None
    return d if isinstance(d, dict) else None


def _schema_of(c: dict) -> dict:
    s = c.get("schema")
    return s if isinstance(s, dict) else {}


async def _role_on(lookup: Lookup, block_id: Any, user_id: str | None) -> str:
    """블록에 대한 역할(한 요청 안에서 기억)."""
    if not isinstance(block_id, str) or not block_id:
        return "none"
    key = ("blockrole", block_id, user_id)
    if key not in lookup.memo:
        lookup.memo[key] = await effective_role(lookup, block_id, user_id)
    return lookup.memo[key]


def _schema_info(lookup: Lookup, col: dict) -> tuple[dict, bool, set[str]]:
    """(스키마+삭제된 속성, 규칙 있는 속성이 있나, 알려진 속성 ID들). collection마다 한 번만 계산한다."""
    key = ("propinfo", col.get("id"))
    if key not in lookup.memo:
        allp = schema_with_deleted(_schema_of(col), deleted_schema_of(col))
        lookup.memo[key] = (allp, bool(restricted_property_ids(allp)), set(allp))
    return lookup.memo[key]


async def _group_ids(lookup: Lookup, space_id: Any, user_id: str | None) -> list[str]:
    return group_ids_of(await lookup.space(space_id), user_id)


async def redact_database_record(lookup: Lookup, table: str, rec: dict, user_id: str | None, role: str | None = None) -> dict:
    """`user_id`가 볼 수 있는 모양의 레코드(`role` = 호출자가 아는 그 사람의 역할). 바뀌면 사본, 아니면 같은 객체."""
    if table == "block":
        props = rec.get("properties")
        if rec.get("parent_table") != "collection" or not isinstance(props, dict):
            return rec
        col = await lookup.collection(rec.get("parent_id"))
        if not col:
            return rec
        _, restricted, known = _schema_info(lookup, col)
        if not restricted:
            if all(k == "title" or k in known for k in props):
                return rec
            return {**rec, "properties": {k: v for k, v in props.items() if k == "title" or k in known}}
        return redact_row_properties(
            rec, _schema_of(col),
            user_id=user_id,
            database_role=await _role_on(lookup, col.get("parent_id"), user_id),
            row_role=role if role is not None else await _role_on(lookup, rec.get("id"), user_id),
            group_ids=await _group_ids(lookup, col.get("space_id") or rec.get("space_id"), user_id),
            deleted=deleted_schema_of(col), orphans=True,
        )
    if table == "collection":
        schema = _schema_of(rec)
        deleted = deleted_schema_of(rec)
        if not restricted_property_ids(schema) and not restricted_property_ids(deleted):
            return rec
        db_role = role if role is not None else await collection_role(lookup, rec, user_id)
        gids = await _group_ids(lookup, rec.get("space_id"), user_id)
        new_schema = redact_schema(schema, user_id=user_id, database_role=db_role, group_ids=gids)
        # "접근 없음"인 삭제된 속성은 "삭제된 속성"에도 보이지 않는다(이름과 규칙 모두)
        new_deleted = redact_schema(deleted, user_id=user_id, database_role=db_role, group_ids=gids) if deleted else deleted
        if new_schema is schema and new_deleted is deleted:
            return rec
        out = {**rec, "schema": new_schema}
        if new_deleted is not deleted:
            out["deleted_schema"] = new_deleted
        return out
    return rec


async def row_value_role(
    lookup: Lookup, row: dict, prop_id: str, user_id: str | None, *,
    database_role: str | None = None, row_role: str | None = None,
) -> str:
    """행 `row`의 `prop_id` 값에 대한 사람의 속성 역할(살아 있거나 삭제된 속성, 그 규칙대로).
    두 스키마 어디에도 없는 속성은 전체 권한자에게만 "editor"다."""
    if row.get("parent_table") != "collection":
        return "editor"
    col = await lookup.collection(row.get("parent_id"))
    if not col:
        return "none"
    allp, _, _ = _schema_info(lookup, col)
    db_role = database_role if database_role is not None else await _role_on(lookup, col.get("parent_id"), user_id)
    if not allp.get(prop_id):
        return "editor" if role_at_least(db_role, "editor") else "none"
    return property_role_for(
        allp[prop_id], user_id=user_id, database_role=db_role,
        row_role=row_role if row_role is not None else await _role_on(lookup, row.get("id"), user_id),
        group_ids=await _group_ids(lookup, col.get("space_id") or row.get("space_id"), user_id), row=row, schema=allp,
    )


async def can_see_row_value(lookup: Lookup, row: dict, prop_id: str, user_id: str | None) -> bool:
    return can_see_property_values(await row_value_role(lookup, row, prop_id, user_id))


async def writable_copy_values(lookup: Lookup, source: dict, props: dict | None, user_id: str) -> dict | None:
    """행 `source`의 복사본(행·페이지 복제, 템플릿 복제)에 이 사람이 써 넣을 수 있는 값: 원본에서 볼 수 없었거나
    새 페이지에서 편집할 수 없는 규칙 있는 속성의 값은 뺀다. 빼는 것이 없으면 받은 props 그대로."""
    if not props or source.get("parent_table") != "collection":
        return props
    col = await lookup.collection(source.get("parent_id"))
    if not col:
        return props
    allp, _, _ = _schema_info(lookup, col)
    ids = [pid for pid in restricted_property_ids(allp) if pid in props]
    if not ids:
        return props
    db_role = await _role_on(lookup, col.get("parent_id"), user_id)
    if role_at_least(db_role, "editor"):
        return props
    gids = await _group_ids(lookup, col.get("space_id") or source.get("space_id"), user_id)
    source_role = await _role_on(lookup, source.get("id"), user_id)
    copy = {**source, "properties": props, "created_by_id": user_id}
    out: dict | None = None
    for pid in ids:
        seen = can_see_property_values(property_role_for(
            allp[pid], user_id=user_id, database_role=db_role, row_role=source_role, group_ids=gids, row=source, schema=allp))
        editable = can_edit_property_values(property_role_for(
            allp[pid], user_id=user_id, database_role=db_role, row_role="editor", group_ids=gids, row=copy, schema=allp))
        if seen and editable:
            continue
        if out is None:
            out = dict(props)
        out.pop(pid, None)
    return out if out is not None else props


async def property_thread_visible(lookup: Lookup, d: dict | None, user_id: str | None) -> bool:
    """속성 값에 달린 댓글 토론(discussion.property_id)은 그 값을 볼 수 있는 사람에게만 보인다."""
    pid = d.get("property_id") if isinstance(d, dict) else None
    if not isinstance(pid, str) or not pid or not d.get("parent_id"):
        return True
    row = await lookup.block(d.get("parent_id"))
    if not row or row.get("parent_table") != "collection":
        return True
    return await can_see_row_value(lookup, row, pid, user_id)
