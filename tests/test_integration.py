"""전 도메인 통합 테스트: 앱 전체를 SQLite in-memory로 띄워 실제 HTTP로 CRUD 검증.

get_db 만 SQLite 세션으로 오버라이드한다(인증/라우팅/스키마/비즈니스로직은 실제 코드 경로).
"""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from db.connection import Base, get_db
from main import app
from routers.lounge import ANON_NAMES, _alias_pool

H = {"X-Underduck-Secret": "test-secret"}


@pytest.fixture()
def client():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    TestingSession = sessionmaker(bind=engine)
    app.dependency_overrides[get_db] = lambda: TestingSession()
    yield TestClient(app)
    app.dependency_overrides.clear()


def _make_match(client):
    r = client.post("/api/underduck/matches", headers=H, json={
        "date": "2026-06-01", "time": "10:00", "location": "구장",
        "opponent": "상대팀", "type": "리그",
    })
    assert r.status_code == 201, r.text
    return r.json()["match_id"]


def test_auth_blocks_every_domain(client):
    # 헤더 없으면 전부 차단. 같은 IP에서 실패가 쌓이면 401 → 429(브루트포스 스로틀)로 바뀐다.
    for path in ["/matches", "/mom-vote", "/vote-comment", "/attendance",
                 "/featured", "/push", "/roster", "/stats", "/notice",
                 "/lineup", "/feedback", "/users", "/media"]:
        assert client.get(f"/api/underduck{path}").status_code in (401, 429), path


def test_matches_crud_and_photos(client):
    mid = _make_match(client)
    assert mid == 0  # 첫 경기 = 0-based

    r = client.patch(f"/api/underduck/matches/{mid}", headers=H, json={
        "our_score": 3, "their_score": 1, "result": "승",
        "goals": "홍길동,홍길동,김철수", "assists": "박영희,,", "mom": "홍길동",
    })
    assert r.status_code == 200 and r.json()["our_score"] == 3

    # 사진 추가/중복무시/삭제
    client.post(f"/api/underduck/matches/{mid}/photos", headers=H,
                json={"urls": ["a.jpg", "a.jpg", "b.jpg"]})
    r = client.get(f"/api/underduck/matches/{mid}", headers=H)
    assert r.json()["photos"] == "a.jpg,b.jpg"
    r = client.request("DELETE", f"/api/underduck/matches/{mid}/photos",
                       headers=H, json={"url": "a.jpg"})
    assert r.json()["photos"] == "b.jpg"

    # 최대 5장 초과 거부
    over = client.post(f"/api/underduck/matches/{mid}/photos", headers=H,
                       json={"urls": ["c", "d", "e", "f", "g"]})
    assert over.status_code == 400

    assert client.get("/api/underduck/matches/999", headers=H).status_code == 404


def test_roster(client):
    r = client.post("/api/underduck/roster", headers=H, json={
        "no": "7", "name": "홍길동", "pos": "FW", "status": "활동"})
    assert r.status_code == 201
    assert len(client.get("/api/underduck/roster", headers=H).json()) == 1


def test_attendance_finalize(client):
    mid = _make_match(client)
    client.post("/api/underduck/attendance", headers=H, json={
        "match_id": mid, "kakao_id": "k1", "nickname": "홍길동", "response": "참석"})
    # upsert: 같은 (match,kakao) 다시 → 갱신
    client.post("/api/underduck/attendance", headers=H, json={
        "match_id": mid, "kakao_id": "k1", "nickname": "홍길동", "response": "불참"})
    client.post("/api/underduck/attendance", headers=H, json={
        "match_id": mid, "kakao_id": "k2", "nickname": "김철수", "response": "참석"})
    rows = client.get(f"/api/underduck/attendance?match_id={mid}", headers=H).json()
    assert len(rows) == 2  # k1은 upsert로 1건 유지

    fin = client.post(f"/api/underduck/attendance/{mid}/finalize", headers=H).json()
    assert fin["attendees"] == "김철수"  # 참석자만
    m = client.get(f"/api/underduck/matches/{mid}", headers=H).json()
    assert m["attendance_status"] == "마감" and m["attendees"] == "김철수"

    st = client.patch(f"/api/underduck/attendance/{mid}/status", headers=H,
                      json={"status": "진행중"})
    assert st.json()["attendance_status"] == "진행중"


def test_mom_vote(client):
    client.post("/api/underduck/mom-vote", headers=H, json={
        "match_id": 0, "voter_name": "a", "voted_for": "홍길동", "vote_type": "공격"})
    client.post("/api/underduck/mom-vote", headers=H, json={
        "match_id": 0, "voter_name": "a", "voted_for": "박영희", "vote_type": "수비"})
    assert len(client.get("/api/underduck/mom-vote?match_id=0", headers=H).json()) == 2
    # vote_type 지정 삭제
    d = client.request("DELETE", "/api/underduck/mom-vote", headers=H,
                       json={"match_id": 0, "voter_name": "a", "vote_type": "공격"})
    assert d.json()["deleted"] == 1
    assert len(client.get("/api/underduck/mom-vote", headers=H).json()) == 1


def test_vote_comment(client):
    r = client.post("/api/underduck/vote-comment", headers=H, json={
        "match_id": 0, "kakao_id": "k1", "nickname": "홍", "message": "굿"})
    cid = r.json()["id"]
    assert client.get("/api/underduck/vote-comment", headers=H).json()[0]["message"] == "굿"
    assert client.delete(f"/api/underduck/vote-comment/{cid}", headers=H).json()["deleted"] == 1


def test_featured(client):
    r = client.put("/api/underduck/featured", headers=H, json={
        "player_name": "홍길동", "title_ids": ["t1", "t2"]})
    assert r.json()["title_id1"] == "t1" and r.json()["title_id3"] is None
    # 같은 선수 갱신
    client.put("/api/underduck/featured", headers=H, json={
        "player_name": "홍길동", "title_ids": ["x"]})
    rows = client.get("/api/underduck/featured", headers=H).json()
    assert len(rows) == 1 and rows[0]["title_id1"] == "x"


def test_member_can_update_only_own_featured(client):
    # users에는 pid로 저장되고, 요청 헤더는 원본 ID여도 같은 pid로 해석된다.
    assert client.post("/api/underduck/users", headers=H, json={
        "kakao_id": "member-1", "nickname": "홍길동", "profile_image": "",
    }).status_code in (200, 201)
    member = {
        **H,
        "X-Underduck-User": "member-1",
        "X-Underduck-Role": "member",
    }

    # 본문에 남의 이름을 넣더라도 세션 사용자의 이름으로 저장된다.
    r = client.put("/api/underduck/featured", headers=member, json={
        "player_name": "다른사람", "title_ids": ["mine"],
    })
    assert r.status_code == 200, r.text
    assert r.json()["player_name"] == "홍길동"
    rows = client.get("/api/underduck/featured", headers=H).json()
    assert rows == [{
        "player_name": "홍길동",
        "title_id1": "mine",
        "title_id2": None,
        "title_id3": None,
    }]


