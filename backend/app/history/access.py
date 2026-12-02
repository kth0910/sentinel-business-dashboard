"""저장된 버전에서 사람이 보고 되돌려 쓸 수 있는 것: 원본 apps/server/src/versionAccess.ts를 옮긴 것.

버전은 페이지 블록과 데이터베이스(데이터 소스, 행 1,000개의 모든 속성 값, 보기)를 담으므로, 나갈 때는 오늘 페이지를
보낼 때처럼 가린다.
- 지금 열 수 없는 하위 페이지는 뺀다(지금 있으면 지금 역할로, 영구 삭제됐으면 버전 값으로 그 자리에서 판단).
- **원본보다 엄격**: 지금도 있는 일반 블록이 다른 곳으로 옮겨져 지금 읽을 수 없으면 그 블록도 뺀다.
- 데이터베이스: 지금 열 수 없는 행은 빼고(영구 삭제된 행은 버전 값과 오늘 데이터 소스 규칙으로 판단), 볼 수 없는 속성의
  값과 "접근 없음" 속성은 오늘 속성 규칙으로 가린다(완전히 지워진 속성은 버전의 규칙). 행 페이지 자신의 값도 같다.
복원은 복원하는 사람이 편집할 수 있는 값만 버전 값으로 돌린다(`restorable_properties`). 규칙은 늘 지금 것을 지킨다.
"""
from typing import Any

from app.databases.propaccess import deleted_schema_of, redact_database_record, row_value_role
from app.databases.rules import can_edit_property_values, group_ids_of, redact_row_properties, redact_schema, schema_with_deleted
from app.history.serialize import snapshot_blocks
from app.records.pages import PAGE_TYPES, page_id_of
from app.records.permissions import Lookup, effective_role

_MISSING = object()


async def role_of(lookup: Lookup, block_id: str, user_id: str | None) -> str:
    """지금 블록 역할(한 요청 안에서 기억, app.databases.propaccess와 같은 열쇠)."""
    key = ("blockrole", block_id, user_id)
    if key not in lookup.memo:
        lookup.memo[key] = await effective_role(lookup, block_id, user_id)
    return lookup.memo[key]


def _overlay(lookup: Lookup, records: list[tuple[str, dict]]) -> Lookup:
    """지금은 없는 버전 레코드를 그 자리에 둔 것처럼 판단하는 별도 Lookup(원래 캐시는 건드리지 않는다)."""
    out = Lookup(lookup.db)
    for table, rec in records:
        out.override(table, rec)
    return out


def _with_live_rules(schema: Any, live: dict | None) -> dict:
    """버전의 속성 스키마에 오늘 속성 규칙을 씌운다(완전히 지워진 속성은 버전의 규칙)."""
    now = schema_with_deleted((live or {}).get("schema") or {}, deleted_schema_of(live)) if live else {}
    out: dict = {}
    for pid, p in (schema or {}).items() if isinstance(schema, dict) else []:
        if not isinstance(p, dict):
            continue
        cur = now.get(pid)
        if not cur:
            out[pid] = p
            continue
        rest = {k: v for k, v in p.items() if k != "property_permissions"}
        rule = cur.get("property_permissions") if isinstance(cur, dict) else None
        out[pid] = {**rest, "property_permissions": rule} if rule else rest
    return out


async def _redact_database(lookup: Lookup, d: dict, page_id: str, user_id: str | None) -> dict | None:
    host = await lookup.block(d.get("blockId"))
    db_role = await role_of(lookup, host["id"] if host else page_id, user_id)
    if db_role == "none":
        return None
    col = d.get("collection") if isinstance(d.get("collection"), dict) else None
    if not d.get("owned") or not col:
        return {k: v for k, v in d.items() if k != "rows"}
    live = await lookup.collection(col.get("id"))
    space = await lookup.space(col.get("space_id") or (host or {}).get("space_id"))
    gids = group_ids_of(space, user_id)
    schema = _with_live_rules(col.get("schema"), live)
    deleted = _with_live_rules(deleted_schema_of(col), live)
    new_col = {**col, "schema": redact_schema(schema, user_id=user_id, database_role=db_role, group_ids=gids)}
    if deleted_schema_of(col):
        new_col["deleted_schema"] = redact_schema(deleted, user_id=user_id, database_role=db_role, group_ids=gids)
    rows_in = [r for r in d.get("rows") or [] if isinstance(r, dict) and isinstance(r.get("id"), str)]
    live_rows = await lookup.get_many("block", [r["id"] for r in rows_in])
    gone = [r for r in rows_in if live_rows.get(r["id"]) is None]
    overlay = None
    if gone:
        recs: list[tuple[str, dict]] = [("block", r) for r in gone]
        if live is None:
            recs.append(("collection", col))
        overlay = _overlay(lookup, recs)
    rows: list[dict] = []
    for r in rows_in:
        if live_rows.get(r["id"]) is not None:
            row_role = await role_of(lookup, r["id"], user_id)
        else:
            row_role = await effective_role(overlay, r["id"], user_id)
        if row_role == "none":
            continue
        rows.append(redact_row_properties(
            r, schema, user_id=user_id, database_role=db_role, row_role=row_role, group_ids=gids,
            deleted=deleted, orphans=True,
        ))
    return {**d, "collection": new_col, "rows": rows}


