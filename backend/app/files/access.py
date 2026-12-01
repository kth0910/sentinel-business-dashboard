"""파일을 읽을 수 있는지(내려받기, applyChanges의 새 참조 검사). 원본은 "추측할 수 없는 주소"만 알면 누구나 받지만
사내 문서이므로 더 엄격하다.

순서: 줄 없음 → 거짓, 로그인 안 함 → 거짓, 내보내기(private) 파일은 올린 사람만, 올린 사람 → 참, 그 밖은 file_refs에
적힌 레코드(최근 것부터 REFS_BATCH개씩, 최대 MAX_REFS_CHECKED개) 중 하나라도 지금 읽을 수 있으면 참. 레코드별 판단은 `record_role`이고,
휴지통에 있는 레코드(자신이나 위쪽 페이지·데이터베이스의 alive가 False)는 복원할 수 있는 사람(read_and_write 이상)만,
데이터베이스 행의 제목이 아닌 속성 값에서 온 참조는 그 값을 볼 수 있어야 한다(`can_see_row_value`).
"""
from typing import Any

from sqlalchemy import select, tuple_

from app.databases.propaccess import can_see_row_value
from app.files.refs import DENIED_MESSAGE, NO_REF_TABLES, file_refs
from app.files.rules import file_ids_in
from app.files.store import file_row
from app.records.permissions import MAX_WALK, Lookup, record_role, role_at_least
from app.rpc.errors import PermissionDenied

# 참조를 최근 것부터 REFS_BATCH개씩 키셋으로 넘기며 최대 MAX_REFS_CHECKED개까지 본다. 복제가 많은 파일이나, 읽을 수
# 있는 사람이 참조를 많이 쌓아도 오래된 공유 페이지 참조로 읽던 사람이 바로 끊기지 않게 한다.
MAX_REFS_CHECKED = 2000
REFS_BATCH = 200


async def _block_trashed(lookup: Lookup, block_id: str | None) -> bool:
    """블록이나 그 위쪽(부모 블록, 데이터베이스 행이면 collection과 그 블록)이 휴지통에 있는지(한 요청 안에서 기억)."""
    if not isinstance(block_id, str) or not block_id:
        return False
    key = ("trashed", block_id)
    if key in lookup.memo:
        return lookup.memo[key]
    out = False
    cur = await lookup.block(block_id)
    seen: set[str] = set()
    while cur and cur.get("id") not in seen and len(seen) < MAX_WALK:
        seen.add(cur.get("id"))
        if cur.get("alive") is False:
            out = True
            break
        parent_table = cur.get("parent_table")
        if parent_table == "block":
            cur = await lookup.block(cur.get("parent_id"))
        elif parent_table == "collection":
            col = await lookup.collection(cur.get("parent_id"))
            if col and col.get("alive") is False:
                out = True
                break
            cur = await lookup.block(col.get("parent_id")) if col else None
        else:
            break
    lookup.memo[key] = out
    return out


async def _in_trash(lookup: Lookup, table: str, rec: dict) -> bool:
    """레코드 자신이나 그것이 붙은 블록 쪽이 휴지통에 있는지."""
    if rec.get("alive") is False:
        return True
    match table:
        case "block":
            return await _block_trashed(lookup, rec.get("id"))
        case "collection" | "collection_view" | "discussion":
            return rec.get("parent_table") == "block" and await _block_trashed(lookup, rec.get("parent_id"))
        case "comment":
            d = await lookup.get("discussion", rec.get("parent_id"))
            return bool(d) and await _in_trash(lookup, "discussion", d)
        case _:
            return False


async def _readable_ref(lookup: Lookup, table: str, rec: dict | None, prop_id: str, user_id: str) -> bool:
    if not rec:
        return False
    role = await record_role(lookup, table, rec, user_id)
    if role == "none":
        return False
    if await _in_trash(lookup, table, rec) and not role_at_least(role, "read_and_write"):
        return False
    if prop_id and table == "block" and rec.get("parent_table") == "collection":
        return await can_see_row_value(lookup, rec, prop_id, user_id)
    return True


async def _can_read(lookup: Lookup, file_id: str, user_id: str | None, row: dict | None) -> bool:
    if row is None:
        row = await file_row(lookup.db, file_id)
    if row is None or not user_id:
        return False
    if row["private"]:
        return row["user_id"] == user_id
    if row["user_id"] == user_id:
        return True
    cols = (file_refs.c.created_time, file_refs.c.tbl, file_refs.c.record_id, file_refs.c.prop_id)
    last: tuple | None = None
    checked = 0
    while checked < MAX_REFS_CHECKED:
        # 참조를 만들지 않는 표(알림 등)의 옛 줄은 근거가 되지 않는다
        q = select(*cols).where(file_refs.c.file_id == file_id, file_refs.c.tbl.not_in(NO_REF_TABLES))
        if last is not None:
            q = q.where(tuple_(*cols) < tuple_(*last))
        q = q.order_by(*(c.desc() for c in cols)).limit(min(REFS_BATCH, MAX_REFS_CHECKED - checked))
        refs = (await lookup.db.execute(q)).all()
        if not refs:
            return False
        checked += len(refs)
        last = tuple(refs[-1])
        by_table: dict[str, list[str]] = {}
        for r in refs:
            by_table.setdefault(r.tbl, []).append(r.record_id)
        recs = {t: await lookup.get_many(t, ids) for t, ids in by_table.items()}
        for r in refs:
            if await _readable_ref(lookup, r.tbl, recs[r.tbl].get(r.record_id), r.prop_id, user_id):
                return True
    return False


async def can_read_file(lookup: Lookup, file_id: str, user_id: str | None, *, row: dict | None = None) -> bool:
    """`user_id`가 파일 `file_id`를 지금 읽을 수 있는지. `row`는 이미 읽은 `files` 줄(없으면 읽는다).
    결과는 `lookup.memo[("file", file_id, user_id)]`에 기억한다(한 요청 안)."""
    key = ("file", file_id, user_id)
    if key not in lookup.memo:
        lookup.memo[key] = await _can_read(lookup, file_id, user_id, row)
    return lookup.memo[key]


async def require_readable_files(lookup: Lookup, value: Any, user_id: str | None) -> None:
    """사용자가 보낸 값(문자열·dict·list)에 든 파일 주소마다 그 사람이 지금 읽을 수 있어야 한다. 아니면
    PermissionDenied. 서버 쓰기(시드·ServerWrite)로 사용자 문자열을 레코드에 넣는 RPC가 저장 전에 부른다
    (그 통로의 참조 기록은 검사하지 않으므로). `files`에 없는 ID는 참조가 생기지 않으므로 통과한다."""
    for file_id in sorted(file_ids_in(value)):
        row = await file_row(lookup.db, file_id)
        if row is not None and not await can_read_file(lookup, file_id, user_id, row=row):
            raise PermissionDenied(DENIED_MESSAGE)