def test_member_can_delete_only_own_feedback(client):
    for kakao_id, nickname in (("member-1", "홍길동"), ("member-2", "김철수")):
        assert client.post("/api/underduck/users", headers=H, json={
            "kakao_id": kakao_id, "nickname": nickname, "profile_image": "",
        }).status_code in (200, 201)
    mine = client.post("/api/underduck/feedback", headers={
        **H, "X-Underduck-User": "member-1", "X-Underduck-Role": "member",
    }, json={"match_id": 1, "name": "홍길동", "message": "내 댓글"}).json()

    other = {**H, "X-Underduck-User": "member-2", "X-Underduck-Role": "member"}
    assert client.delete(
        f"/api/underduck/feedback/{mine['id']}", headers=other,
    ).status_code == 403
    owner = {**H, "X-Underduck-User": "member-1", "X-Underduck-Role": "member"}
    assert client.delete(
        f"/api/underduck/feedback/{mine['id']}", headers=owner,
    ).status_code == 200


def test_push(client):
    client.post("/api/underduck/push", headers=H, json={
        "endpoint": "https://e1", "p256dh": "p", "auth": "a"})
    client.post("/api/underduck/push", headers=H, json={  # 같은 endpoint upsert
        "endpoint": "https://e1", "p256dh": "p2", "auth": "a2"})
    rows = client.get("/api/underduck/push", headers=H).json()
    assert len(rows) == 1 and rows[0]["p256dh"] == "p2"
    assert client.request("DELETE", "/api/underduck/push", headers=H,
                          json={"endpoint": "https://e1"}).json()["deleted"] == 1


def test_notice(client):
    assert client.get("/api/underduck/notice", headers=H).json() is None
    client.put("/api/underduck/notice", headers=H, json={
        "date": "2026-06-01", "title": "공지", "content": "내용", "important": True})
    n = client.get("/api/underduck/notice", headers=H).json()
    assert n["title"] == "공지" and n["important"] is True
    # 단일행 갱신(새 row 안 생김)
    client.put("/api/underduck/notice", headers=H, json={
        "date": "2026-06-02", "title": "공지2", "content": "c", "important": False})
    assert client.get("/api/underduck/notice", headers=H).json()["title"] == "공지2"


def test_lineup_upsert_and_delete(client):
    body = {"match_id": 0, "quarter": "1Q", "formation": "4-4-2",
            "players": ["p%d" % i for i in range(11)], "subs": ["s1"],
            "substitutions": [{"out": "p1", "in": "s1", "time": "60"}]}
    client.put("/api/underduck/lineup", headers=H, json=body)
    rows = client.get("/api/underduck/lineup?match_id=0", headers=H).json()
    assert len(rows) == 1 and rows[0]["formation"] == "4-4-2"
    assert rows[0]["substitutions"][0]["in"] == "s1"
    # 빈 라인업 → 삭제 시맨틱
    empty = {"match_id": 0, "quarter": "1Q", "formation": "", "players": [],
             "subs": [], "substitutions": []}
    assert client.put("/api/underduck/lineup", headers=H, json=empty).json()["deleted"] is True
    assert client.get("/api/underduck/lineup?match_id=0", headers=H).json() == []


def test_lineup_positions_and_tactic(client):
    base = {"match_id": 0, "quarter": "1Q", "formation": "4-4-2",
            "players": ["p%d" % i for i in range(11)], "subs": [], "substitutions": []}

    # 좌표·전술 미지정 → NULL (기존 라인업 하위호환)
    client.put("/api/underduck/lineup", headers=H, json=base)
    row = client.get("/api/underduck/lineup?match_id=0", headers=H).json()[0]
    assert row["positions"] is None and row["tactic"] is None

    # 자유 배치 좌표 + 팀 전술 + 개인 전술 저장
    pos = [[50.0, 88.0]] + [[10.0 * i, 40.0] for i in range(10)]
    ins = ["hold_line"] + ["join_attack,press_high"] * 5 + [""] * 5
    client.put("/api/underduck/lineup", headers=H,
               json={**base, "positions": pos, "tactic": "counter", "instructions": ins})
    row = client.get("/api/underduck/lineup?match_id=0", headers=H).json()[0]
    assert row["positions"] == pos and row["tactic"] == "counter"
    assert row["instructions"] == ins

    # 범위 밖 좌표 / 11개 초과 / 잘못된 쌍은 거부
    assert client.put("/api/underduck/lineup", headers=H,
                      json={**base, "positions": [[50, 120]]}).status_code == 422
    assert client.put("/api/underduck/lineup", headers=H,
                      json={**base, "positions": [[50, 50]] * 12}).status_code == 422
    assert client.put("/api/underduck/lineup", headers=H,
                      json={**base, "positions": [[50]]}).status_code == 422


def test_feedback(client):
    r = client.post("/api/underduck/feedback", headers=H, json={
        "match_id": 0, "name": "홍", "message": "수고"})
    fid = r.json()["id"]
    assert client.get("/api/underduck/feedback", headers=H).json()[0]["message"] == "수고"
    assert client.delete(f"/api/underduck/feedback/{fid}", headers=H).json()["deleted"] == 1
    assert client.delete("/api/underduck/feedback/999", headers=H).status_code == 404


def test_users(client):
    client.post("/api/underduck/users", headers=H, json={
        "kakao_id": "k1", "nickname": "홍", "profile_image": "img"})
    # upsert: last_login 갱신, 중복 생성 없음
    client.post("/api/underduck/users", headers=H, json={
        "kakao_id": "k1", "nickname": "길동", "profile_image": "img2"})
    assert len(client.get("/api/underduck/users", headers=H).json()) == 1
    assert client.get("/api/underduck/users/k1", headers=H).json()["nickname"] == "길동"
    assert client.get("/api/underduck/users/none", headers=H).status_code == 404


def test_media(client):
    r = client.post("/api/underduck/media", headers=H, json={
        "type": "image", "url": "https://u1", "title": "t"})
    mid = r.json()["id"]
    assert len(client.get("/api/underduck/media", headers=H).json()) == 1
    assert client.delete(f"/api/underduck/media/{mid}", headers=H).json()["deleted"] == 1


def test_stats_smoke(client):
    # 빈 DB → 빈 리스트, 200
    r = client.get("/api/underduck/stats", headers=H)
    assert r.status_code == 200 and r.json() == []


