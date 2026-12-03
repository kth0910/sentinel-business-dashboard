"""사내 사용 통계(날짜·사람·이벤트별 횟수)

Revision ID: 0015_usage_daily
Revises: 0014_templates_automations
Create Date: 2026-12-03
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0015_usage_daily"
down_revision: Union[str, None] = "0014_templates_automations"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "usage_daily",
        sa.Column("day", sa.String(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("event", sa.String(), nullable=False),
        sa.Column("count", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("day", "user_id", "event"),
    )


def downgrade() -> None:
    op.drop_table("usage_daily")
