"""경기 영상 골 장면 표시.

누구나(로그인한 회원) 남길 수 있고, 지우는 건 남긴 사람·운영진만.
kakao_id 는 응답에 싣지 않는다 — 프론트에는 `mine` 만 준다.
같은 영상의 거의 같은 시각(±5초)에 이미 표시가 있으면 새로 만들지 않는다(둘이 동시에 누르는 경우).
"""
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

import schemas
from db.connection import get_db
from db.models import VideoMark
from deps import Caller, assert_owner_or_admin, caller, require_underduck

router = APIRouter(
    prefix="/api/underduck/video-marks",
    tags=["video-marks"],
    dependencies=[Depends(require_underduck)],
)

NEAR_SEC = 5


def _out(m: VideoMark, c: Caller) -> schemas.VideoMarkOut:
    return schemas.VideoMarkOut(
        id=m.id, match_id=m.match_id, video_id=m.video_id, at_sec=m.at_sec, scorer=m.scorer,
        mine=bool(c.kakao_id) and m.kakao_id == c.kakao_id,
    )


@router.get("", response_model=list[schemas.VideoMarkOut])
def list_marks(match_id: int | None = None, c: Caller = Depends(caller), db: Session = Depends(get_db)):
    q = select(VideoMark).order_by(VideoMark.match_id, VideoMark.video_id, VideoMark.at_sec)
    if match_id is not None:
        q = q.where(VideoMark.match_id == match_id)
    return [_out(m, c) for m in db.scalars(q).all()]


@router.post("", response_model=schemas.VideoMarkOut)
def add_mark(body: schemas.VideoMarkCreate, c: Caller = Depends(caller), db: Session = Depends(get_db)):
    if c.is_identified and not c.kakao_id:
        raise HTTPException(status_code=403, detail="Forbidden")
    near = db.scalar(
        select(VideoMark).where(
            VideoMark.video_id == body.video_id,
            VideoMark.at_sec.between(body.at_sec - NEAR_SEC, body.at_sec + NEAR_SEC),
        )
    )
    if near is not None:
        if body.scorer and not near.scorer:
            near.scorer = body.scorer.strip() or None
            db.commit()
        return _out(near, c)
    m = VideoMark(
        match_id=body.match_id,
        video_id=body.video_id,
        at_sec=body.at_sec,
        scorer=(body.scorer or "").strip() or None,
        kakao_id=c.kakao_id,
        created_at=datetime.now(timezone.utc),
    )
    db.add(m)
    db.commit()
    db.refresh(m)
    return _out(m, c)


@router.delete("/{mark_id}", status_code=204)
def delete_mark(mark_id: int, c: Caller = Depends(caller), db: Session = Depends(get_db)):
    m = db.get(VideoMark, mark_id)
    if m is None:
        raise HTTPException(status_code=404, detail="not found")
    assert_owner_or_admin(c, m.kakao_id)
    db.delete(m)
    db.commit()
    return Response(status_code=204)