# ── 권한 검사 (실제 HTTP 경로) ──────────────────────────────────────
# 핵심: 신원 헤더가 없으면 기존과 동일, 있으면 소유자/관리자만 통과.

def _make_post(client, kakao_id="owner-1", headers=None):
    r = client.post("/api/underduck/board", headers=headers or H, json={
        "kakao_id": kakao_id, "author": "작성자", "title": "제목",
        "youtube_url": "https://youtu.be/abc",
    })
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _quarter(q="1Q", tactic="press"):
    return {
        "quarter": q,
        "formation": "4-3-3",
        "positions": [[50.0, 88.0]] + [[10.0 * i, 40.0] for i in range(10)],
        "players": ["p%d" % i for i in range(11)],
        "instructions": ["", "overlap,press"] + [""] * 9,
        "tactic": tactic,
    }


def test_board_lineup_post_is_one_per_author(client):
    lineup = {"quarters": [_quarter("1Q"), _quarter("2Q", "counter")]}
    body = {"kakao_id": "coach-1", "author": "감독", "title": "내 전술", "lineup": lineup}

    r = client.post("/api/underduck/board", headers=H, json=body)
    assert r.status_code == 201
    pid = r.json()["id"]
    quarters = r.json()["lineup"]["quarters"]
    assert [q["quarter"] for q in quarters] == ["1Q", "2Q"]
    assert quarters[1]["tactic"] == "counter"
    assert r.json()["updated_at"] is None  # 최초 작성은 수정 표시 없음

    # 같은 작성자가 다시 올리면 새 글이 아니라 기존 글이 갱신된다
    again = client.post("/api/underduck/board", headers=H, json={
        **body, "title": "내 전술 v2", "lineup": {"quarters": [_quarter("3Q", "attack")]}})
    assert again.json()["id"] == pid
    assert again.json()["title"] == "내 전술 v2"
    assert [q["quarter"] for q in again.json()["lineup"]["quarters"]] == ["3Q"]
    assert again.json()["updated_at"] is not None  # 수정됨 표시

    # 빈 쿼터 목록은 거부 — 옛 구조 payload가 라인업을 비워버리는 사고 방지
    assert client.post("/api/underduck/board", headers=H, json={
        **body, "lineup": {"quarters": []}}).status_code == 422
    assert client.post("/api/underduck/board", headers=H, json={
        **body, "lineup": {"formation": "4-3-3", "players": []}}).status_code == 422

    # 쿼터는 최대 4개
    over = client.post("/api/underduck/board", headers=H, json={
        **body, "lineup": {"quarters": [_quarter("%dQ" % i) for i in range(1, 6)]}})
    assert over.status_code == 422

    # 다른 작성자는 자기 글을 따로 가진다
    other = client.post("/api/underduck/board", headers=H, json={
        **body, "kakao_id": "coach-2", "title": "다른 전술"})
    assert other.json()["id"] != pid

    posts = client.get("/api/underduck/board", headers=H).json()
    assert len([p for p in posts if p["lineup"]]) == 2

    # 유튜브 글은 lineup 없이 그대로 동작
    yt = client.post("/api/underduck/board", headers=H, json={
        "kakao_id": "coach-1", "author": "감독", "title": "영상",
        "youtube_url": "https://youtu.be/abc"})
    assert yt.status_code == 201 and yt.json()["lineup"] is None


def test_board_view_count(client):
    pid = _make_post(client)

    # 새 글은 0에서 시작하고, 목록·상세 모두 view_count를 실어 보낸다
    assert client.get(f"/api/underduck/board/{pid}", headers=H).json()["view_count"] == 0
    assert client.get("/api/underduck/board", headers=H).json()[0]["view_count"] == 0

    # 빈 본문으로 호출 가능하고, 증가된 최신 값을 돌려준다
    r = client.post(f"/api/underduck/board/{pid}/view", headers=H, json={})
    assert r.status_code == 200 and r.json() == {"view_count": 1}
    # 본문 자체가 없어도 동작
    assert client.post(f"/api/underduck/board/{pid}/view", headers=H).json() == {"view_count": 2}

    # 조회 응답에도 누적값이 반영된다
    assert client.get(f"/api/underduck/board/{pid}", headers=H).json()["view_count"] == 2

    # 여러 번 호출해도 하나도 유실되지 않는다 (원자적 증가)
    for _ in range(10):
        client.post(f"/api/underduck/board/{pid}/view", headers=H, json={})
    assert client.get(f"/api/underduck/board/{pid}", headers=H).json()["view_count"] == 12

    # 없는 글은 404
    assert client.post("/api/underduck/board/9999/view", headers=H, json={}).status_code == 404

    # 조회수는 좋아요·댓글에 영향을 주지 않는다
    detail = client.get(f"/api/underduck/board/{pid}", headers=H).json()
    assert detail["like_count"] == 0 and detail["comment_count"] == 0


def test_board_delete_unchanged_without_identity_header(client):
    """레거시(헤더 없음): 지금까지처럼 그냥 삭제된다 → 프론트 컷오버 전 기능 영향 없음."""
    pid = _make_post(client)
    r = client.delete(f"/api/underduck/board/{pid}", headers=H)
    assert r.status_code == 200 and r.json() == {"deleted": 1}


def test_board_delete_blocked_for_non_author(client):
    pid = _make_post(client)
    r = client.delete(f"/api/underduck/board/{pid}", headers={
        **H, "X-Underduck-User": "someone-else", "X-Underduck-Role": "member"})
    assert r.status_code == 403
    # 글은 그대로 남아 있어야 한다
    assert client.get(f"/api/underduck/board/{pid}", headers=H).status_code == 200


def test_board_delete_allowed_for_author_and_admin(client):
    pid = _make_post(client)
    assert client.delete(f"/api/underduck/board/{pid}", headers={
        **H, "X-Underduck-User": "owner-1", "X-Underduck-Role": "member"}).status_code == 200

    pid2 = _make_post(client)
    assert client.delete(f"/api/underduck/board/{pid2}", headers={
        **H, "X-Underduck-User": "admin-9", "X-Underduck-Role": "admin"}).status_code == 200


def test_body_kakao_id_cannot_spoof_identity(client):
    """본문에 남의 kakao_id를 넣어도 헤더 신원으로 덮어써 저장된다(가명값으로)."""
    import security

    post_id = _make_post(client, kakao_id="victim", headers={
        **H, "X-Underduck-User": "attacker", "X-Underduck-Role": "member"})
    stored = client.get(f"/api/underduck/board/{post_id}", headers=H).json()["kakao_id"]
    assert stored == security.pseudonymize("attacker")
    assert stored != security.pseudonymize("victim")
    # 원본 카카오 ID는 응답 어디에도 남지 않는다
    assert "victim" not in stored and "attacker" not in stored


