"""push_subscription.kakao_id + matches.lineup_notified_at — 참석자 라인업 알림

라인업 4쿼터가 처음 다 채워지면 그 경기 "참석" 투표자에게만 알림을 보낸다.
그러려면 구독이 누구 폰인지(kakao_id) 알아야 하고, 경기당 한 번만 보내려면 보낸 기록이 필요하다.

이미 라인업이 다 찬 경기는 **보낸 것으로 표시**한다. 안 그러면 배포 뒤 누군가 옛 경기
라인업을 고치는 순간 그 경기 참석자에게 뒤늦은 알림이 간다.

Revision ID: e2f3a4b5c6d7
Revises: d0e1f2a3b4c5
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "e2f3a4b5c6d7"
down_revision: Union[str, None] = "d0e1f2a3b4c5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("push_subscription", sa.Column("kakao_id", sa.String(64), nullable=True))
    op.create_index("ix_push_subscription_kakao_id", "push_subscription", ["kakao_id"])
    op.add_column("matches", sa.Column("lineup_notified_at", sa.DateTime(timezone=True), nullable=True))

    marked = op.get_bind().execute(sa.text("""
        UPDATE matches SET lineup_notified_at = now()
        WHERE match_id IN (
            SELECT match_id FROM lineup
            WHERE quarter IN ('1Q', '2Q', '3Q', '4Q')
            GROUP BY match_id
            HAVING count(DISTINCT quarter) = 4
        )
    """)).rowcount
    print(f"[lineup_notified_at] 이미 라인업이 다 찬 경기 {marked}개를 보낸 것으로 표시")


def downgrade() -> None:
    op.drop_column("matches", "lineup_notified_at")
    op.drop_index("ix_push_subscription_kakao_id", table_name="push_subscription")
    op.drop_column("push_subscription", "kakao_id")
