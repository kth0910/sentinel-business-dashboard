"""워크스페이스·계정을 영구히 지울 때의 파일 정리(app.account.purge가 부른다). `files`·`file_refs`에 쓰는 곳은
app.files뿐이다.

1. `delete_space_refs`(계정은 `delete_user_refs`): 지울 레코드의 참조 줄을 지운다(레코드 줄보다 먼저, 같은 트랜잭션에서).
2. `delete_unreferenced_files`: 1에서 참조가 빠진 파일과 그 공간에 올린 파일 중 참조가 하나도 남지 않은 것의 줄을 지운다.
   다른 워크스페이스에 붙여 넣어 참조가 남은 파일은 남는다. 내보내기 결과(`private`)는 올린 사람의 내려받기라 남긴다
   (만료 정리는 가져오기·내보내기 쪽).
3. `remove_disk_files`: 커밋한 뒤 디스크 파일을 지운다. 실패한 것은 `files-gc`의 "DB에 없는 디스크 파일" 단계가 지운다.
"""
import logging
from collections.abc import Iterable

from sqlalchemy import and_, delete, exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.files.refs import file_refs
from app.files.rules import path_of
from app.files.store import files, upload_root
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


async def delete_user_refs(db: AsyncSession, user_id: str) -> set[str]:
    """지운 계정의 레코드(lit_user·user_root·user_settings, 본인 space_view)의 참조 줄을 지우고 파일 ID를 돌려준다.
    `lit_user`는 익명화해 남지만 프로필 사진 참조가 남으면 누구나 그 사진을 계속 받는다. space_view보다 먼저 부른다."""
    found: set[str] = set()
    res = await db.execute(
        delete(file_refs)
        .where(file_refs.c.tbl.in_(("lit_user", "user_root", "user_settings")), file_refs.c.record_id == user_id)
        .returning(file_refs.c.file_id)
    )
    found.update(res.scalars())
    views = select(records.c.id).where(records.c.tbl == "space_view", records.c.parent_id == user_id)
    res = await db.execute(
        delete(file_refs)
        .where(file_refs.c.tbl == "space_view", file_refs.c.record_id.in_(views))
        .returning(file_refs.c.file_id)
    )
    found.update(res.scalars())
    return found


async def delete_unreferenced_files(db: AsyncSession, candidates: Iterable[str], *, space_id: str | None = None) -> list[str]:
    """candidates와 (space_id가 있으면) 그 공간에 올린 파일 중 참조가 없고 내보내기가 아닌 것의 줄을 지우고 ID를 돌려준다.
    `files.space_id`에는 색인이 없어 공간을 지울 때 files 표를 한 번 훑는다(드문 작업)."""
    unreferenced = ~exists().where(file_refs.c.file_id == files.c.id)
    ids = set(candidates)
    if space_id is not None:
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
    root = upload_root()
    for fid in ids:
        try:
            path_of(root, fid).unlink(missing_ok=True)
        except OSError:
            logger.exception("지운 워크스페이스의 파일을 디스크에서 지우지 못함 (file_id=%s)", fid)