def test_admin_only_endpoints_reject_member(client):
    mid = _make_match(client)  # 레거시 헤더 → 기존대로 생성됨
    member = {**H, "X-Underduck-User": "u1", "X-Underduck-Role": "member"}
    assert client.patch(f"/api/underduck/matches/{mid}", headers=member,
                        json={"our_score": 9}).status_code == 403
    assert client.post("/api/underduck/roster", headers=member, json={
        "no": "7", "name": "홍길동", "pos": "MF", "status": "활동"}).status_code == 403
    assert client.post(f"/api/underduck/attendance/{mid}/finalize",
                       headers=member).status_code == 403


def test_xss_url_rejected_over_http(client):
    r = client.post("/api/underduck/board", headers=H, json={
        "kakao_id": "u1", "author": "가", "title": "t",
        "youtube_url": "javascript:alert(document.cookie)"})
    assert r.status_code == 422


def test_mom_vote_is_one_per_voter_and_type(client):
    """같은 (경기, 투표자, 부문)에 재투표하면 쌓이지 않고 갈아끼워진다."""
    def vote(voted_for):
        return client.post("/api/underduck/mom-vote", headers=H, json={
            "match_id": 0, "voter_name": "홍길동", "voted_for": voted_for, "vote_type": "공격"})

    vote("김철수")
    vote("박영희")   # 프론트의 DELETE 없이 바로 재투표 = 직접 API 호출 시나리오
    vote("이민수")

    rows = client.get("/api/underduck/mom-vote?match_id=0", headers=H).json()
    assert len(rows) == 1, "표가 쌓였다 — 표 조작이 가능하다"
    assert rows[0]["voted_for"] == "이민수", "마지막 표가 남아야 한다"

    # 다른 부문은 별개로 유지된다
    client.post("/api/underduck/mom-vote", headers=H, json={
        "match_id": 0, "voter_name": "홍길동", "voted_for": "김철수", "vote_type": "수비"})
    assert len(client.get("/api/underduck/mom-vote?match_id=0", headers=H).json()) == 2


def test_raw_kakao_id_never_travels_in_a_url(client):
    """원본 카카오 ID를 URL에 실어 pid를 얻는 경로가 없어야 한다.

    nginx access log는 쿼리스트링·경로를 그대로 기록한다. GET으로 변환이 되면
    로그인할 때마다 원본 ID가 서버 로그에 평문으로 쌓여, DB에서 없앤 의미가 사라진다.
    """
    import security

    pid = security.pseudonymize("3812457")

    # 정상 경로: POST 본문 (본문은 access log에 안 남는다)
    r = client.post("/api/underduck/users/resolve", headers=H, json={"kakao_id": "3812457"})
    assert r.status_code == 200 and r.json() == {"kakao_id": pid}

    # URL로는 변환되지 않는다 (/users/{kakao_id} 로 흘러가 404)
    r = client.get("/api/underduck/users/resolve?kakao_id=3812457", headers=H)
    assert r.status_code != 200 and pid not in r.text


def test_match_like_toggle(client):
    mid = _make_match(client)

    # 새 경기는 0에서 시작하고, 목록·상세 모두 like_count 를 실어 보낸다
    assert client.get(f"/api/underduck/matches/{mid}", headers=H).json()["like_count"] == 0
    assert client.get("/api/underduck/matches", headers=H).json()[0]["like_count"] == 0

    # 누르면 1, 다시 누르면 0 (같은 사람은 한 번만)
    r = client.post(f"/api/underduck/matches/{mid}/like", headers=H, json={"kakao_id": "u-1"})
    assert r.status_code == 200 and r.json() == {"liked": True, "like_count": 1}
    r = client.post(f"/api/underduck/matches/{mid}/like", headers=H, json={"kakao_id": "u-1"})
    assert r.json() == {"liked": False, "like_count": 0}

    # 서로 다른 사람은 각각 쌓인다
    client.post(f"/api/underduck/matches/{mid}/like", headers=H, json={"kakao_id": "u-1"})
    client.post(f"/api/underduck/matches/{mid}/like", headers=H, json={"kakao_id": "u-2"})
    assert client.get(f"/api/underduck/matches/{mid}", headers=H).json()["like_count"] == 2

    # 관리자 수정 응답에도 좋아요 수가 유지된다 (0으로 되돌아가면 화면이 깜빡인다)
    patched = client.patch(f"/api/underduck/matches/{mid}", headers=H, json={"result": "승"})
    assert patched.status_code == 200 and patched.json()["like_count"] == 2

    # 없는 경기는 404
    assert client.post("/api/underduck/matches/9999/like", headers=H,
                       json={"kakao_id": "u-1"}).status_code == 404


def test_match_my_likes(client):
    import security

    mid = _make_match(client)
    client.post(f"/api/underduck/matches/{mid}/like", headers=H, json={"kakao_id": "u-1"})

    # 원본 ID로 물어도 가명 ID로 저장된 내 좋아요를 찾아준다
    r = client.get("/api/underduck/matches/my-likes?kakao_id=u-1", headers=H)
    assert r.status_code == 200 and r.json() == [mid]

    # 남의 목록은 비어 있다
    assert client.get("/api/underduck/matches/my-likes?kakao_id=u-2", headers=H).json() == []

    # 신원 헤더가 있으면 세션 사용자로 강제된다 (남의 목록 조회 차단)
    r = client.get("/api/underduck/matches/my-likes?kakao_id=u-1", headers={
        **H, "X-Underduck-User": "u-2", "X-Underduck-Role": "member"})
    assert r.json() == []

    # /my-likes 가 /{match_id} 로 잘못 매칭되지 않는다
    assert security.pseudonymize("u-1") != "u-1"


