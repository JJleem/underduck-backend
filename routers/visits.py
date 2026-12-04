"""앱 방문 기록. 프론트가 화면을 열 때마다 한 줄 남긴다.

조회 엔드포인트는 일부러 없다 — 운영자가 DB 에서 직접 본다(화면에 노출하지 않기로 함).
신원 헤더가 없는 요청(로그인 전·레거시)은 조용히 버린다.
"""
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

import schemas
from db.connection import get_db
from db.models import VisitLog
from deps import Caller, caller, require_underduck

router = APIRouter(
    prefix="/api/underduck/visits",
    tags=["visits"],
    dependencies=[Depends(require_underduck)],
)


@router.post("", status_code=204)
def add_visit(
    body: schemas.VisitCreate,
    c: Caller = Depends(caller),
    db: Session = Depends(get_db),
):
    if c.kakao_id:
        db.add(VisitLog(
            kakao_id=c.kakao_id,
            at=datetime.now(timezone.utc),
            kind=body.kind,
            path=body.path,
            standalone=body.standalone,
            push=body.push,
        ))
        db.commit()
    return Response(status_code=204)
