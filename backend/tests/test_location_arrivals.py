"""위치 공유 + Meet Mode(도착 현황) 검증. 임시 SQLite 만 쓰고 공유 DB/카카오 API 에는 접속하지 않는다.
backend 폴더에서:  python tests/test_location_arrivals.py

확인하는 것
- 접근통제: 로그인 안 함 401, 그룹 멤버 아님 403
- 개인정보: 정확한 좌표를 500m 격자 중심으로 바꿔 저장·응답, 채팅 알림에 좌표 없음
- 공유 시작 / 갱신(10초 제한, 1회 공유는 갱신 불가) / 중단(좌표 즉시 삭제) / 10분 만료
- 목록: 공유 중인 같은 그룹 멤버만 보이고, 중단·만료·그룹 탈퇴·다른 그룹은 제외
- Meet Mode: 약속 선택 시간 범위, 도착/이동 중/공유 안 함 구분, 거리 100m 단위, 좌표 비공개
"""
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

os.environ["DATABASE_URL"] = "sqlite://"
os.environ["ALLOW_DEV_AUTH"] = "false"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi import HTTPException
from sqlalchemy import BigInteger, create_engine, select
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session
from starlette.requests import Request

from app.db import Base
from app.deps.auth import get_current_user, require_group_member
from app.models import Group, GroupMember, Meeting, User
from app.routers import arrivals, location
from app.routers.location import LAT_STEP, LNG_STEP, LocationShare, PositionIn, ShareIn, snap_to_grid
from app.routers.messages import Message


@compiles(BigInteger, "sqlite")
def sqlite_big_integer(element, compiler, **kw):
    return "INTEGER"


checks = 0


def check(cond, label):
    global checks
    assert cond, label
    checks += 1
    print(f"PASS {label}")


def status_of(fn):
    """HTTPException 이 나면 상태 코드를, 안 나면 0 을 돌려준다."""
    try:
        fn()
    except HTTPException as e:
        return e.status_code
    return 0


# 서울역 근처 (약속 장소로 쓴다)
DEST_LAT, DEST_LNG = 37.5547, 126.9707

# 시계를 우리가 움직일 수 있게 한다. (SQLite 는 시간대 없는 값을 돌려주므로 시간대 없는 UTC 로 맞춘다)
clock = [datetime.now(timezone.utc).replace(tzinfo=None)]


def fake_now():
    return clock[0]


def reset_clock():
    clock[0] = datetime.now(timezone.utc).replace(tzinfo=None)


