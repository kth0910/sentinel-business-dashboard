"""서버가 정하는 데이터베이스 행 값: 원본 litpage-ref/apps/server/src/rowdefaults.ts를 옮긴 것.

- 고유 ID: 새 행(또는 데이터베이스로 옮겨 온 행)은 속성마다 늘기만 하는 카운터에서 다음 번호를 받는다. 마지막 행을 지워도
  번호는 다시 쓰지 않는다. 카운터는 전역 쓰기 잠금(apply의 pg_advisory_xact_lock) 안에서 갱신하므로 동시에 만들어도 겹치지 않는다.
  클라이언트가 보낸 번호는 임시 값이고, 이미 번호가 있는 행의 번호는 바꿀 수 없다.
- 사람 속성 "기본값: 만든 사람": 비어 있으면 만든 사람을 넣는다.
- 접근 규칙이 있던 속성을 아예 지우면(schema와 deleted_schema 모두에서 사라짐) 같은 쓰기에서 행의 그 값도 지운다:
  가릴 규칙이 사라졌고, 같은 ID의 새 속성이 옛 값을 다시 보여 주면 안 된다.
"""
from typing import TYPE_CHECKING, Any

from sqlalchemy import BigInteger, Column, String, Table, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.databases.rules import has_property_rule, schema_with_deleted
from app.db import Base
from app.records.store import children_of, get_record

if TYPE_CHECKING:
    from app.records.apply import Change

auto_increment_counters = Table(
    "auto_increment_counters",
    Base.metadata,
    Column("collection_id", String, primary_key=True),
    Column("property_id", String, primary_key=True),
    Column("next", BigInteger, nullable=False),
)


def id_number(v: Any) -> int | None:
    """ID 값에 든 번호([["12"]] → 12). 앞의 숫자 아닌 글자는 무시하고 양의 정수만 인정한다."""
    if not (isinstance(v, list) and v and isinstance(v[0], list) and v[0]):
        return None
    raw = str(v[0][0] if v[0][0] is not None else "")
    i = 0
    while i < len(raw) and not raw[i].isdecimal():
        i += 1
    digits = raw[i:]
    # 15자리 넘는 값은 번호로 보지 않는다(원본 Number.isInteger 수준). int() 예외·BigInteger 넘침 방지
    if not digits or len(digits) > 15 or not digits.isascii() or not digits.isdigit():
        return None
    n = int(digits)
    return n if n > 0 else None


async def _stored_rows(db: AsyncSession, collection_id: str) -> list[dict]:
    return [b for b in await children_of(db, "block", collection_id) if b.get("parent_table") == "collection"]


async def _highest_existing(db: AsyncSession, collection_id: str, prop_id: str, changed: "dict[str, Change]") -> int:
    """이번 호출이 건드리지 않은 저장된 행(지운 행 포함)의 가장 큰 번호."""
    top = 0
    for b in await _stored_rows(db, collection_id):
        if f"block:{b['id']}" in changed:
            continue
        top = max(top, id_number((b.get("properties") or {}).get(prop_id)) or 0)
    return top


async def _counter(db: AsyncSession, collection_id: str, prop_id: str) -> int | None:
    t = auto_increment_counters
    return (await db.execute(select(t.c.next).where(t.c.collection_id == collection_id, t.c.property_id == prop_id))).scalar_one_or_none()


async def _set_counter(db: AsyncSession, collection_id: str, prop_id: str, nxt: int) -> None:
    t = auto_increment_counters
    stmt = insert(t).values(collection_id=collection_id, property_id=prop_id, next=nxt)
    await db.execute(stmt.on_conflict_do_update(index_elements=[t.c.collection_id, t.c.property_id], set_={"next": stmt.excluded.next}))


async def _reserve(db: AsyncSession, collection_id: str, prop_id: str, changed: "dict[str, Change]") -> int:
    """다음 번호를 받고 카운터를 올린다(카운터가 없으면 쓰는 중인 가장 큰 번호 다음부터)."""
    cur = await _counter(db, collection_id, prop_id)
    n = cur if cur is not None else await _highest_existing(db, collection_id, prop_id, changed) + 1
    await _set_counter(db, collection_id, prop_id, n + 1)
    return n


async def _raise_counter(db: AsyncSession, collection_id: str, prop_id: str, used: int, changed: "dict[str, Change]") -> None:
    cur = await _counter(db, collection_id, prop_id)
    nxt = cur if cur is not None else await _highest_existing(db, collection_id, prop_id, changed) + 1
    if used >= nxt:
        await _set_counter(db, collection_id, prop_id, used + 1)
    elif cur is None:
        await _set_counter(db, collection_id, prop_id, nxt)


def _person_value(user_id: str) -> list:
    return [["‣", [["u", user_id]]]]


