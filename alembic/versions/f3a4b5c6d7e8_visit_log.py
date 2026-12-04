"""visit_log — 앱 방문 기록(화면을 열 때마다 한 줄)

Revision ID: f3a4b5c6d7e8
Revises: e2f3a4b5c6d7
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "f3a4b5c6d7e8"
down_revision: Union[str, None] = "e2f3a4b5c6d7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "visit_log",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("kakao_id", sa.String(64), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("path", sa.String(300), nullable=False),
        sa.Column("standalone", sa.Boolean, nullable=True),
        sa.Column("push", sa.String(16), nullable=True),
    )
    op.create_index("ix_visit_log_kakao_id", "visit_log", ["kakao_id"])
    op.create_index("ix_visit_log_at", "visit_log", ["at"])


def downgrade() -> None:
    op.drop_index("ix_visit_log_at", "visit_log")
    op.drop_index("ix_visit_log_kakao_id", "visit_log")
    op.drop_table("visit_log")