def main():
    with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp, \
            patch.object(location, "_now", fake_now), \
            patch.object(location, "area_name", lambda lat, lng: "테스트동"), \
            patch.object(arrivals, "_kakao_get", lambda *a, **k: None):
        engine = create_engine(f"sqlite:///{Path(tmp) / 't.sqlite'}", connect_args={"check_same_thread": False})
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            db.add_all([User(id=i, nickname=f"u{i}", status="active") for i in (1, 2, 3, 4, 9)])
            db.flush()
            db.add_all([Group(id=11, name="g11", created_by=1), Group(id=12, name="g12", created_by=4)])
            db.flush()
            db.add_all(
                GroupMember(group_id=g, user_id=u, role=r)
                for g, u, r in ((11, 1, "owner"), (11, 2, "member"), (11, 3, "member"), (12, 4, "owner"))
            )
            db.commit()

        def ctx(user, group):
            db = Session(engine, expire_on_commit=False)
            u = db.get(User, user)
            m = require_group_member(group, u, db)
            return db, u, m

        def share(user, group, lat, lng, mode="ten_min"):
            db, u, m = ctx(user, group)
            out = location.start_sharing(group, ShareIn(lat=lat, lng=lng, mode=mode), m, u, db)
            db.close()
            return out

        def listing(user, group):
            db, u, m = ctx(user, group)
            out = location.list_locations(group, m, u, db)
            db.close()
            return out

        # ---------- 1) 접근통제 ----------
        with Session(engine) as db:
            anonymous = Request({"type": "http", "headers": [], "query_string": b""})
            check(status_of(lambda: get_current_user(anonymous, None, db)) == 401, "로그인 안 한 요청은 401")
            check(status_of(lambda: require_group_member(11, db.get(User, 9), db)) == 403, "그룹 멤버가 아니면 403")
            check(status_of(lambda: require_group_member(999, db.get(User, 1), db)) == 403, "없는 그룹도 같은 403 (존재 여부 숨김)")

        # ---------- 2) 좌표를 격자로 바꾸기 ----------
        c1 = snap_to_grid(37.55471, 126.97071)
        c2 = snap_to_grid(37.55499, 126.97099)
        check(c1 == c2, "가까운 두 지점은 같은 격자 칸의 중심값이 된다")
        check(c1 != (37.55471, 126.97071), "정확한 좌표가 그대로 남지 않는다")
        check(abs(c1[0] - 37.55471) <= LAT_STEP / 2 and abs(c1[1] - 126.97071) <= LNG_STEP / 2, "격자 중심은 원래 위치에서 반 칸 이내")
        check(snap_to_grid(37.55471, 126.97071) == c1, "같은 입력은 항상 같은 결과")

        # ---------- 3) 공유 시작 ----------
        reset_clock()
        exact_lat, exact_lng = 37.5612345, 126.9812345
        out = share(1, 11, exact_lat, exact_lng)
        check(out.mine and out.mode == "ten_min", "공유 시작 응답: 내 위치, 10분 모드")
        check((out.lat, out.lng) == snap_to_grid(exact_lat, exact_lng), "응답 좌표는 격자 중심값")
        check(out.lat != exact_lat and out.lng != exact_lng, "응답에 정확한 좌표가 없다")
        check(out.expires_at - out.updated_at == timedelta(minutes=10), "공유는 10분 동안 유지")
        with Session(engine) as db:
            row = db.get(LocationShare, (11, 1))
            check((row.cell_lat, row.cell_lng) == (out.lat, out.lng), "DB 에도 격자 중심만 저장")
            msgs = db.scalars(select(Message).where(Message.group_id == 11)).all()
        check(len(msgs) == 1 and msgs[0].text == location.share_notice("ten_min") and msgs[0].user_id == 1, "공유 시작 알림이 채팅에 남는다")
        check(not any(ch.isdigit() for ch in msgs[0].text.replace("10", "")), "채팅 알림에 좌표·숫자 위치 정보가 없다")

        # ---------- 4) 1회 공유 ----------
        out2 = share(2, 11, 37.57, 126.99, mode="once")
        check(out2.mode == "once", "1회 공유로 시작")
        db, u, m = ctx(2, 11)
        check(status_of(lambda: location.update_position(11, PositionIn(lat=37.6, lng=127.0), m, u, db)) == 409, "1회 공유는 위치를 갱신할 수 없다 (409)")
        db.close()
        with Session(engine) as db:
            texts = [x.text for x in db.scalars(select(Message).where(Message.group_id == 11, Message.user_id == 2)).all()]
        check(texts == [location.share_notice("once")], "1회 공유 알림 문장")

        # ---------- 5) 갱신 ----------
        db, u, m = ctx(1, 11)
        check(status_of(lambda: location.update_position(11, PositionIn(lat=37.6, lng=127.0), m, u, db)) == 429, "공유 직후 너무 빨리 갱신하면 429")
        db.close()
        clock[0] += timedelta(seconds=location.MIN_UPDATE_SECONDS + 1)
        db, u, m = ctx(1, 11)
        before = db.get(LocationShare, (11, 1)).expires_at
        upd = location.update_position(11, PositionIn(lat=37.6000, lng=127.0000), m, u, db)
        check((upd.lat, upd.lng) == snap_to_grid(37.6, 127.0), "갱신한 위치도 격자 중심값")
        check(db.get(LocationShare, (11, 1)).expires_at == before, "갱신해도 만료 시간은 늘어나지 않는다")
        db.close()
        db, u, m = ctx(3, 11)
        check(status_of(lambda: location.update_position(11, PositionIn(lat=37.6, lng=127.0), m, u, db)) == 409, "공유한 적 없으면 갱신 불가 (409)")
        db.close()

        # ---------- 6) 목록 ----------
        share(4, 12, 37.5, 127.0)  # 다른 그룹 사람
        names = {x.user_id: x for x in listing(1, 11)}
        check(set(names) == {1, 2}, "같은 그룹에서 공유 중인 사람만 보인다 (다른 그룹·공유 안 한 사람 제외)")
        check(names[1].mine and not names[2].mine, "내 위치에만 mine 표시")
        check(all(x.area == "테스트동" for x in names.values()), "주변 지명이 함께 나온다")
        check(set(x.user_id for x in listing(4, 12)) == {4}, "다른 그룹에서는 그 그룹 사람만")

        # ---------- 7) 중단 ----------
        db, u, m = ctx(2, 11)
        location.stop_sharing(11, m, u, db)
        location.stop_sharing(11, m, u, db)  # 두 번 눌러도 오류 없음
        row = db.get(LocationShare, (11, 2))
        check(row.cell_lat is None and row.cell_lng is None and row.stopped_at is not None, "중단하면 좌표를 즉시 지우고 중단 시각을 남긴다")
        db.close()
        check(set(x.user_id for x in listing(1, 11)) == {1}, "중단한 사람은 목록에서 빠진다")
        db, u, m = ctx(3, 11)
        location.stop_sharing(11, m, u, db)  # 공유한 적 없어도 오류 없음
        db.close()
        check(True, "공유한 적 없는 사람이 중단을 눌러도 오류 없음")

        # ---------- 8) 그룹 탈퇴 / 만료 ----------
        share(3, 11, 37.58, 126.98)
        check(set(x.user_id for x in listing(1, 11)) == {1, 3}, "새로 공유한 멤버가 보인다")
        with Session(engine) as db:
            db.delete(db.get(GroupMember, (11, 3)))
            db.commit()
        check(set(x.user_id for x in listing(1, 11)) == {1}, "그룹을 나간 사람의 위치는 제외")
        clock[0] += timedelta(minutes=11)
        check(listing(1, 11) == [], "10분이 지나면 위치가 사라진다")
        with Session(engine) as db:
            left = db.scalars(select(LocationShare).where(LocationShare.group_id == 11)).all()
        check(left == [], "만료된 행은 정리되어 지워진다")
        db, u, m = ctx(1, 11)
        check(status_of(lambda: location.update_position(11, PositionIn(lat=37.6, lng=127.0), m, u, db)) == 409, "만료된 뒤에는 갱신 불가 (409)")
        db.close()

        # ---------- 9) Meet Mode: 약속 고르기 ----------
        reset_clock()
        with Session(engine) as db:
            db.add_all(
                GroupMember(group_id=11, user_id=u, role="member") for u in (3,)
            )
            db.commit()

        def arrivals_of(user, group=11):
            db, u, m = ctx(user, group)
            out = arrivals.arrivals(group, m, u, db)
            db.close()
            return out

        def add_meeting(title, minutes, status="confirmed", with_coords=True, group=11):
            with Session(engine) as db:
                mt = Meeting(
                    group_id=group, title=title, location="서울역", status=status,
                    meeting_time=datetime.now(timezone.utc) + timedelta(minutes=minutes),
                    place_lat=DEST_LAT if with_coords else None,
                    place_lng=DEST_LNG if with_coords else None,
                )
                db.add(mt)
                db.commit()
                return mt.id

        def clear_meetings():
            with Session(engine) as db:
                for mt in db.scalars(select(Meeting)).all():
                    db.delete(mt)
                db.commit()

        check(arrivals_of(1).meeting is None and arrivals_of(1).members == [], "약속이 없으면 Meet Mode 는 비어 있다")
        add_meeting("너무 일찍", 240)  # 4시간 뒤
        add_meeting("이미 끝남", -40)  # 40분 전
        add_meeting("취소됨", 10, status="cancelled")
        add_meeting("투표 중", 10, status="pending")
        check(arrivals_of(1).meeting is None, "3시간보다 먼 약속·시작 30분 넘은 약속·취소·미확정 약속은 고르지 않는다")
        near = add_meeting("가까운 약속", 60)
        add_meeting("조금 먼 약속", 150)
        add_meeting("다른 그룹 약속", 5, group=12)
        out = arrivals_of(1)
        check(out.meeting is not None and out.meeting.id == near, "시간이 가장 가까운 확정 약속 하나를 고른다 (다른 그룹 약속 제외)")
        clear_meetings()
        add_meeting("방금 시작", -20)
        check(arrivals_of(1).meeting is not None, "시작 30분 뒤까지는 Meet Mode 가 열려 있다")

        # ---------- 10) Meet Mode: 도착 현황 ----------
        clear_meetings()
        mid = add_meeting("서울역 모임", 30)
        arrivals._place_cache.clear()
        with Session(engine) as db:
            for s in db.scalars(select(LocationShare)).all():
                db.delete(s)
            db.commit()
        reset_clock()
        share(1, 11, DEST_LAT, DEST_LNG)            # 장소에 있는 사람
        share(2, 11, DEST_LAT + 0.03, DEST_LNG)     # 약 3km 떨어진 사람
        out = arrivals_of(1)                         # 3번은 공유 안 함
        by = {x.user_id: x for x in out.members}
        check(out.meeting.id == mid and out.destination_known and out.arrive_meters == arrivals.ARRIVE_METERS, "약속과 도착 기준 거리를 알려 준다")
        check(by[1].status == "arrived", "장소 근처에 있으면 arrived")
        check(by[2].status == "moving", "멀리 있으면 moving")
        check(by[3].status == "not_sharing", "공유 안 한 사람은 not_sharing")
        check(by[3].distance_m is None, "공유 안 한 사람에게는 거리를 주지 않는다")
        check(by[2].distance_m is not None and by[2].distance_m % arrivals.DISTANCE_STEP == 0 and by[2].distance_m >= 2000, "거리는 100m 단위로만 준다")
        check(by[1].mine and not by[2].mine, "내 상태에만 mine 표시")
        s = out.summary
        check((s.arrived, s.moving, s.sharing, s.not_sharing) == (1, 1, 0, 1), "요약 숫자가 멤버 상태와 맞다")
        dumped = out.model_dump_json()
        check("lat" not in dumped and "lng" not in dumped, "응답 어디에도 좌표가 없다")
        check([x.user_id for x in out.members] == sorted(x.user_id for x in out.members), "멤버는 번호 순서로 항상 같은 순서")

        # 공유가 끝나면 도착 상태도 사라진다 (도착 여부를 저장하지 않는다)
        db, u, m = ctx(1, 11)
        location.stop_sharing(11, m, u, db)
        db.close()
        check({x.user_id: x.status for x in arrivals_of(2).members}[1] == "not_sharing", "공유를 끝내면 not_sharing 으로 돌아간다")

        # ---------- 11) 장소 좌표를 모르는 약속 ----------
        clear_meetings()
        add_meeting("좌표 없는 약속", 30, with_coords=False)
        arrivals._place_cache.clear()
        out = arrivals_of(1)
        by = {x.user_id: x for x in out.members}
        check(out.destination_known is False, "장소 좌표를 못 찾으면 destination_known 이 False")
        check(by[2].status == "sharing" and by[2].distance_m is None, "좌표를 모르면 공유 중인 사람은 sharing, 거리 없음")
        check(by[1].status == "not_sharing", "공유 안 한 사람은 그대로 not_sharing")

        # ---------- 12) Meet Mode 접근통제 ----------
        with Session(engine) as db:
            check(status_of(lambda: require_group_member(11, db.get(User, 9), db)) == 403, "Meet Mode 도 그룹 멤버가 아니면 403")

    print(f"\n{checks} checks passed")


if __name__ == "__main__":
    main()