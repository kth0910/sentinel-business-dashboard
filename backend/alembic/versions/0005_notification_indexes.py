"""notification_indexes: 받은 편지함·구독 조회용 부분 색인(댓글·알림 계획 Task 1)

Revision ID: 0005_comments_notif_idx
Revises: 0004
Create Date: 2026-12-01
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0005_comments_notif_idx"
down_revision: Union[str, None] = "0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "CREATE INDEX ix_records_notification_user ON records ((data->>'user_id'), space_id) WHERE tbl = 'notification'"
    )
    op.execute("CREATE INDEX ix_records_follow_page ON records ((data->>'navigable_block_id')) WHERE tbl = 'follow'")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_records_follow_page")
    op.execute("DROP INDEX IF EXISTS ix_records_notification_user")
