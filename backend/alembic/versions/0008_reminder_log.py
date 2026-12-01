"""reminder_log: 이미 보낸 리마인더 기록(댓글·알림 계획 Task 11)

Revision ID: 0008_comments_reminder_log
Revises: 0007_comments_scheduled_jobs
Create Date: 2026-12-01
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0008_comments_reminder_log"
down_revision: Union[str, None] = "0007_comments_scheduled_jobs"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "reminder_log",
        sa.Column("key", sa.String(), nullable=False),
        sa.Column("fire_at", sa.BigInteger(), nullable=False),
        sa.Column("fired_time", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("key", "fire_at"),
    )


def downgrade() -> None:
    op.drop_table("reminder_log")