async def redact_version_data(lookup: Lookup, page_id: str, data: dict | None, user_id: str | None) -> dict:
    """버전 내용 `data`를 `user_id`가 볼 수 있는 모양으로(블록은 그 페이지에 속한 것만)."""
    data = data if isinstance(data, dict) else {}
    blocks = snapshot_blocks(page_id, data.get("blocks"))
    dropped = await unreadable_version_blocks(lookup, page_id, blocks, user_id)
    kept: list[dict] = []
    for b in blocks:
        if b["id"] in dropped:
            continue
        if b["id"] == page_id and b.get("parent_table") == "collection":
            # 데이터베이스 행 페이지: 자기 속성 값도 오늘 페이지처럼 가린다
            b = await redact_database_record(lookup, "block", b, user_id)
        kept.append(b)
    by_id = {b["id"] for b in blocks}
    out: list[dict] = []
    for b in kept:
        content = b.get("content")
        if isinstance(content, list) and any(c in by_id and c in dropped for c in content):
            b = {**b, "content": [c for c in content if c not in dropped]}
        out.append(b)
    result: dict = {**data, "blocks": out}
    if isinstance(data.get("databases"), dict):
        kept_ids = {b["id"] for b in out}
        dbs: dict = {}
        for key, d in data["databases"].items():
            if not isinstance(d, dict) or (d.get("blockId") not in kept_ids and d.get("blockId") != page_id):
                continue
            r = await _redact_database(lookup, d, page_id, user_id)
            if r is not None:
                dbs[key] = r
        result["databases"] = dbs
    return result


async def unreadable_version_blocks(lookup: Lookup, page_id: str, blocks: list[dict], user_id: str | None) -> set[str]:
    """버전 블록 중 지금 사람이 읽을 수 없는 것: 하위 페이지(원본), 다른 곳으로 옮겨져 읽을 수 없는 일반 블록(더 엄격)."""
    live = await lookup.get_many("block", [b["id"] for b in blocks])
    gone_pages = [b for b in blocks if live.get(b["id"]) is None and b.get("type") in PAGE_TYPES and b["id"] != page_id]
    overlay = None
    if gone_pages:
        overlay = _overlay(lookup, [("block", b) for b in blocks if live.get(b["id"]) is None])
    out: set[str] = set()
    for b in blocks:
        if b["id"] == page_id:
            continue
        cur = live.get(b["id"])
        if cur is None:
            if b.get("type") in PAGE_TYPES and await effective_role(overlay, b["id"], user_id) == "none":
                out.add(b["id"])
            continue
        if cur.get("type") not in PAGE_TYPES and await page_id_of(lookup, cur) == page_id:
            continue  # 아직 이 페이지 안의 블록: 페이지 역할을 따른다
        if await role_of(lookup, b["id"], user_id) == "none":
            out.add(b["id"])
    return out


async def restorable_properties(lookup: Lookup, live: dict, version: Any, user_id: str) -> dict:
    """원본 restorableProperties: 행 페이지 `live`에 복원이 써 넣을 속성 값. 편집할 수 있는 속성은 버전 값, 그 밖은
    오늘 값(볼 수 없거나 편집할 수 없는 제한 속성)."""
    version = version if isinstance(version, dict) else {}
    if live.get("parent_table") != "collection":
        return version
    live_props = live.get("properties") if isinstance(live.get("properties"), dict) else {}
    out: dict = {}
    for k in dict.fromkeys([*version, *live_props]):
        if k == "title" or can_edit_property_values(await row_value_role(lookup, live, k, user_id)):
            v = version.get(k, _MISSING)
        else:
            v = live_props.get(k, _MISSING)
        if v is not _MISSING:
            out[k] = v
    return out
