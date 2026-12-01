"""쓰지 않는 업로드 파일 정리(`python -m app.cli files-gc`). 기본은 세기만 하고 `dry_run=False`일 때만 지운다.

순서:
1. 레코드가 더는 없는(영구 삭제된) `file_refs` 줄과 참조를 만들지 않는 표(refs.NO_REF_TABLES)의 옛 줄을 지운다.
2. 참조가 하나도 없고 내보내기(`private`)가 아니며 `older_than_days`보다 오래된 `files` 줄과 디스크 파일을 지운다.
   방금 올려 아직 페이지에 넣기 전인 파일을 지우지 않도록 기간을 둔다. 1에서 참조가 사라진 파일도 같은 실행에서 지운다.
3. DB 줄은 있는데 디스크에 없는 파일은 세기만 한다(로그). 내려받기는 그 파일을 없는 것으로 본다.
4. DB에 없는 디스크 파일(이름이 파일 ID인 것만)과 하루 넘은 `tmp/*.part`를 지운다.

업로드는 `files` 줄을 커밋한 뒤에 파일을 제자리로 옮기므로, 제자리에 있는데 DB 줄이 없는 파일은 지워도 된다.
지우는 트랜잭션은 레코드 쓰기 잠금(WRITE_LOCK_KEY)을 잡아 applyChanges·ServerWrite가 그 사이에 참조를 더하지 못하게 한다.
`private` 파일의 만료 정리는 가져오기·내보내기 계획에서 한다. `files`·`file_refs`에 쓰는 곳은 app.files 패키지뿐이다.
"""
import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import and_, delete, exists, or_, select, text, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.files.refs import NO_REF_TABLES, file_refs
from app.files.rules import is_file_id, path_of
from app.files.store import files
from app.records.apply import WRITE_LOCK_KEY
from app.records.store import records

logger = logging.getLogger(__name__)

BATCH = 1000
DAY_MS = 86_400_000
PART_MAX_AGE_MS = DAY_MS  # 이보다 오래된 임시 파일(.part)은 업로드가 중간에 죽고 남은 것
MISSING_LOG_LIMIT = 20  # 디스크에 없는 파일 ID를 로그에 몇 개까지 적을지


@dataclass
class GcReport:
    orphan_files: int = 0
    orphan_bytes: int = 0
    stale_refs: int = 0
    missing_on_disk: int = 0
    stray_disk_files: int = 0
    stale_parts: int = 0


def _record_gone():
    """지울 참조 줄: 레코드가 없거나, 참조를 만들지 않는 표(알림 등, 고치기 전에 쌓인 줄)의 것."""
    return or_(
        file_refs.c.tbl.in_(NO_REF_TABLES),
        ~exists().where(and_(records.c.tbl == file_refs.c.tbl, records.c.id == file_refs.c.record_id)),
    )


def _unreferenced():
    return ~exists().where(file_refs.c.file_id == files.c.id)


async def _lock(db: AsyncSession) -> None:
    await db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": WRITE_LOCK_KEY})


async def _stale_refs(db: AsyncSession, dry_run: bool) -> int:
    """1단계. 레코드가 없는 참조 줄을 키셋으로 1,000개씩 찾고(잠금 밖), 실행이면 잠근 뒤 같은 조건으로 지운다
    (묶음마다 커밋해 쓰기 잠금을 짧게 잡는다)."""
    cols = (file_refs.c.file_id, file_refs.c.tbl, file_refs.c.record_id, file_refs.c.prop_id)
    total = 0
    last: tuple | None = None
    while True:
        q = select(*cols).where(_record_gone())
        if last is not None:
            q = q.where(tuple_(*cols) > tuple_(*last))
        page = (await db.execute(q.order_by(*cols).limit(BATCH))).all()
        if not page:
            await db.rollback()
            return total
        last = tuple(page[-1])
        if dry_run:
            total += len(page)
            await db.rollback()
            continue
        await _lock(db)
        res = await db.execute(delete(file_refs).where(tuple_(*cols).in_([tuple(r) for r in page]), _record_gone()))
        await db.commit()
        total += res.rowcount or 0


async def _orphans(db: AsyncSession, root: Path, cutoff: int, report: GcReport) -> None:
    """2단계(실제로 지움). 1,000개씩 찾고, 잠근 뒤 다시 확인하며 지운다(그 사이 참조가 생긴 파일은 남는다)."""
    last = ""
    while True:
        page = (await db.execute(
            select(files.c.id)
            .where(files.c.id > last, files.c.private.is_(False), files.c.created_time < cutoff, _unreferenced())
            .order_by(files.c.id)
            .limit(BATCH)
        )).scalars().all()
        if not page:
            await db.rollback()
            return
        last = page[-1]
        await _lock(db)
        gone = (await db.execute(
            delete(files)
            .where(files.c.id.in_(page), files.c.private.is_(False), _unreferenced())
            .returning(files.c.id, files.c.size)
        )).all()
        await db.commit()
        for r in gone:
            report.orphan_files += 1
            report.orphan_bytes += int(r.size)
            try:
                path_of(root, r.id).unlink(missing_ok=True)
            except OSError:
                # 줄은 지웠다: 남은 파일은 다음 실행의 4단계(DB에 없는 디스크 파일)가 지운다
                logger.exception("고아 파일을 디스크에서 지우지 못함 (file_id=%s)", r.id)