def test_match_likers(client):
    mid = _make_match(client)

    # users 에 등록된 사람은 닉네임으로, name_alias 가 있으면 실명으로 뜬다
    assert client.post("/api/underduck/users", headers=H, json={
        "kakao_id": "u-1", "nickname": "재준",
        "profile_image": "https://example.com/a.png"}).status_code == 200
    assert client.put("/api/underduck/name-alias", headers=H, json={
        "kakao_name": "재준", "real_name": "임재준"}).status_code == 200

    client.post(f"/api/underduck/matches/{mid}/like", headers=H, json={"kakao_id": "u-1"})
    r = client.get(f"/api/underduck/matches/{mid}/likers", headers=H)
    assert r.status_code == 200 and r.json() == ["임재준"]

    # 이름을 못 찾아도 자리를 남긴다 — 목록 길이가 like_count 와 어긋나면 안 된다
    client.post(f"/api/underduck/matches/{mid}/like", headers=H, json={"kakao_id": "ghost"})
    names = client.get(f"/api/underduck/matches/{mid}/likers", headers=H).json()
    count = client.get(f"/api/underduck/matches/{mid}", headers=H).json()["like_count"]
    assert len(names) == count == 2
    assert names == ["임재준", "알 수 없음"]

    # 좋아요를 취소하면 목록에서도 빠진다
    client.post(f"/api/underduck/matches/{mid}/like", headers=H, json={"kakao_id": "ghost"})
    assert client.get(f"/api/underduck/matches/{mid}/likers", headers=H).json() == ["임재준"]

    # 없는 경기는 404
    assert client.get("/api/underduck/matches/9999/likers", headers=H).status_code == 404





def test_attendance_timestamp_only_moves_on_change(client):
    """명단이 이 시각으로 정렬된다 — 같은 항목을 다시 눌렀다고 뒤로 밀리면 안 된다."""
    mid = _make_match(client)
    body = {"match_id": mid, "kakao_id": "k1", "nickname": "홍길동", "response": "미정"}
    first = client.post("/api/underduck/attendance", headers=H, json=body).json()["timestamp"]

    # 같은 응답을 다시 보내면 시각 그대로.
    again = client.post("/api/underduck/attendance", headers=H, json=body).json()["timestamp"]
    assert again == first

    # 응답이 바뀌면 그때 갱신된다(미정 → 참석이면 "참석을 누른 시각").
    moved = client.post("/api/underduck/attendance", headers=H,
                        json={**body, "response": "참석"}).json()["timestamp"]
    assert moved != first

    # 참석을 다시 눌러도 그대로.
    assert client.post("/api/underduck/attendance", headers=H,
                       json={**body, "response": "참석"}).json()["timestamp"] == moved


def test_roster_captain_memo(client):
    """주장 역할(memo)은 보냈을 때만 바뀐다 — 옛 클라이언트가 역할을 지우면 안 된다."""
    admin = {**H, "X-Underduck-User": "roster-admin", "X-Underduck-Role": "admin"}
    rid = client.post("/api/underduck/roster", headers=admin, json={
        "no": "9", "name": "금상덕", "pos": "FW", "status": "활동", "memo": "C"}).json()["id"]
    # 대소문자는 눕혀서 저장한다(화면은 소문자 c/vc 로 읽는다).
    assert client.get("/api/underduck/roster", headers=H).json()[0]["memo"] == "c"

    # memo 를 안 보내면 그대로 유지.
    client.put(f"/api/underduck/roster/{rid}", headers=admin, json={
        "no": "9", "name": "금상덕", "pos": "ST", "status": "활동"})
    assert client.get("/api/underduck/roster", headers=H).json()[0]["memo"] == "c"

    # 빈 문자열을 보내면 해제.
    client.put(f"/api/underduck/roster/{rid}", headers=admin, json={
        "no": "9", "name": "금상덕", "pos": "ST", "status": "활동", "memo": ""})
    assert client.get("/api/underduck/roster", headers=H).json()[0]["memo"] is None

    # 부주장으로 지정.
    client.put(f"/api/underduck/roster/{rid}", headers=admin, json={
        "no": "9", "name": "금상덕", "pos": "ST", "status": "활동", "memo": "vc"})
    assert client.get("/api/underduck/roster", headers=H).json()[0]["memo"] == "vc"


def test_feedback_and_vote_comment_emoticon(client):
    """경기 댓글·투표 댓글도 사랑방과 같은 이모티콘 체계를 쓴다."""
    mid = _make_match(client)

    # 글 없이 이모티콘만 달아도 댓글이 된다.
    r = client.post("/api/underduck/feedback", headers=H, json={
        "match_id": mid, "name": "홍길동", "emoticon": "goal"})
    assert r.status_code == 201 and r.json()["emoticon"] == "goal"
    assert client.get("/api/underduck/feedback", headers=H).json()[0]["emoticon"] == "goal"

    v = client.post("/api/underduck/vote-comment", headers=H, json={
        "match_id": mid, "kakao_id": "k1", "nickname": "홍길동", "emoticon": "tired"})
    assert v.status_code == 201 and v.json()["emoticon"] == "tired"
    assert client.get("/api/underduck/vote-comment", headers=H).json()[0]["emoticon"] == "tired"

    # 둘 다 비면 막는다.
    for path, body in (
        ("/api/underduck/feedback", {"match_id": mid, "name": "홍길동", "message": "  "}),
        ("/api/underduck/vote-comment",
         {"match_id": mid, "kakao_id": "k1", "nickname": "홍길동", "message": "  "}),
    ):
        assert client.post(path, headers=H, json=body).status_code == 400, path

    # 사랑방과 같은 id 규칙 — 경로 주입은 막는다.
    assert client.post("/api/underduck/feedback", headers=H, json={
        "match_id": mid, "name": "홍길동", "emoticon": "../hack.png"}).status_code == 422


# ── lounge (사랑방) ──
# 이 게시판의 핵심은 익명화다. "실명이 응답에 안 실린다"를 테스트로 못 박아 둔다 —
# 여기가 깨지면 기능이 아니라 약속이 깨지는 것이다.
def _lounge_member(client, kakao_id: str, nickname: str) -> dict:
    client.post("/api/underduck/users", headers=H, json={
        "kakao_id": kakao_id, "nickname": nickname, "profile_image": ""})
    return {**H, "X-Underduck-User": kakao_id, "X-Underduck-Role": "member"}


def test_lounge_hides_real_names_from_members(client):
    author = _lounge_member(client, "lounge-1", "홍길동")
    r = client.post("/api/underduck/lounge", headers=author, json={
        "category": "suggestion", "title": "회비 납부일", "body": "월초로 옮겨요"})
    assert r.status_code == 201, r.text
    pid = r.json()["id"]

    # 회원에게는 실명도 kakao_id 도 나가지 않는다.
    detail = client.get(f"/api/underduck/lounge/{pid}", headers=author).json()
    assert detail["author"] is None
    assert "kakao_id" not in detail
    # 글의 작성자 자리는 목록이든 상세든 "익명" — "글쓴이"는 댓글에만 붙는 관계 표시다.
    assert detail["author_label"] == "익명"
    assert detail["mine"] is True

    # 목록은 본문 없이, 작성자는 전부 "익명".
    row = client.get("/api/underduck/lounge", headers=author).json()[0]
    assert row["author_label"] == "익명" and row["author"] is None and row["body"] is None

    # 운영진에게만 실명이 보인다.
    admin = {**H, "X-Underduck-User": "lounge-admin", "X-Underduck-Role": "admin"}
    assert client.get(f"/api/underduck/lounge/{pid}", headers=admin).json()["author"] == "홍길동"

    # 남이 보면 mine 은 False.
    other = _lounge_member(client, "lounge-2", "김철수")
    assert client.get(f"/api/underduck/lounge/{pid}", headers=other).json()["mine"] is False


