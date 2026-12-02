"""워크스페이스를 영구히 지울 때의 파일 정리(app.account.purge가 부른다). `files`·`file_refs`에 쓰는 곳은 app.files뿐이다.

1. `delete_space_refs`: 그 공간 레코드의 참조 줄을 지운다(레코드 줄을 지우기 전에, 같은 트랜잭션에서).
2. `delete_unreferenced_files`: 그 공간에 올린 파일과 1에서 참조가 빠진 파일 중 참조가 하나도 남지 않은 것의 줄을 지운다.
   다른 워크스페이스에 붙여 넣어 참조가 남은 파일은 남는다. 내보내기 결과(`private`)는 올린 사람의 내려받기라 남긴다
   (만료 정리는 가져오기·내보내기 쪽).
3. `remove_disk_files`: 커밋한 뒤 디스크 파일을 지운다. 실패한 것은 `files-gc`의 "DB에 없는 디스크 파일" 단계가 지운다.
"""
import logging
from collections.abc import Iterable
from pathlib import Path

from sqlalchemy import and_, delete, exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.files.refs import file_refs
from app.files.rules import path_of
from app.files.store import files
from app.records.store import TABLES, records

logger = logging.getLogger(__name__)

CHUNK = 1000


async def delete_space_refs(db: AsyncSession, space_id: str) -> set[str]:
    """그 공간 레코드의 참조 줄을 지우고 참조되던 파일 ID를 돌려준다. 표마다 records의 (tbl, space_id) 색인과
    file_refs의 (tbl, record_id) 색인을 탄다."""
    found: set[str] = set()
    for table in TABLES:
        in_space = select(records.c.id).where(records.c.tbl == table, records.c.space_id == space_id)
        if table == "space":
            in_space = select(records.c.id).where(
                records.c.tbl == "space", or_(records.c.space_id == space_id, records.c.id == space_id)
            )
        res = await db.execute(
            delete(file_refs)
            .where(file_refs.c.tbl == table, file_refs.c.record_id.in_(in_space))
            .returning(file_refs.c.file_id)
        )
        found.update(res.scalars())
    return found


async def delete_unreferenced_files(db: AsyncSession, space_id: str, candidates: Iterable[str]) -> list[str]:
    """그 공간에 올린 파일과 candidates 중 참조가 없고 내보내기가 아닌 것의 줄을 지우고 ID를 돌려준다."""
    unreferenced = ~exists().where(file_refs.c.file_id == files.c.id)
    ids = set(candidates)
    ids.update((await db.execute(select(files.c.id).where(files.c.space_id == space_id))).scalars())
    gone: list[str] = []
    pending = sorted(ids)
    for i in range(0, len(pending), CHUNK):
        res = await db.execute(
            delete(files)
            .where(and_(files.c.id.in_(pending[i:i + CHUNK]), files.c.private.is_(False), unreferenced))
            .returning(files.c.id)
        )
        gone.extend(res.scalars())
    return gone


def remove_disk_files(ids: Iterable[str]) -> None:
    """줄을 지운(커밋한) 파일을 디스크에서 지운다. 실패는 기록만 한다."""
    root = Path(get_settings().upload_dir)
    for fid in ids:
        try:
            path_of(root, fid).unlink(missing_ok=True)
        except OSError:
            logger.exception("지운 워크스페이스의 파일을 디스크에서 지우지 못함 (file_id=%s)", fid)
