"""files

Revision ID: 0011_files
Revises: 0010_search_block_links
Create Date: 2026-12-02

업로드 파일 메타데이터 표. 바이트는 디스크 `<UPLOAD_DIR>/<id 앞 2글자>/<id>`에 있다(DB에 넣지 않음).
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0011_files"
down_revision: Union[str, None] = "0010_search_block_links"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "files",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("space_id", sa.String(), nullable=True),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("mime", sa.String(), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("created_time", sa.BigInteger(), nullable=False),
        sa.Column("private", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("render", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_files_user_id", "files", ["user_id"])
    op.create_index("ix_files_created_time", "files", ["created_time"])


def downgrade() -> None:
    op.drop_index("ix_files_created_time", table_name="files")
    op.drop_index("ix_files_user_id", table_name="files")
    op.drop_table("files")