def test_lounge_comment_labels_are_per_post(client):
    author = _lounge_member(client, "lounge-1", "홍길동")
    bob = _lounge_member(client, "lounge-2", "김철수")
    cat = _lounge_member(client, "lounge-3", "박영희")
    pid = client.post("/api/underduck/lounge", headers=author, json={
        "category": "chat", "title": "축구화", "body": "추천 좀"}).json()["id"]

    for who, msg in [(bob, "TF 신으세요"), (cat, "저는 HG"), (bob, "그것도 좋죠"), (author, "감사합니다")]:
        assert client.post(f"/api/underduck/lounge/{pid}/comments", headers=who,
                           json={"message": msg}).status_code == 201

    labels = [c["author_label"] for c in
              client.get(f"/api/underduck/lounge/{pid}", headers=author).json()["comments"]]
    # 이름 풀에서 하나씩 받고, 같은 사람이 다시 달아도 이름은 유지된다. 글쓴이는 "글쓴이".
    assert labels[0] in ANON_NAMES and labels[1] in ANON_NAMES
    assert labels[0] != labels[1]          # 서로 다른 사람은 다른 이름
    assert labels[2] == labels[0]          # bob 이 다시 달아도 같은 이름
    assert labels[3] == "글쓴이"
    assert all(c["author"] is None for c in
               client.get(f"/api/underduck/lounge/{pid}", headers=author).json()["comments"])

    # 다른 글에서는 이름이 새로 매겨진다(글을 여러 개 써도 추적되지 않도록).
    pid2 = client.post("/api/underduck/lounge", headers=author, json={
        "category": "chat", "title": "두 번째", "body": "본문"}).json()["id"]
    client.post(f"/api/underduck/lounge/{pid2}/comments", headers=cat, json={"message": "네"})
    c2 = client.get(f"/api/underduck/lounge/{pid2}", headers=author).json()["comments"]
    assert c2[0]["author_label"] in ANON_NAMES
    assert c2[0]["author_label"] != labels[1]   # 앞 글에서 cat 이 받았던 이름과 다르다


def test_lounge_alias_pool_is_per_post(client):
    # 같은 글이면 몇 번을 불러도 순서가 같고, 글이 바뀌면 순서가 달라진다.
    assert _alias_pool(7) == _alias_pool(7)
    assert _alias_pool(7) != _alias_pool(8)
    assert sorted(_alias_pool(7)) == sorted(ANON_NAMES)   # 빠지거나 겹치는 이름 없음
    assert len(set(ANON_NAMES)) == len(ANON_NAMES)


def test_lounge_comment_replies(client):
    author = _lounge_member(client, "lounge-1", "홍길동")
    bob = _lounge_member(client, "lounge-2", "김철수")
    pid = client.post("/api/underduck/lounge", headers=author, json={
        "category": "chat", "title": "제목", "body": "본문"}).json()["id"]

    root = client.post(f"/api/underduck/lounge/{pid}/comments", headers=bob,
                       json={"message": "원댓글"}).json()
    assert root["parent_id"] is None

    reply = client.post(f"/api/underduck/lounge/{pid}/comments", headers=author,
                        json={"message": "답글", "parent_id": root["id"]})
    assert reply.status_code == 201 and reply.json()["parent_id"] == root["id"]

    # 대댓글에 또 달면 부모로 접어 올린다 — 깊이는 1단까지.
    deep = client.post(f"/api/underduck/lounge/{pid}/comments", headers=bob,
                       json={"message": "답글의 답글", "parent_id": reply.json()["id"]})
    assert deep.status_code == 201 and deep.json()["parent_id"] == root["id"]

    # 다른 글의 댓글을 부모로 지정할 수 없다.
    other = client.post("/api/underduck/lounge", headers=author, json={
        "category": "chat", "title": "다른 글", "body": "본문"}).json()["id"]
    assert client.post(f"/api/underduck/lounge/{other}/comments", headers=bob,
                       json={"message": "x", "parent_id": root["id"]}).status_code == 404

    # 부모를 지우면 딸린 답글도 같이 사라진다.
    assert len(client.get(f"/api/underduck/lounge/{pid}", headers=author).json()["comments"]) == 3
    assert client.delete(f"/api/underduck/lounge/{pid}/comments/{root['id']}",
                         headers=bob).status_code == 200
    assert client.get(f"/api/underduck/lounge/{pid}", headers=author).json()["comments"] == []


def test_lounge_likes_count_only(client):
    author = _lounge_member(client, "lounge-1", "홍길동")
    bob = _lounge_member(client, "lounge-2", "김철수")
    pid = client.post("/api/underduck/lounge", headers=author, json={
        "category": "suggestion", "title": "주차", "body": "자리가 없어요"}).json()["id"]

    r = client.post(f"/api/underduck/lounge/{pid}/like", headers=bob).json()
    assert r == {"liked": True, "like_count": 1}
    # 같은 사람이 또 눌러도 숫자가 부풀지 않는다 — 토글로 빠진다.
    assert client.post(f"/api/underduck/lounge/{pid}/like", headers=bob).json() == {
        "liked": False, "like_count": 0}

    client.post(f"/api/underduck/lounge/{pid}/like", headers=bob)
    client.post(f"/api/underduck/lounge/{pid}/like", headers=author)
    detail = client.get(f"/api/underduck/lounge/{pid}", headers=author).json()
    assert detail["like_count"] == 2 and detail["liked_by_me"] is True
    # 남이 보면 liked_by_me 만 다르고 숫자는 같다.
    third = _lounge_member(client, "lounge-3", "박영희")
    assert client.get(f"/api/underduck/lounge/{pid}", headers=third).json() == {
        **detail, "liked_by_me": False, "mine": False}

    # 목록에도 실려 나온다.
    row = client.get("/api/underduck/lounge", headers=bob).json()[0]
    assert row["like_count"] == 2 and row["liked_by_me"] is True

    # **누가 눌렀는지 돌려주는 엔드포인트는 없다.** (board 에는 둘 다 있다)
    # 없는 경로라 404, 또는 /{post_id} 에 걸려 422 — 어느 쪽이든 명단은 나가지 않는다.
    for path in (f"/api/underduck/lounge/{pid}/likers", "/api/underduck/lounge/like-givers"):
        assert client.get(path, headers=author).status_code != 200, path

    # 신원 없이는 못 누른다.
    assert client.post(f"/api/underduck/lounge/{pid}/like", headers=H).status_code == 401

    # 글을 지우면 좋아요도 같이 사라진다.
    client.delete(f"/api/underduck/lounge/{pid}", headers=author)
    assert client.get(f"/api/underduck/lounge/{pid}", headers=author).status_code == 404


