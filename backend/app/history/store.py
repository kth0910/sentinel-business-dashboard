"""페이지 기록 표(레코드가 아님, 방송하지 않음): 원본 history.ts·api/modules/pages.ts의 snapshots·activity·
snapshot_bookmarks·page_views. 쓰는 곳은 app.history 패키지뿐이다(마이그레이션 0013_page_history).

- page_snapshots: 페이지 버전. data = {"blocks": [...], "databases": {...}} (app.history.serialize)
- page_activity: 사람·페이지별 활동 한 줄. type = "created" | "edited" (data.blocks = 건드린 블록 ID) 또는
  "permissions" (data.changes = 공유 변경, data.unlinked = 상속 끊기·되살리기). 같은 사람·페이지·종류는 5분 안이면 한 줄.
- snapshot_bookmarks: 사람마다 버전에 붙인 이름("Bookmark this version")
- page_views: 조회 기록(같은 사람·페이지는 30분에 한 번)
"""
from sqlalchemy import BigInteger, Column, Index, String, Table, func, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Base

page_snapshots = Table(
    "page_snapshots",
    Base.metadata,
    Column("id", String, primary_key=True),
    Column("page_id", String, nullable=False),
    Column("space_id", String, nullable=True),
    Column("created_time", BigInteger, nullable=False),
    Column("author_ids", JSONB, nullable=False),
    Column("data", JSONB, nullable=False),
    Index("ix_page_snapshots_page_id_created_time", "page_id", "created_time"),
)

page_activity = Table(
    "page_activity",
    Base.metadata,
    Column("id", String, primary_key=True),
    Column("space_id", String, nullable=True),
    Column("page_id", String, nullable=False),
    Column("block_id", String, nullable=True),
    Column("user_id", String, nullable=False),
    Column("type", String, nullable=False),
    Column("created_time", BigInteger, nullable=False),
    Column("last_time", BigInteger, nullable=False),
    Column("data", JSONB, nullable=False),
    Index("ix_page_activity_page_id_created_time", "page_id", "created_time"),
    Index("ix_page_activity_page_id_user_id_last_time", "page_id", "user_id", "last_time"),
    Index("ix_page_activity_last_time", "last_time"),
)

snapshot_bookmarks = Table(
    "snapshot_bookmarks",
    Base.metadata,
    Column("snapshot_id", String, primary_key=True),
    Column("user_id", String, primary_key=True),
    Column("name", String, nullable=False),
    Column("created_time", BigInteger, nullable=False),
)

page_views = Table(
    "page_views",
    Base.metadata,
    Column("id", String, primary_key=True),
    Column("page_id", String, nullable=False),
    Column("space_id", String, nullable=True),
    Column("user_id", String, nullable=False),
    Column("time", BigInteger, nullable=False),
    Index("ix_page_views_page_id_time", "page_id", "time"),
    Index("ix_page_views_time", "time"),
)

# 편집 활동(버전 작성자·마지막 편집 시각을 정할 때 보는 종류). "permissions"는 버전 내용과 상관없다.
EDIT_TYPES = ("created", "edited")


async def latest_snapshot(db: AsyncSession, page_id: str, *, with_data: bool = False):
    """페이지의 가장 최근 버전 줄(id, created_time[, data]) 또는 None."""
    cols = [page_snapshots.c.id, page_snapshots.c.created_time]
    if with_data:
        cols.append(page_snapshots.c.data)
    q = select(*cols).where(page_snapshots.c.page_id == page_id).order_by(page_snapshots.c.created_time.desc()).limit(1)
    return (await db.execute(q)).first()


async def last_edit_time(db: AsyncSession, page_id: str) -> int | None:
    """페이지의 마지막 편집 시각(편집 활동의 last_time 중 가장 늦은 것)."""
    q = select(func.max(page_activity.c.last_time)).where(
        page_activity.c.page_id == page_id, page_activity.c.type.in_(EDIT_TYPES))
    return (await db.execute(q)).scalar_one_or_none()


async def burst_start(db: AsyncSession, page_id: str, since: int) -> int:
    """`since`(마지막 버전) 뒤 편집 묶음이 시작된 시각. 그 전에 시작해 이어진 활동 줄은 `since`부터로 본다."""
    q = select(func.min(page_activity.c.created_time)).where(
        page_activity.c.page_id == page_id, page_activity.c.type.in_(EDIT_TYPES), page_activity.c.last_time > since)
    first = (await db.execute(q)).scalar_one_or_none()
    return max(first, since) if first is not None else since


async def authors_since(db: AsyncSession, page_id: str, since: int) -> list[str]:
    """`since` 뒤에 그 페이지를 편집한 사람들(편집 활동 기준, 먼저 편집한 사람부터)."""
    q = (
        select(page_activity.c.user_id, func.min(page_activity.c.created_time).label("first"))
        .where(page_activity.c.page_id == page_id, page_activity.c.type.in_(EDIT_TYPES), page_activity.c.last_time > since)
        .group_by(page_activity.c.user_id)
        .order_by("first")
    )
    return [r.user_id for r in (await db.execute(q)).all()]
