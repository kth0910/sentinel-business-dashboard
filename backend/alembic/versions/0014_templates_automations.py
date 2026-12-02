"""템플릿 갤러리 추가·평가 기록, 자동화 실행 기록

Revision ID: 0014_templates_automations
Revises: 0013_page_history
Create Date: 2026-12-02

template_adds: 템플릿을 추가·적용할 때마다 한 줄(갤러리의 추가 수, 마켓플레이스 › 추가함).
template_reviews: 템플릿 평가(사람마다 하나).
automation_runs: 데이터베이스 자동화 실행 기록(자동화마다 최근 100개).
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0014_templates_automations"
down_revision: Union[str, None] = "0013_page_history"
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
    op.create_table(
        "automation_runs",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("automation_id", sa.String(), nullable=False),
        sa.Column("time", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("page_id", sa.String(), nullable=True),
        sa.Column("step_id", sa.String(), nullable=True),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("duration_ms", sa.BigInteger(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_automation_runs_automation", "automation_runs", ["automation_id", "time"])


def downgrade() -> None:
    op.drop_index("ix_automation_runs_automation", table_name="automation_runs")
    op.drop_table("automation_runs")
    op.drop_table("template_reviews")
    op.drop_index("ix_template_adds_user", table_name="template_adds")
    op.drop_index("ix_template_adds_template", table_name="template_adds")
    op.drop_table("template_adds")
