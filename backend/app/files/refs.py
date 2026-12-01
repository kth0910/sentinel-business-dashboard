"""파일 참조 기록(file_refs): 레코드에 한 번이라도 들어간 `/files/<id>` 주소를 (파일, 레코드 표, 레코드 ID, 속성 ID)
한 줄로 쌓는다. 내려받기 권한(app.files.access)은 "이 파일을 담은 레코드를 지금 읽을 수 있는가"를 이 표로 본다.

검색 색인과 같은 자리(store.put_record, apply_transactions 저장 루프 뒤 묶음 색인)에서 같은 DB 트랜잭션으로 쓴다.
값에서 주소를 지워도 줄은 남는다(되돌리기·버전 복원이 옛 파일을 다시 보여 주려면 그 레코드를 읽는 사람이 받아야 함).
레코드가 영구 삭제되면 정리 명령이 지운다. 레코드가 아니므로 방송하지 않는다. 이 표에 쓰는 곳은 app.files 패키지뿐이다.
"""
from collections.abc import Sequence

from sqlalchemy import BigInteger, Column, Index, String, Table, select, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Base
from app.files.rules import file_ids_in
from app.files.store import files
from app.records.permissions import Lookup
from app.records.store import now_ms, records
from app.rpc.errors import PermissionDenied

# prop_id: 데이터베이스 행의 제목이 아닌 속성 값에서 온 참조면 그 속성 ID, 아니면 "" (PK에 넣으려고 null 대신).
file_refs = Table(
    "file_refs",
    Base.metadata,
    Column("file_id", String, primary_key=True),
    Column("tbl", String, primary_key=True),
    Column("record_id", String, primary_key=True),
    Column("prop_id", String, primary_key=True),
    Column("space_id", String, nullable=True),
    Column("created_time", BigInteger, nullable=False),
    Index("ix_file_refs_tbl_record_id", "tbl", "record_id"),
    # 권한 판단이 파일의 참조를 최근 것부터 넘겨 본다(app.files.access)
    Index("ix_file_refs_file_id_created_time", "file_id", "created_time"),
)

CHUNK = 1000
REINDEX_BATCH = 1000
DENIED_MESSAGE = "읽을 수 없는 파일은 넣을 수 없습니다."

RefKey = tuple[str, str, str, str]  # (file_id, tbl, record_id, prop_id)

# 참조를 만들지 않는 표: 한 사람 소유의 기록용 레코드로 화면이 파일을 보여 주지 않는다. 알림(`notification`)은
# 서버가 댓글 미리보기·페이지 제목 같은 남의 글을 받는 사람 소유로 저장하므로, 참조가 되면 페이지 권한을 잃은
# 사람도 알림을 근거로 계속 받게 된다. 방문 기록(`page_visit`)·팔로우(`follow`)도 같은 종류다.
# 내려받기 권한(app.files.access)과 정리(app.files.gc)도 이 표의 옛 참조 줄은 없는 것으로 본다.
NO_REF_TABLES: frozenset[str] = frozenset({"notification", "page_visit", "follow"})


def refs_of(table: str, rec: dict) -> set[tuple[str, str]]:
    """레코드가 담은 파일 참조 (file_id, prop_id). NO_REF_TABLES면 없음. 데이터베이스 행(block, parent_table=collection)이면 `properties`의
    `title`이 아닌 키에서 뽑은 ID는 그 키를 prop_id로, 나머지(제목·format·그 밖)는 ""."""
    if table in NO_REF_TABLES or not isinstance(rec, dict) or not file_ids_in(rec):
        return set()
    props = rec.get("properties")
    if table != "block" or rec.get("parent_table") != "collection" or not isinstance(props, dict):
        return {(f, "") for f in file_ids_in(rec)}
    out = {(f, "") for f in file_ids_in({k: v for k, v in rec.items() if k != "properties"})}
    for key, value in props.items():
        prop = "" if key == "title" else str(key)
        out |= {(f, prop) for f in file_ids_in(value)}
    return out


