"""템플릿 갤러리 추가·평가 기록, 자동화 실행 기록

Revision ID: 0015_templates_automations
Revises: 0012_file_refs
Create Date: 2026-12-02

template_adds: 템플릿을 추가·적용할 때마다 한 줄(갤러리의 추가 수, 마켓플레이스 › 추가함).
template_reviews: 템플릿 평가(사람마다 하나).
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0015_templates_automations"
down_revision: Union[str, None] = "0012_file_refs"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "template_adds",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("template_id", sa.String(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("space_id", sa.String(), nullable=True),
        sa.Column("page_id", sa.String(), nullable=True),
        sa.Column("time", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_template_adds_template", "template_adds", ["template_id"])
    op.create_index("ix_template_adds_user", "template_adds", ["user_id", "time"])
    op.create_table(
        "template_reviews",
        sa.Column("template_id", sa.String(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("rating", sa.Integer(), nullable=False),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("name", sa.Text(), nullable=True),
        sa.Column("text", sa.Text(), nullable=True),
        sa.Column("time", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("template_id", "user_id"),
    )


def downgrade() -> None:
    op.drop_table("template_reviews")
    op.drop_index("ix_template_adds_user", table_name="template_adds")
    op.drop_index("ix_template_adds_template", table_name="template_adds")
    op.drop_table("template_adds")
