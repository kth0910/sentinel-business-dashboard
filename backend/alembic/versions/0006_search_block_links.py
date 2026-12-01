"""search_block_links

Revision ID: 0006_search_block_links
Revises: 0005_search_index
Create Date: 2026-12-01

백링크·동기화 블록 참조 표. 기존 블록의 줄은 `python -m app.cli reindex-search`로 채운다.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0006_search_block_links"
down_revision: Union[str, None] = "0005_search_index"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "block_links",
        sa.Column("block_id", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("target_id", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("block_id", "kind", "target_id"),
    )
    op.create_index("ix_block_links_target", "block_links", ["target_id", "kind"])


def downgrade() -> None:
    op.drop_index("ix_block_links_target", table_name="block_links")
    op.drop_table("block_links")