async def _existing_files(db: AsyncSession, ids: list[str]) -> set[str]:
    found: set[str] = set()
    for i in range(0, len(ids), CHUNK):
        res = await db.execute(select(files.c.id).where(files.c.id.in_(ids[i : i + CHUNK])))
        found |= set(res.scalars())
    return found


async def _existing_refs(db: AsyncSession, keys: list[RefKey]) -> set[RefKey]:
    cols = (file_refs.c.file_id, file_refs.c.tbl, file_refs.c.record_id, file_refs.c.prop_id)
    found: set[RefKey] = set()
    for i in range(0, len(keys), CHUNK):
        res = await db.execute(select(*cols).where(tuple_(*cols).in_(keys[i : i + CHUNK])))
        found |= {tuple(r) for r in res}
    return found


async def note_refs(
    db: AsyncSession,
    items: Sequence[tuple[str, dict]],
    *,
    check_user: str | None = None,
    lookup: Lookup | None = None,
) -> None:
    """(표, 레코드)들이 담은 파일 참조를 쌓는다. 이미 있는 줄은 그대로 두고 새 줄만 넣는다(1,000줄씩 한 번에).

    `check_user`가 있으면(applyChanges) 새로 생기는 줄의 파일마다 그 사람이 지금 읽을 수 있어야 한다. 하나라도 못
    읽으면 PermissionDenied(호출 전체가 롤백된다). 이미 있는 줄(되돌리기 등)은 다시 보지 않는다. `files`에 없는
    ID(남의 서버 주소를 복사한 것 등)는 참조를 만들지 않고 통과한다. 커밋하지 않는다."""
    wanted: dict[RefKey, str | None] = {}
    for table, rec in items:
        rid = rec.get("id") if isinstance(rec, dict) else None
        if not isinstance(rid, str) or not rid:
            continue
        space_id = rec.get("space_id") or (rid if table == "space" else None)
        for file_id, prop in refs_of(table, rec):
            wanted[(file_id, table, rid, prop)] = space_id
    if not wanted:
        return
    known = await _existing_files(db, sorted({k[0] for k in wanted}))
    keys = [k for k in wanted if k[0] in known]
    if not keys:
        return
    existing = await _existing_refs(db, keys)
    new = [k for k in keys if k not in existing]
    if not new:
        return
    if check_user is not None:
        from app.files.access import can_read_file  # 순환 import: files.refs → files.access → files.refs

        lk = lookup or Lookup(db)
        for file_id in sorted({k[0] for k in new}):
            if not await can_read_file(lk, file_id, check_user):
                raise PermissionDenied(DENIED_MESSAGE)
    now = now_ms()
    rows = [
        {"file_id": f, "tbl": t, "record_id": r, "prop_id": p, "space_id": wanted[(f, t, r, p)], "created_time": now}
        for f, t, r, p in new
    ]
    for i in range(0, len(rows), CHUNK):
        await db.execute(insert(file_refs).values(rows[i : i + CHUNK]).on_conflict_do_nothing())


async def reindex_all(db: AsyncSession, batch: int = REINDEX_BATCH) -> int:
    """주소가 든 레코드(`data::text`에 `/files/`)만 batch개씩 읽어 참조를 다시 채우고 묶음마다 커밋한다(검사 없음).
    쌓기만 하므로 여러 번 돌려도 결과가 같다. 처리한 레코드 수를 돌려준다."""
    count, last = 0, ("", "")
    key = tuple_(records.c.tbl, records.c.id)
    while True:
        res = await db.execute(
            select(records.c.tbl, records.c.id, records.c.data)
            .where(records.c.data.cast(String).ilike("%/files/%"), key > tuple_(*last))
            .order_by(records.c.tbl, records.c.id)
            .limit(batch)
        )
        page = res.all()
        if not page:
            return count
        await note_refs(db, [(r.tbl, r.data) for r in page])
        await db.commit()
        count += len(page)
        last = (page[-1].tbl, page[-1].id)