def _with_props(rec: dict, props: dict) -> None:
    rec["properties"] = props


async def apply_row_defaults(db: AsyncSession, user_id: str, changed: "dict[str, Change]") -> None:
    """저장 직전에 `changed`를 제자리에서 고쳐 서버가 정하는 행 값을 채운다(번호·만든 사람 기본값·지운 속성 값 정리)."""
    from app.records.apply import Change  # 순환 import: databases.rowdefaults → records.apply

    cols: dict[str, dict | None] = {}

    async def col_of(cid: str) -> dict | None:
        if cid not in cols:
            ch = changed.get(f"collection:{cid}")
            cols[cid] = ch.record if ch else await get_record(db, "collection", cid)
        return cols[cid]

    fresh: list[tuple[dict, list[str]]] = []
    for ch in list(changed.values()):
        if ch.table != "block":
            continue
        b = ch.record
        if b.get("parent_table") != "collection" or b.get("alive") is False:
            continue
        col = await col_of(b.get("parent_id"))
        schema = col.get("schema") if col else None
        if not isinstance(schema, dict):
            continue
        id_props = [pid for pid, p in schema.items() if isinstance(p, dict) and p.get("type") == "auto_increment_id"]
        people = [pid for pid, p in schema.items() if isinstance(p, dict) and p.get("type") == "person" and p.get("default") == "created_by"]
        if not id_props and not people:
            continue
        prev = await get_record(db, "block", b["id"])
        is_new = prev is None or prev.get("parent_id") != b.get("parent_id") or prev.get("parent_table") != "collection"
        if is_new:
            if not b.get("is_template"):
                for pid in people:
                    v = (b.get("properties") or {}).get(pid)
                    if not v:
                        _with_props(b, {**(b.get("properties") or {}), pid: _person_value(b.get("created_by_id") or user_id)})
            if id_props:
                fresh.append((b, id_props))
            continue
        # 기존 행: 있던 번호는 그대로 두고, 처음 생기는 번호(ID 속성을 나중에 더한 경우)는 카운터를 그 위로 올린다
        for pid in id_props:
            before = (prev.get("properties") or {}).get(pid)
            after = (b.get("properties") or {}).get(pid)
            if before is not None and id_number(before) is not None:
                if before != after:
                    _with_props(b, {**(b.get("properties") or {}), pid: before})
            elif (used := id_number(after)) is not None:
                await _raise_counter(db, b["parent_id"], pid, used, changed)

    # 새 행은 만든 시각 순서로 번호를 매긴다(템플릿은 번호를 받지 않는다)
    # (화면 복제로 복사된 행은 apply.py가 이 함수보다 먼저 copy_marked_sources로 changed에 넣어 두므로 여기서 함께 번호를 받는다)
    fresh.sort(key=lambda x: x[0].get("created_time") or 0)
    for b, id_props in fresh:
        for pid in id_props:
            if b.get("is_template"):
                if pid in (b.get("properties") or {}):
                    _with_props(b, {k: v for k, v in b["properties"].items() if k != pid})
                continue
            n = await _reserve(db, b["parent_id"], pid, changed)
            _with_props(b, {**(b.get("properties") or {}), pid: [[str(n)]]})

    # 접근 규칙이 있던 속성을 아예 지운 collection: 저장된 행에서 그 값을 지운다
    for ch in list(changed.values()):
        if ch.table != "collection":
            continue
        prev = await get_record(db, "collection", ch.record["id"])
        if not prev:
            continue
        before = schema_with_deleted(prev.get("schema"), prev.get("deleted_schema"))
        after = schema_with_deleted(ch.record.get("schema"), ch.record.get("deleted_schema"))
        gone = [pid for pid, p in before.items() if not after.get(pid) and has_property_rule(p)]
        if not gone:
            continue
        for stored in await _stored_rows(db, prev["id"]):
            key = f"block:{stored['id']}"
            cur = changed[key].record if key in changed else stored
            if cur.get("parent_table") != "collection" or cur.get("parent_id") != prev["id"]:
                continue
            if not any(pid in (cur.get("properties") or {}) for pid in gone):
                continue
            props = {k: v for k, v in (cur.get("properties") or {}).items() if k not in gone}
            if key in changed:
                _with_props(cur, props)
            else:
                changed[key] = Change("block", {**cur, "properties": props}, cur.get("space_id") or ch.space_id)


async def row_by_unique_id(db: AsyncSession, collection_id: str, prop_id: str, n: int) -> dict | None:
    """데이터베이스에서 그 번호를 가진, 살아 있고 템플릿이 아닌 행."""
    for b in await _stored_rows(db, collection_id):
        if b.get("alive") is not False and not b.get("is_template") and id_number((b.get("properties") or {}).get(prop_id)) == n:
            return b
    return None
