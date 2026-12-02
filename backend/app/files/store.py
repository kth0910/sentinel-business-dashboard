"""업로드 파일 저장(원본 content/files.ts의 storeFile·fileRow·readStoredFile).

바이트는 디스크 `<UPLOAD_DIR>/<id 앞 2글자>/<id>`(경로는 `rules.path_of`로 ID에서만 만든다), 메타데이터는 표 `files`.
쓰는 순서: `<UPLOAD_DIR>/tmp/<id>.part`에 다 쓰고 → `files` 줄 넣기 → 커밋 → `os.replace`로 제자리로 옮긴다.
커밋 전에 실패하면 임시 파일을 지운다. 중간에 프로세스가 죽어 남은 `.part`, 줄은 있는데 파일이 없는 경우는
정리 명령이 처리하고, 내려받기는 파일이 없으면 없는 것으로 본다. `files` 표에 쓰는 곳은 app.files 패키지뿐이다.
"""
import asyncio
import hashlib
import logging
import os
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Index,
    String,
    Table,
    delete,
    false,
    func,
    insert,
    select,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import Base
from app.files.rules import clean_file_name, decide_mime, file_id_from_url, is_file_id, path_of
from app.records.store import new_id, now_ms
from app.rpc.errors import PayloadTooLargeError

# 업로드 파일 메타데이터(레코드가 아님: 방송하지 않고 레코드 맵에 넣지 않는다).
# private: 내보내기 결과(올린 사람만 받음), render: 서버가 만든 HTML(샌드박스 안에서 그 자리에 보여 줌).
files = Table(
    "files",
    Base.metadata,
    Column("id", String, primary_key=True),
    Column("space_id", String, nullable=True),
    Column("user_id", String, nullable=False),
    Column("name", String, nullable=False),
    Column("mime", String, nullable=False),
    Column("size", BigInteger, nullable=False),
    Column("sha256", String(64), nullable=False),
    Column("created_time", BigInteger, nullable=False),
    Column("private", Boolean, nullable=False, server_default=false()),
    Column("render", Boolean, nullable=False, server_default=false()),
    Index("ix_files_user_id", "user_id"),
    Index("ix_files_created_time", "created_time"),
)

logger = logging.getLogger(__name__)

HEAD_BYTES = 64  # 형식 확인(sniff)에 쓰는 앞부분 크기


@dataclass(frozen=True)
class StoredFile:
    id: str
    name: str
    mime: str
    size: int
    url: str


def size_text(n: int) -> str:
    """오류 문구용 크기 표기(예: 50MB, 1000바이트)."""
    for unit, size in (("GB", 1024**3), ("MB", 1024**2), ("KB", 1024)):
        if n >= size and n % size == 0:
            return f"{n // size}{unit}"
    return f"{n}바이트"


def too_large(max_bytes: int) -> PayloadTooLargeError:
    return PayloadTooLargeError(f"파일이 너무 큽니다(최대 {size_text(max_bytes)}).")


def upload_root() -> Path:
    return get_settings().upload_root()


