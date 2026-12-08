"""video_mark — 경기 영상 골 장면 표시

Revision ID: a4b5c6d7e8f9
Revises: f3a4b5c6d7e8
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a4b5c6d7e8f9"
down_revision: Union[str, None] = "f3a4b5c6d7e8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "video_mark",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("match_id", sa.Integer, nullable=False),
        sa.Column("video_id", sa.String(20), nullable=False),
        sa.Column("at_sec", sa.Integer, nullable=False),
        sa.Column("scorer", sa.String(50), nullable=True),
        sa.Column("kakao_id", sa.String(64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_video_mark_match_id", "video_mark", ["match_id"])


def downgrade() -> None:
    op.drop_index("ix_video_mark_match_id", "video_mark")
    op.drop_table("video_mark")