async def _missing_on_disk(db: AsyncSession, root: Path, skip: set[str], report: GcReport) -> None:
    missing: list[str] = []
    last = ""
    while True:
        ids = list((await db.execute(
            select(files.c.id).where(files.c.id > last).order_by(files.c.id).limit(BATCH)
        )).scalars())
        await db.rollback()
        if not ids:
            break
        last = ids[-1]
        for fid in ids:
            if fid in skip or not is_file_id(fid):
                continue
            if not path_of(root, fid).is_file():
                missing.append(fid)
    report.missing_on_disk = len(missing)
    if missing:
        logger.warning(
            "DB 줄은 있는데 디스크에 없는 업로드 파일 %d개: %s%s", len(missing),
            ", ".join(missing[:MISSING_LOG_LIMIT]), " …" if len(missing) > MISSING_LOG_LIMIT else "",
        )


def _disk_files(root: Path):
    """`<root>/<id 앞 2글자>/<id>` 모양의 디스크 파일 ID를 하나씩(이름이 파일 ID가 아닌 것은 건너뜀)."""
    if not root.is_dir():
        return
    with os.scandir(root) as shards:
        for shard in shards:
            if shard.name == "tmp" or not shard.is_dir(follow_symlinks=False):
                continue
            with os.scandir(shard.path) as entries:
                for e in entries:
                    if is_file_id(e.name) and e.name[:2] == shard.name and e.is_file(follow_symlinks=False):
                        yield e.name


async def _stray_files(db: AsyncSession, root: Path, dry_run: bool, report: GcReport) -> None:
    async def flush(batch: list[str]) -> None:
        known = set((await db.execute(select(files.c.id).where(files.c.id.in_(batch)))).scalars())
        await db.rollback()
        for fid in batch:
            if fid in known:
                continue
            report.stray_disk_files += 1
            if not dry_run:
                try:
                    path_of(root, fid).unlink(missing_ok=True)
                except OSError:
                    logger.exception("DB에 없는 디스크 파일을 지우지 못함 (file_id=%s)", fid)

    batch: list[str] = []
    for fid in _disk_files(root):
        batch.append(fid)
        if len(batch) >= BATCH:
            await flush(batch)
            batch = []
    if batch:
        await flush(batch)


def _stale_parts(root: Path, now: int, dry_run: bool, report: GcReport) -> None:
    tmp = root / "tmp"
    if not tmp.is_dir():
        return
    limit = (now - PART_MAX_AGE_MS) / 1000
    with os.scandir(tmp) as entries:
        for e in entries:
            if not e.name.endswith(".part") or not e.is_file(follow_symlinks=False):
                continue
            try:
                if e.stat(follow_symlinks=False).st_mtime >= limit:
                    continue
                report.stale_parts += 1
                if not dry_run:
                    os.unlink(e.path)
            except FileNotFoundError:
                continue
            except OSError:
                logger.exception("남은 임시 파일을 지우지 못함 (%s)", e.path)


async def _dry_orphans(db: AsyncSession, cutoff: int, report: GcReport) -> set[str]:
    """2단계 미리 보기: 1단계에서 지울 참조(레코드가 없는 것)는 없는 것으로 보고 센다(실제 실행과 같은 숫자).
    센 파일 ID를 돌려준다(3단계가 다시 세지 않게)."""
    live_ref = exists().where(
        and_(
            file_refs.c.file_id == files.c.id,
            file_refs.c.tbl.not_in(NO_REF_TABLES),
            exists().where(and_(records.c.tbl == file_refs.c.tbl, records.c.id == file_refs.c.record_id)),
        )
    )
    found: set[str] = set()
    last = ""
    while True:
        page = (await db.execute(
            select(files.c.id, files.c.size)
            .where(files.c.id > last, files.c.private.is_(False), files.c.created_time < cutoff, ~live_ref)
            .order_by(files.c.id)
            .limit(BATCH)
        )).all()
        await db.rollback()
        if not page:
            return found
        last = page[-1].id
        found |= {r.id for r in page}
        report.orphan_files += len(page)
        report.orphan_bytes += sum(int(r.size) for r in page)


async def collect_garbage(
    db: AsyncSession,
    root: Path,
    *,
    older_than_days: int = 7,
    dry_run: bool = True,
    now_ms: int | None = None,
) -> GcReport:
    """쓰지 않는 파일을 세고(`dry_run`) 지운다. 큰 디스크·표를 대비해 디스크는 `os.scandir`로, DB는 1,000개씩 본다."""
    now = int(time.time() * 1000) if now_ms is None else now_ms
    cutoff = now - older_than_days * DAY_MS
    report = GcReport()
    report.stale_refs = await _stale_refs(db, dry_run)
    counted: set[str] = set()
    if dry_run:
        counted = await _dry_orphans(db, cutoff, report)
    else:
        await _orphans(db, root, cutoff, report)
    await _missing_on_disk(db, root, counted, report)
    await _stray_files(db, root, dry_run, report)
    _stale_parts(root, now, dry_run, report)
    return report


def report_text(report: GcReport, *, dry_run: bool) -> str:
    """CLI 출력(한국어)."""
    head = (
        "업로드 파일 정리 미리 보기: 아무것도 지우지 않았습니다. 아래는 지울 대상입니다." if dry_run
        else "업로드 파일 정리를 마쳤습니다. 아래는 지운 것입니다."
    )
    lines = [
        head,
        f"- 참조 없는 파일 {report.orphan_files}개 ({report.orphan_bytes:,}바이트)",
        f"- 영구 삭제된 레코드(와 알림 등 참조를 만들지 않는 기록)의 파일 참조 {report.stale_refs}줄",
        f"- DB에 없는 디스크 파일 {report.stray_disk_files}개",
        f"- 하루 넘게 남은 임시 파일(.part) {report.stale_parts}개",
        f"DB에는 있는데 디스크에 없는 파일 {report.missing_on_disk}개 (지우지 않음, 로그 참고)",
    ]
    if dry_run:
        lines.append("실제로 지우려면 --apply를 붙여 다시 실행하세요.")
    return "\n".join(lines)