async def store_stream(
    db: AsyncSession,
    chunks: AsyncIterator[bytes],
    *,
    name: str,
    claimed_mime: str | None,
    user_id: str,
    space_id: str | None,
    max_bytes: int,
    private: bool = False,
    render: bool = False,
) -> StoredFile:
    """받은 조각을 임시 파일에 쓰며 크기를 세고, 다 받으면 `files` 줄을 넣고 커밋한 뒤 제자리로 옮긴다.

    `max_bytes`를 넘으면 임시 파일을 지우고 413. 받는 중 연결이 끊기는 등 어떤 예외든 임시 파일을 지우고 다시 던진다.
    """
    root = upload_root()
    file_id = new_id()
    target = path_of(root, file_id)
    tmp_dir = root / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp = tmp_dir / f"{file_id}.part"
    clean = clean_file_name(name)
    size = 0
    head = b""
    digest = hashlib.sha256()
    try:
        with open(tmp, "xb") as out:
            async for chunk in chunks:
                if not chunk:
                    continue
                size += len(chunk)
                if size > max_bytes:
                    raise too_large(max_bytes)
                if len(head) < HEAD_BYTES:
                    head += chunk[: HEAD_BYTES - len(head)]
                digest.update(chunk)
                out.write(chunk)  # 조각이 작아(서버가 64KB 안팎으로 나눔) 이벤트 루프를 오래 막지 않는다
            out.flush()
            # 큰 파일의 fsync는 오래 걸리므로 스레드에서 기다린다(DB 줄을 쓰기 전에 디스크에 닿아야 하는 순서는 같다)
            await asyncio.to_thread(os.fsync, out.fileno())
        mime = decide_mime(claimed_mime, clean, head)
        await db.execute(
            insert(files).values(
                id=file_id, space_id=space_id, user_id=user_id, name=clean, mime=mime, size=size,
                sha256=digest.hexdigest(), created_time=now_ms(), private=private, render=render,
            )
        )
        await db.commit()
    except BaseException:
        tmp.unlink(missing_ok=True)
        if db.in_transaction():
            await db.rollback()
        raise
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(tmp, target)
    except BaseException:
        # 줄은 이미 커밋됐다: 파일 없는 줄과 남은 .part는 정리 명령이 처리한다(내려받기는 404).
        logger.exception("업로드 파일을 제자리로 옮기지 못함 (file_id=%s, tmp=%s)", file_id, tmp)
        raise
    return StoredFile(id=file_id, name=clean, mime=mime, size=size, url=f"/files/{file_id}/{quote(clean)}")


async def store_bytes(
    db: AsyncSession,
    name: str,
    data: bytes,
    user_id: str,
    space_id: str | None,
    mime: str | None = None,
    *,
    private: bool = False,
    render: bool = False,
) -> StoredFile:
    """서버가 만든 바이트(가져오기·내보내기)를 같은 순서로 저장한다. 원본 storeFile. 크기 상한은 보지 않는다."""

    async def one() -> AsyncIterator[bytes]:
        yield data

    return await store_stream(
        db, one(), name=name, claimed_mime=mime, user_id=user_id, space_id=space_id,
        max_bytes=len(data), private=private, render=render,
    )


async def file_row(db: AsyncSession, file_id: str) -> dict | None:
    """`files` 줄(dict). 소문자 UUID가 아니면 DB를 보지 않고 None. 원본 fileRow(디스크 경로는 path_of로만)."""
    if not is_file_id(file_id):
        return None
    row = (await db.execute(select(files).where(files.c.id == file_id))).mappings().first()
    return dict(row) if row else None


async def read_stored_file(
    db: AsyncSession, url_or_id: str, user_id: str | None, *, any_user: bool = False
) -> tuple[str, str, bytes] | None:
    """`/files` 주소(또는 ID)로 올린 파일을 읽는다 → (이름, 형식, 바이트). 원본 readStoredFile.

    `any_user`가 아니면 올린 사람만, 내보내기(private) 파일은 언제나 올린 사람만 읽는다.
    """
    file_id = file_id_from_url(url_or_id)
    if file_id is None and isinstance(url_or_id, str) and is_file_id(url_or_id.lower()):
        file_id = url_or_id.lower()
    if file_id is None:
        return None
    row = await file_row(db, file_id)
    if row is None:
        return None
    if row["private"] and row["user_id"] != user_id:
        return None
    if not any_user and row["user_id"] != user_id:
        return None
    path = path_of(upload_root(), file_id)
    if not path.is_file():
        return None
    return row["name"], row["mime"], path.read_bytes()


async def used_bytes(db: AsyncSession, user_id: str) -> int:
    """그 사람이 올린 파일 크기 합계."""
    total = await db.scalar(select(func.coalesce(func.sum(files.c.size), 0)).where(files.c.user_id == user_id))
    return int(total or 0)


async def delete_file(db: AsyncSession, file_id: str) -> bool:
    """파일 줄을 지우고 커밋한 뒤 디스크의 바이트를 지운다(내보내기 결과의 만료). 없던 ID면 False."""
    if not is_file_id(file_id):
        return False
    gone = await db.execute(delete(files).where(files.c.id == file_id))
    await db.commit()
    path_of(upload_root(), file_id).unlink(missing_ok=True)
    return bool(gone.rowcount)
