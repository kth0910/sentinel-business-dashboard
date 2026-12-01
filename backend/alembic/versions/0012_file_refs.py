"""file_refs

Revision ID: 0012_file_refs
Revises: 0011_files
Create Date: 2026-12-02

파일 참조 표: 레코드에 한 번이라도 들어간 `/files/<id>` 주소(파일, 레코드 표, 레코드 ID, 속성 ID). 쌓기만 한다.
내려받기 권한은 이 표에 적힌 레코드를 지금 읽을 수 있는지로 정한다. 기존 레코드의 참조는
`python -m app.cli files-reindex`로 채운다.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0012_file_refs"
down_revision: Union[str, None] = "0011_files"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "file_refs",
        sa.Column("file_id", sa.String(), nullable=False),
        sa.Column("tbl", sa.String(), nullable=False),
        sa.Column("record_id", sa.String(), nullable=False),
        sa.Column("prop_id", sa.String(), nullable=False),
        sa.Column("space_id", sa.String(), nullable=True),
        sa.Column("created_time", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("file_id", "tbl", "record_id", "prop_id"),
    )
    op.create_index("ix_file_refs_tbl_record_id", "file_refs", ["tbl", "record_id"])
    op.create_index("ix_file_refs_file_id_created_time", "file_refs", ["file_id", "created_time"])


def downgrade() -> None:
    op.drop_index("ix_file_refs_file_id_created_time", table_name="file_refs")
    op.drop_index("ix_file_refs_tbl_record_id", table_name="file_refs")
    op.drop_table("file_refs")
