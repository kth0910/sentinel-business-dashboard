"""page_history

Revision ID: 0013_page_history
Revises: 0012_file_refs
Create Date: 2026-12-02

페이지 기록(레코드가 아님): 버전(page_snapshots), 편집·공유 변경 활동(page_activity), 사람별 버전 이름
(snapshot_bookmarks), 조회 기록(page_views). 쓰는 곳은 app.history 패키지뿐이다.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0013_page_history"
down_revision: Union[str, None] = "0012_file_refs"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "page_snapshots",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("page_id", sa.String(), nullable=False),
        sa.Column("space_id", sa.String(), nullable=True),
        sa.Column("created_time", sa.BigInteger(), nullable=False),
        sa.Column("author_ids", postgresql.JSONB(), nullable=False),
        sa.Column("data", postgresql.JSONB(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_page_snapshots_page_id_created_time", "page_snapshots", ["page_id", "created_time"])
    op.create_table(
        "page_activity",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("space_id", sa.String(), nullable=True),
        sa.Column("page_id", sa.String(), nullable=False),
        sa.Column("block_id", sa.String(), nullable=True),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("type", sa.String(), nullable=False),
        sa.Column("created_time", sa.BigInteger(), nullable=False),
        sa.Column("last_time", sa.BigInteger(), nullable=False),
        sa.Column("data", postgresql.JSONB(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_page_activity_page_id_created_time", "page_activity", ["page_id", "created_time"])
    op.create_index("ix_page_activity_page_id_user_id_last_time", "page_activity", ["page_id", "user_id", "last_time"])
    op.create_index("ix_page_activity_last_time", "page_activity", ["last_time"])
    op.create_table(
        "snapshot_bookmarks",
        sa.Column("snapshot_id", sa.String(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("created_time", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("snapshot_id", "user_id"),
    )
    op.create_table(
        "page_views",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("page_id", sa.String(), nullable=False),
        sa.Column("space_id", sa.String(), nullable=True),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("time", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_page_views_page_id_time", "page_views", ["page_id", "time"])
    op.create_index("ix_page_views_time", "page_views", ["time"])


def downgrade() -> None:
    op.drop_index("ix_page_views_time", table_name="page_views")
    op.drop_index("ix_page_views_page_id_time", table_name="page_views")
    op.drop_table("page_views")
    op.drop_table("snapshot_bookmarks")
    op.drop_index("ix_page_activity_last_time", table_name="page_activity")
    op.drop_index("ix_page_activity_page_id_user_id_last_time", table_name="page_activity")
    op.drop_index("ix_page_activity_page_id_created_time", table_name="page_activity")
    op.drop_table("page_activity")
    op.drop_index("ix_page_snapshots_page_id_created_time", table_name="page_snapshots")
    op.drop_table("page_snapshots")