def test_lounge_post_icon(client):
    author = _lounge_member(client, "lounge-1", "홍길동")
    # 아이콘은 선택 — 없어도 글이 써진다.
    plain = client.post("/api/underduck/lounge", headers=author, json={
        "category": "chat", "title": "아이콘 없음", "body": "본문"})
    assert plain.status_code == 201 and plain.json()["icon"] is None

    r = client.post("/api/underduck/lounge", headers=author, json={
        "category": "chat", "icon": "duck", "title": "아이콘 있음", "body": "본문"})
    assert r.status_code == 201 and r.json()["icon"] == "duck"

    pid = r.json()["id"]
    # 목록·상세 양쪽에 실려 나온다(목록에서 제목 앞에 그린다).
    assert client.get(f"/api/underduck/lounge/{pid}", headers=author).json()["icon"] == "duck"
    assert client.get("/api/underduck/lounge", headers=author).json()[0]["icon"] == "duck"

    # 댓글 이모티콘과 같은 id 규칙 — 경로 주입은 막는다.
    assert client.post("/api/underduck/lounge", headers=author, json={
        "category": "chat", "icon": "../hack.png", "title": "x", "body": "y"}).status_code == 422


def test_lounge_emoticon_only_comment(client):
    author = _lounge_member(client, "lounge-1", "홍길동")
    pid = client.post("/api/underduck/lounge", headers=author, json={
        "category": "chat", "title": "제목", "body": "본문"}).json()["id"]

    # 이모티콘만 있어도 댓글이다.
    r = client.post(f"/api/underduck/lounge/{pid}/comments", headers=author,
                    json={"emoticon": "me-too"})
    assert r.status_code == 201 and r.json()["emoticon"] == "me-too"
    assert r.json()["message"] is None

    # 둘 다 없으면 거부.
    assert client.post(f"/api/underduck/lounge/{pid}/comments", headers=author,
                       json={"message": "   "}).status_code == 400
    # id 형식이 아니면 422 (경로·URL 주입 방지).
    assert client.post(f"/api/underduck/lounge/{pid}/comments", headers=author,
                       json={"emoticon": "../hack.png"}).status_code == 422


def test_lounge_admin_reply_and_permissions(client):
    author = _lounge_member(client, "lounge-1", "홍길동")
    other = _lounge_member(client, "lounge-2", "김철수")
    client.post("/api/underduck/users", headers=H, json={
        "kakao_id": "lounge-admin", "nickname": "임재준", "profile_image": ""})
    admin = {**H, "X-Underduck-User": "lounge-admin", "X-Underduck-Role": "admin"}

    pid = client.post("/api/underduck/lounge", headers=author, json={
        "category": "suggestion", "title": "주차", "body": "자리가 없어요"}).json()["id"]

    # 회원은 상태·답변을 못 바꾼다.
    assert client.patch(f"/api/underduck/lounge/{pid}", headers=other,
                        json={"status": "resolved"}).status_code == 403
    # 바꿀 내용이 없으면 400.
    assert client.patch(f"/api/underduck/lounge/{pid}", headers=admin, json={}).status_code == 400
    # 모르는 상태값은 422.
    assert client.patch(f"/api/underduck/lounge/{pid}", headers=admin,
                        json={"status": "nope"}).status_code == 422

    r = client.patch(f"/api/underduck/lounge/{pid}", headers=admin,
                     json={"status": "resolved", "admin_reply": "뒷문을 엽니다"})
    assert r.status_code == 200
    assert r.json()["status"] == "resolved"
    # 답변자 이름은 공개해도 되는 정보다 — 회원에게도 보인다.
    assert client.get(f"/api/underduck/lounge/{pid}", headers=other).json()["admin_reply_author"] == "임재준"

    # 남의 글은 못 지우고, 본인·운영진은 지운다.
    assert client.delete(f"/api/underduck/lounge/{pid}", headers=other).status_code == 403
    assert client.delete(f"/api/underduck/lounge/{pid}", headers=author).status_code == 200
    assert client.get(f"/api/underduck/lounge/{pid}", headers=author).status_code == 404


def test_lounge_requires_identity(client):
    # 신원 헤더 없이는 쓸 수 없다 — "운영진은 누가 썼는지 안다"가 성립해야 하므로.
    assert client.post("/api/underduck/lounge", headers=H, json={
        "category": "chat", "title": "익명", "body": "본문"}).status_code == 401
    # 로스터에 이름이 없는 사용자도 막는다.
    ghost = {**H, "X-Underduck-User": "ghost", "X-Underduck-Role": "member"}
    assert client.post("/api/underduck/lounge", headers=ghost, json={
        "category": "chat", "title": "유령", "body": "본문"}).status_code == 400


def test_attendance_concurrent_double_submit_keeps_one_row(client, monkeypatch):
    """더블탭: 두 요청이 동시에 "없음"을 보고 INSERT 해도 행은 하나여야 한다.

    두 번째 요청의 SELECT 가 첫 번째 INSERT 전에 돈 상황을 _find_vote 가 처음 한 번
    None 을 돌려주는 것으로 재현한다.
    """
    import routers.attendance as att

    mid = _make_match(client)
    body = {"match_id": mid, "kakao_id": "k1", "nickname": "홍길동", "response": "미정"}
    assert client.post("/api/underduck/attendance", headers=H, json=body).status_code == 200

    real = att._find_vote
    calls = {"n": 0}

    def stale_first(db, match_id, kakao_id):
        calls["n"] += 1
        return None if calls["n"] == 1 else real(db, match_id, kakao_id)

    monkeypatch.setattr(att, "_find_vote", stale_first)
    r = client.post("/api/underduck/attendance", headers=H, json={**body, "response": "참석"})
    assert r.status_code == 200, r.text

    rows = client.get(f"/api/underduck/attendance?match_id={mid}", headers=H).json()
    assert len(rows) == 1 and rows[0]["response"] == "참석"
    assert client.get(f"/api/underduck/matches/{mid}", headers=H).json()["attendees"] == "홍길동"


