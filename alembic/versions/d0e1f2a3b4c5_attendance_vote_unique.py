"""attendance_vote 1인 1표 — 중복 정리 후 (match_id, kakao_id) UNIQUE

라우터는 "있으면 갱신, 없으면 INSERT" 를 했지만 SELECT 와 INSERT 사이가 비어 있어,
같은 사람의 요청 두 개가 동시에 오면(더블탭) 둘 다 "없음"을 보고 행을 두 개 만들었다
(2026-12-05 경기에서 실제로 같은 계정 행 2개가 1ms 차이로 생겼다).

중복은 **가장 최근 행(최대 id)만 남기고** 삭제한다 — 마지막 요청이 사용자가 의도한 응답이다.

Revision ID: d0e1f2a3b4c5
Revises: c9d0e1f2a3b4
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d0e1f2a3b4c5"
down_revision: Union[str, None] = "c9d0e1f2a3b4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_CONSTRAINT = "uq_attendance_vote_match_kakao"


def upgrade() -> None:
    conn = op.get_bind()

    dupes = conn.execute(sa.text("""
        SELECT count(*) FROM attendance_vote a
        WHERE a.id < (
            SELECT max(x.id) FROM attendance_vote x
            WHERE x.match_id IS NOT DISTINCT FROM a.match_id
              AND x.kakao_id IS NOT DISTINCT FROM a.kakao_id
        )
    """)).scalar_one()

    conn.execute(sa.text("""
        DELETE FROM attendance_vote a
        WHERE a.id < (
            SELECT max(x.id) FROM attendance_vote x
            WHERE x.match_id IS NOT DISTINCT FROM a.match_id
              AND x.kakao_id IS NOT DISTINCT FROM a.kakao_id
        )
    """))
    print(f"[attendance_vote] 중복 {dupes}건 정리 (최신 행 유지)")

    op.create_unique_constraint(_CONSTRAINT, "attendance_vote", ["match_id", "kakao_id"])


def downgrade() -> None:
    # 제약만 되돌린다. 정리된 중복 행은 복구하지 않는다.
    op.drop_constraint(_CONSTRAINT, "attendance_vote", type_="unique")
