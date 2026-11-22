"""roster.kit — 선수 사진 유니폼(하계/동계) 본인 선택

Revision ID: c9d0e1f2a3b4
Revises: b8c9d0e1f2a3

NULL = 자동(동계 사진이 있으면 동계, 없으면 하계). 기존 행은 전부 NULL.
"""
from alembic import op
import sqlalchemy as sa

revision = "c9d0e1f2a3b4"
down_revision = "b8c9d0e1f2a3"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("roster", sa.Column("kit", sa.String(10)))


def downgrade():
    op.drop_column("roster", "kit")
