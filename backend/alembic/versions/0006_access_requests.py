"""access_requests: 접근 요청(이번에는 닫힌 팀스페이스 참여 요청, 댓글·알림 계획 Task 9)

Revision ID: 0006_comments_access_requests
Revises: 0005_comments_notif_idx
Create Date: 2026-12-01
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006_comments_access_requests"
down_revision: Union[str, None] = "0005_comments_notif_idx"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "access_requests",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("target_id", sa.String(), nullable=False),
        sa.Column("space_id", sa.String(), nullable=True),
        sa.Column("requester_id", sa.String(), nullable=False),
        sa.Column("message", sa.String(), nullable=True),
        sa.Column("role", sa.String(), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("created_time", sa.BigInteger(), nullable=False),
        sa.Column("resolved_by", sa.String(), nullable=True),
        sa.Column("resolved_time", sa.BigInteger(), nullable=True),
        sa.Column("data", postgresql.JSONB(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_access_requests_target_status", "access_requests", ["target_id", "status"])
    op.create_index("ix_access_requests_requester", "access_requests", ["requester_id", "kind", "target_id"])


def downgrade() -> None:
    op.drop_index("ix_access_requests_requester", table_name="access_requests")
    op.drop_index("ix_access_requests_target_status", table_name="access_requests")
    op.drop_table("access_requests")
