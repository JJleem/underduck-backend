from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from sqlalchemy import select, update
from sqlalchemy.orm import Session

import schemas
from db.connection import get_db
from db.models import AttendanceVote, Lineup, Match, PushSubscription
from deps import require_admin, require_underduck

router = APIRouter(
    prefix="/api/underduck/lineup",
    tags=["lineup"],
    dependencies=[Depends(require_underduck)],
)


@router.get("", response_model=list[schemas.LineupOut])
def list_lineup(match_id: int | None = None, db: Session = Depends(get_db)):
    stmt = select(Lineup).order_by(Lineup.id)
    if match_id is not None:
        stmt = stmt.where(Lineup.match_id == match_id)
    return db.scalars(stmt).all()


@router.put("", dependencies=[Depends(require_admin)])
def upsert_lineup(body: schemas.LineupUpsert, db: Session = Depends(get_db)):
    players = [p for p in body.players if p]
    subs = [s for s in body.subs if s]
    is_empty = not players and not subs and not body.substitutions

    row = db.scalar(
        select(Lineup).where(Lineup.match_id == body.match_id, Lineup.quarter == body.quarter)
    )
    # 비어있으면 삭제(프론트 writeLineup 시맨틱)
    if is_empty:
        if row is not None:
            db.delete(row)
            db.commit()
        return {"deleted": row is not None}

    if row is None:
        row = Lineup(match_id=body.match_id, quarter=body.quarter)
        db.add(row)
    row.formation = body.formation
    row.players = body.players
    row.subs = body.subs
    row.substitutions = body.substitutions
    row.positions = body.positions
    row.tactic = body.tactic
    row.instructions = body.instructions
    db.commit()
    db.refresh(row)
    return schemas.LineupOut.model_validate(row)


FULL_QUARTERS = {"1Q", "2Q", "3Q", "4Q"}


@router.post("/{match_id}/notify-claim", dependencies=[Depends(require_admin)])
def claim_lineup_notice(match_id: int, db: Session = Depends(get_db)):
    """라인업 알림을 보낼 차례면 '보냄'으로 표시하고 받을 사람(참석 투표자)의 구독을 돌려준다.

    보낼 차례 = 예정 경기 + 1Q~4Q 가 모두 저장됨 + 아직 안 보냄.
    표시는 조건부 UPDATE 한 번이라, 운영진 둘이 동시에 마지막 쿼터를 저장해도 한 번만 나간다.
    실제 발송(web-push)은 VAPID 키가 있는 프론트가 한다.
    """
    quarters = {(q or "").strip() for q in db.scalars(select(Lineup.quarter).where(Lineup.match_id == match_id))}
    if not FULL_QUARTERS <= quarters:
        return {"claimed": False, "reason": "incomplete", "subscriptions": []}

    claimed = db.execute(
        update(Match)
        .where(
            Match.match_id == match_id,
            Match.result == "예정",
            Match.lineup_notified_at.is_(None),
        )
        .values(lineup_notified_at=datetime.now(timezone.utc))
    ).rowcount == 1
    if not claimed:
        db.rollback()
        return {"claimed": False, "reason": "already_or_not_upcoming", "subscriptions": []}

    voters = select(AttendanceVote.kakao_id).where(
        AttendanceVote.match_id == match_id, AttendanceVote.response == "참석"
    )
    subs = db.scalars(select(PushSubscription).where(PushSubscription.kakao_id.in_(voters))).all()
    match = db.get(Match, match_id)
    db.commit()
    return {
        "claimed": True,
        "match": {"date": match.date, "opponent": match.opponent} if match else None,
        "subscriptions": [{"endpoint": s.endpoint, "p256dh": s.p256dh, "auth": s.auth} for s in subs],
    }
