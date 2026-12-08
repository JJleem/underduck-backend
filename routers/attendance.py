from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import schemas
from db.connection import get_db
from db.models import AttendanceVote, Match, PushSubscription
from deps import Caller, caller, effective_kakao_id, require_admin, require_underduck
from naming import resolve_name

router = APIRouter(
    prefix="/api/underduck/attendance",
    tags=["attendance"],
    dependencies=[Depends(require_underduck)],
)


@router.get("", response_model=list[schemas.AttendanceOut])
def list_attendance(match_id: int | None = None, db: Session = Depends(get_db)):
    stmt = select(AttendanceVote).order_by(AttendanceVote.id)
    if match_id is not None:
        stmt = stmt.where(AttendanceVote.match_id == match_id)
    return db.scalars(stmt).all()


@router.post("", response_model=schemas.AttendanceOut)
def upsert_attendance(
    body: schemas.AttendanceUpsert,
    c: Caller = Depends(caller),
    db: Session = Depends(get_db),
):
    # (match_id, kakao_id) 기준 upsert. 신원 헤더가 오면 남의 응답을 못 바꾸도록 강제.
    kakao_id = effective_kakao_id(c, body.kakao_id)
    nickname = resolve_name(db, body.nickname.strip())
    row = _find_vote(db, body.match_id, kakao_id)
    if row is None:
        # 같은 사람 요청 두 개가 동시에 오면(더블탭) 둘 다 "없음"을 보고 INSERT 한다.
        # uq_attendance_vote_match_kakao 가 두 번째를 막으면 먼저 들어간 행을 갱신한다.
        try:
            with db.begin_nested():
                row = AttendanceVote(
                    match_id=body.match_id,
                    kakao_id=kakao_id,
                    nickname=nickname,
                    response=body.response,
                    timestamp=datetime.now(timezone.utc),
                )
                db.add(row)
        except IntegrityError:
            row = _find_vote(db, body.match_id, kakao_id)
            _apply_vote(row, nickname, body.response)
    else:
        _apply_vote(row, nickname, body.response)

    # 투표 변경 시 matches.attendees(엔트리) 실시간 반영
    _sync_attendees(body.match_id, db)

    db.commit()
    db.refresh(row)
    return row


def _find_vote(db: Session, match_id: int, kakao_id: str):
    return db.scalar(
        select(AttendanceVote).where(
            AttendanceVote.match_id == match_id,
            AttendanceVote.kakao_id == kakao_id,
        )
    )


def _apply_vote(row: AttendanceVote, nickname: str, response: str):
    # timestamp 는 **응답이 실제로 바뀔 때만** 갱신한다.
    # 화면은 이 값으로 명단을 정렬하는데(참석 누른 순서), 같은 항목을 다시 눌렀다고
    # 시각이 밀리면 이미 손 든 사람이 맨 뒤로 간다.
    if row.response != response:
        row.timestamp = datetime.now(timezone.utc)
    row.nickname = nickname
    row.response = response


def _sync_attendees(match_id: int, db: Session):
    """해당 match의 '참석' 투표자 닉네임을 matches.attendees에 동기화."""
    m = db.get(Match, match_id)
    if m is None:
        return
    rows = db.scalars(
        select(AttendanceVote)
        .where(
            AttendanceVote.match_id == match_id,
            AttendanceVote.response == "참석",
        )
        # 화면 명단과 같은 순서로 — 참석을 누른 시각이 곧 엔트리 순서다.
        .order_by(AttendanceVote.timestamp, AttendanceVote.id)
    ).all()
    m.attendees = ",".join(r.nickname.strip() for r in rows if r.nickname)


@router.post("/{match_id}/finalize", dependencies=[Depends(require_admin)])
def finalize_attendance(match_id: int, db: Session = Depends(get_db)):
    # "참석" 응답자 닉네임을 모아 matches.attendees(L) + attendance_status="마감" 기록
    rows = db.scalars(
        select(AttendanceVote).where(
            AttendanceVote.match_id == match_id, AttendanceVote.response == "참석"
        )
    ).all()
    attendees = ",".join(r.nickname.strip() for r in rows if r.nickname)
    m = db.get(Match, match_id)
    if m is None:
        raise HTTPException(status_code=404, detail="match not found")
    m.attendees = attendees
    m.attendance_status = "마감"
    db.commit()
    return {"attendees": attendees}


@router.get("/{match_id}/reminder-targets", dependencies=[Depends(require_admin)])
def reminder_targets(match_id: int, db: Session = Depends(get_db)):
    """투표 리마인드를 받을 구독 — 아직 안 정한 사람(미투표 · 미정)의 폰.

    주인을 모르는 구독(배포 뒤 앱을 안 연 폰)도 포함한다. 앱을 오래 안 연 사람일수록
    투표를 안 했을 가능성이 크고, 리마인드가 제일 필요한 사람이다.
    실제 발송(web-push)은 VAPID 키가 있는 프론트가 한다.
    """
    decided = select(AttendanceVote.kakao_id).where(
        AttendanceVote.match_id == match_id,
        AttendanceVote.kakao_id.is_not(None),
        AttendanceVote.response.in_(("참석", "불참")),
    )
    subs = db.scalars(
        select(PushSubscription).where(
            PushSubscription.kakao_id.is_(None) | PushSubscription.kakao_id.not_in(decided)
        )
    ).all()
    return {
        "subscriptions": [{"endpoint": s.endpoint, "p256dh": s.p256dh, "auth": s.auth} for s in subs],
    }


@router.patch("/{match_id}/status", dependencies=[Depends(require_admin)])
def set_status(match_id: int, body: schemas.AttendanceStatus, db: Session = Depends(get_db)):
    m = db.get(Match, match_id)
    if m is None:
        raise HTTPException(status_code=404, detail="match not found")
    m.attendance_status = body.status
    db.commit()
    return {"match_id": match_id, "attendance_status": body.status}
