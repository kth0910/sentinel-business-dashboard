"""search_index

Revision ID: 0009_search_index
Revises: 0008_comments_reminder_log
Create Date: 2026-12-01

기존 블록의 색인 줄은 마이그레이션 뒤 `python -m app.cli reindex-search`로 채운다
(여기서 앱 코드를 불러 채우면 앱 코드가 바뀔 때 옛 마이그레이션이 깨진다).
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0009_search_index"
down_revision: Union[str, None] = "0008_comments_reminder_log"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    if not bind.execute(sa.text("SELECT 1 FROM pg_available_extensions WHERE name = 'pg_trgm'")).first():
        raise RuntimeError(
            "PostgreSQL 확장 pg_trgm이 없습니다. DB 서버에 contrib 패키지(예: postgresql17-contrib)를 설치한 뒤 다시 실행하세요."
        )
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.create_table(
        "search_index",
        sa.Column("block_id", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("space_id", sa.String(), nullable=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("block_id", "kind"),
    )
    op.create_index("ix_search_index_space_id", "search_index", ["space_id"])
    op.execute("CREATE INDEX ix_search_index_text_trgm ON search_index USING gin (text gin_trgm_ops)")
    op.execute(
        "CREATE INDEX ix_records_page_visit_user ON records ((data->>'user_id'), space_id) WHERE tbl = 'page_visit'"
    )


def downgrade() -> None:
    # 확장은 남긴다(다른 객체가 쓸 수 있고, 지우는 데도 권한이 필요하다)
    op.execute("DROP INDEX IF EXISTS ix_records_page_visit_user")
    op.drop_index("ix_search_index_text_trgm", table_name="search_index")
    op.drop_index("ix_search_index_space_id", table_name="search_index")
    op.drop_table("search_index")