def test_lineup_notice_goes_once_to_attending_phones(client):
    """4쿼터가 다 차면 한 번만, '참석' 투표자 폰에만 보낸다."""
    mid = _make_match(client)  # result 기본값 "예정"

    def push(user, endpoint):
        client.post("/api/underduck/push", json={
            "endpoint": endpoint, "p256dh": "k", "auth": "a"},
            headers={**H, "X-Underduck-User": user, "X-Underduck-Role": "member"})

    def vote(user, response):
        client.post("/api/underduck/attendance", json={
            "match_id": mid, "kakao_id": "", "nickname": user, "response": response},
            headers={**H, "X-Underduck-User": user, "X-Underduck-Role": "member"})

    push("in-1", "https://push.example/in-1")
    push("out-1", "https://push.example/out-1")
    client.post("/api/underduck/push", headers=H, json={   # 주인을 모르는 옛 구독
        "endpoint": "https://push.example/anon", "p256dh": "k", "auth": "a"})
    vote("in-1", "참석")
    vote("out-1", "불참")

    def lineup(q):
        client.put("/api/underduck/lineup", headers=H, json={
            "match_id": mid, "quarter": q, "formation": "4-4-2",
            "players": ["p%d" % i for i in range(11)], "subs": [], "substitutions": []})

    def claim():
        return client.post(f"/api/underduck/lineup/{mid}/notify-claim", headers=H).json()

    for q in ("1Q", "2Q", "3Q"):
        lineup(q)
    assert claim() == {"claimed": False, "reason": "incomplete", "subscriptions": []}

    lineup("4Q")
    first = claim()
    assert first["claimed"] is True
    assert [s["endpoint"] for s in first["subscriptions"]] == ["https://push.example/in-1"]

    # 이후 수정해도 다시 보내지 않는다.
    lineup("4Q")
    assert claim()["claimed"] is False


def test_lineup_notice_skips_finished_matches(client):
    mid = _make_match(client)
    client.patch(f"/api/underduck/matches/{mid}", headers=H, json={"result": "패"})
    for q in ("1Q", "2Q", "3Q", "4Q"):
        client.put("/api/underduck/lineup", headers=H, json={
            "match_id": mid, "quarter": q, "formation": "4-4-2",
            "players": ["p%d" % i for i in range(11)], "subs": [], "substitutions": []})
    assert client.post(f"/api/underduck/lineup/{mid}/notify-claim", headers=H).json()["claimed"] is False


def test_lineup_notice_is_admin_only(client):
    mid = _make_match(client)
    r = client.post(f"/api/underduck/lineup/{mid}/notify-claim",
                    headers={**H, "X-Underduck-User": "m", "X-Underduck-Role": "member"})
    assert r.status_code == 403


def test_visit_log_records_only_identified_callers(client):
    from db.models import VisitLog

    body = {"kind": "open", "path": "/", "standalone": True, "push": "granted"}
    assert client.post("/api/underduck/visits", headers=H, json=body).status_code == 204
    r = client.post("/api/underduck/visits",
                    headers={**H, "X-Underduck-User": "u1", "X-Underduck-Role": "member"}, json=body)
    assert r.status_code == 204
    assert client.post("/api/underduck/visits", json=body).status_code in (401, 429)
    bad = client.post("/api/underduck/visits",
                      headers={**H, "X-Underduck-User": "u1"}, json={**body, "kind": "x"})
    assert bad.status_code == 422

    db = app.dependency_overrides[get_db]()
    rows = db.query(VisitLog).all()
    assert len(rows) == 1  # 신원 없는 요청은 버린다
    assert rows[0].kakao_id != "u1"  # 가명으로 저장
    assert (rows[0].kind, rows[0].path, rows[0].standalone, rows[0].push) == ("open", "/", True, "granted")


def test_vote_reminder_targets_only_undecided_phones(client):
    """리마인드는 미투표·미정·주인 모르는 폰에만. 참석·불참으로 정한 사람은 뺀다."""
    mid = _make_match(client)

    def push(user, endpoint):
        client.post("/api/underduck/push", json={
            "endpoint": endpoint, "p256dh": "k", "auth": "a"},
            headers={**H, "X-Underduck-User": user, "X-Underduck-Role": "member"})

    def vote(user, response):
        client.post("/api/underduck/attendance", json={
            "match_id": mid, "kakao_id": "", "nickname": user, "response": response},
            headers={**H, "X-Underduck-User": user, "X-Underduck-Role": "member"})

    for u in ("in", "out", "maybe", "none"):
        push(u, f"https://push.example/{u}")
    client.post("/api/underduck/push", headers=H, json={
        "endpoint": "https://push.example/anon", "p256dh": "k", "auth": "a"})
    vote("in", "참석")
    vote("out", "불참")
    vote("maybe", "미정")

    r = client.get(f"/api/underduck/attendance/{mid}/reminder-targets", headers=H)
    got = sorted(s["endpoint"].rsplit("/", 1)[1] for s in r.json()["subscriptions"])
    assert got == ["anon", "maybe", "none"]

    r = client.get(f"/api/underduck/attendance/{mid}/reminder-targets",
                   headers={**H, "X-Underduck-User": "m", "X-Underduck-Role": "member"})
    assert r.status_code == 403


def test_video_marks_add_dedupe_and_owner_delete(client):
    me = {**H, "X-Underduck-User": "me", "X-Underduck-Role": "member"}
    other = {**H, "X-Underduck-User": "other", "X-Underduck-Role": "member"}
    vid = "-b2HqpkEYZ0"

    a = client.post("/api/underduck/video-marks", headers=me,
                    json={"match_id": 41, "video_id": vid, "at_sec": 700}).json()
    assert a["mine"] is True and a["scorer"] is None
    # 거의 같은 시각(±5초)은 새로 만들지 않고, 비어 있던 득점자만 채운다.
    b = client.post("/api/underduck/video-marks", headers=other,
                    json={"match_id": 41, "video_id": vid, "at_sec": 703, "scorer": "김한별"}).json()
    assert b["id"] == a["id"] and b["scorer"] == "김한별" and b["mine"] is False
    client.post("/api/underduck/video-marks", headers=me,
                json={"match_id": 41, "video_id": vid, "at_sec": 100})

    listed = client.get("/api/underduck/video-marks?match_id=41", headers=me).json()
    assert [m["at_sec"] for m in listed] == [100, 700]
    assert "kakao_id" not in listed[0]

    assert client.delete(f"/api/underduck/video-marks/{a['id']}", headers=other).status_code == 403
    assert client.delete(f"/api/underduck/video-marks/{a['id']}", headers=me).status_code == 204
    bad = client.post("/api/underduck/video-marks", headers=me,
                      json={"match_id": 41, "video_id": "not-valid", "at_sec": 1})
    assert bad.status_code == 422
