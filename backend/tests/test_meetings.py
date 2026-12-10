"""약속 만들기·수정·삭제 / 달력(되는 날·안 되는 날) / 약속 후보 투표·확정 검증.
임시 SQLite 만 쓰고 공유 DB 에는 접속하지 않는다.
backend 폴더에서:  python tests/test_meetings.py
"""
import os
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

os.environ["DATABASE_URL"] = "sqlite://"
os.environ["ALLOW_DEV_AUTH"] = "false"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import BigInteger, create_engine, select
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from app.db import Base
from app.deps.auth import require_group_member
from app.models import (
    Group, GroupMember, Meeting, MeetingCandidate, MeetingParticipant, MeetingRecord, MeetingVote,
    MemberAvailability, User,
)
from app.records_sync import KST
from app.routers import meetings as mt
from app.routers import messages as _messages_model  # noqa: F401


@compiles(BigInteger, "sqlite")
def sqlite_big_integer(element, compiler, **kw):
    return "INTEGER"


checks = 0


def check(cond, label):
    global checks
    assert cond, label
    checks += 1
    print(f"PASS {label}")


def code_of(fn):
    try:
        fn()
    except HTTPException as e:
        return e.status_code
    return 0


def rejects(model, **data):
    try:
        model(**data)
    except ValidationError:
        return True
    return False


def at(days=3, hour=18, minute=0):
    """오늘로부터 며칠 뒤 한국 시간 hour:minute. sqlite 는 시간대를 버리므로 UTC 로 바꿔서 쓴다."""
    base = datetime.now(KST).replace(hour=hour, minute=minute, second=0, microsecond=0)
    return (base + timedelta(days=days)).astimezone(timezone.utc)


def main():
    with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
        engine = create_engine(f"sqlite:///{Path(tmp) / 't.sqlite'}", connect_args={"check_same_thread": False})
        Base.metadata.create_all(engine)
        with Session(engine) as s:
            s.add_all([User(id=i, nickname=f"u{i}", status="active") for i in (1, 2, 3, 9)])
            s.flush()
            s.add_all([Group(id=11, name="g11", created_by=1), Group(id=12, name="g12", created_by=9)])
            s.flush()
            s.add_all([
                GroupMember(group_id=11, user_id=1, role="owner"),
                GroupMember(group_id=11, user_id=2, role="member"),
                GroupMember(group_id=11, user_id=3, role="member"),
                GroupMember(group_id=12, user_id=9, role="owner"),
            ])
            s.commit()

        def ctx(user, group=11):
            s = Session(engine, expire_on_commit=False)
            u = s.get(User, user)
            return s, u, require_group_member(group, u, s)

        def create(user, body, group=11):
            s, u, m = ctx(user, group)
            try:
                return mt.create_meeting(group, body, m, u, s)
            finally:
                s.close()

        def new(title="모임", when=None, **kw):
            return mt.MeetingCreate(title=title, location=kw.pop("location", "서울역"), meeting_time=when or at(3), **kw)

        # ---------- 1) 약속 만들기 ----------
        a = create(1, new("  첫 약속  ", at(3, 18), location="  서울역  ", place_id="p1", place_address="주소", place_lat=37.55, place_lng=126.97))
        check(a["title"] == "첫 약속" and a["location"] == "서울역", "제목·장소 앞뒤 공백을 지운다")
        check(a["status"] == "confirmed" and a["created_by"] == 1 and a["group_id"] == 11, "바로 확정, 만든 사람 기록")
        check(a["place_lat"] == 37.55 and a["place_id"] == "p1", "장소를 검색해 골랐으면 좌표가 저장된다")
        b = create(1, new("좌표 없음", at(4), place_id="x", place_address="y", place_lat=37.5))
        check(b["place_lat"] is None and b["place_id"] is None and b["place_address"] is None, "좌표가 한쪽만 오면 장소 정보를 저장하지 않는다")

        check(code_of(lambda: create(1, new(when=at(-1)))) == 400, "지난 날짜로는 만들 수 없다 (400)")
        today_late = datetime.now(KST).replace(hour=23, minute=59, second=0, microsecond=0)
        check(code_of(lambda: create(1, new("오늘", today_late))) in (0, 409), "오늘 날짜는 만들 수 있다")
        check(code_of(lambda: create(1, new(status="pending"))) == 400, "직접 만드는 약속은 확정 상태만 가능 (400)")
        for bad in (dict(title=""), dict(location=""), dict(title="가" * 101), dict(place_lat=91), dict(place_lng=181)):
            data = dict(title="t", location="l", meeting_time=at(5))
            data.update(bad)
            check(rejects(mt.MeetingCreate, **data), f"약속 입력 검증: {bad}")
        s, u, m = ctx(1)
        check(code_of(lambda: mt.create_meeting(11, mt.MeetingCreate(title="   ", location="x", meeting_time=at(9)), m, u, s)) == 400, "공백뿐인 제목은 400")
        s.close()

        # 시간 겹침: 60분 안은 거절, 딱 60분 간격은 허용
        check(code_of(lambda: create(2, new("겹침", at(3, 18, 30)))) == 409, "확정된 약속과 60분 안에 겹치면 409")
        check(code_of(lambda: create(2, new("겹침2", at(3, 17, 30)))) == 409, "앞쪽으로 60분 안에 겹쳐도 409")
        ok = create(2, new("딱 60분 뒤", at(3, 19, 0)))
        check(ok["id"] != a["id"], "정확히 60분 간격이면 허용")
        check(create(9, new("다른 그룹 같은 시간", at(3, 18)), group=12)["group_id"] == 12, "다른 그룹의 약속과는 겹침을 보지 않는다")

        # 참여 멤버
        c = create(1, new("참여자", at(6), participant_ids=[3, 2, 3]))
        check(c["participant_ids"] == [2, 3], "참여 멤버는 중복 없이 번호 순서로 저장")
        check(code_of(lambda: create(1, new("외부인", at(7), participant_ids=[2, 9]))) == 400, "이 그룹 멤버가 아닌 사람은 고를 수 없다 (400)")

        # ---------- 2) 접근통제 ----------
        with Session(engine) as s:
            check(code_of(lambda: require_group_member(11, s.get(User, 9), s)) == 403, "그룹 밖 사람은 약속 API 전체가 403")

        # ---------- 3) 목록 / 상세 ----------
        s, u, m = ctx(2)
        lst = mt.list_meetings(11, False, m, u, s)
        check([x["id"] for x in lst] == sorted((x["id"] for x in lst), key=lambda i: next(y["meeting_time"] for y in lst if y["id"] == i)), "약속은 시간 순서")
        check(all(x["group_id"] == 11 for x in lst), "다른 그룹 약속은 섞이지 않는다")
        mine2 = mt.list_meetings(11, True, m, u, s)
        check(c["id"] in [x["id"] for x in mine2] and a["id"] in [x["id"] for x in mine2], "mine=true: 내가 참여하거나 참여자를 안 정한 약속")
        s.close()
        s, u, m = ctx(1)
        no_c = [x["id"] for x in mt.list_meetings(11, True, m, u, s)]
        check(c["id"] not in no_c and a["id"] in no_c, "mine=true: 참여자를 정했는데 내가 빠졌으면 안 보인다")
        check(mt.get_meeting(11, a["id"], m, s)["title"] == "첫 약속", "상세 조회")
        check(code_of(lambda: mt.get_meeting(11, 99999, m, s)) == 404, "없는 약속은 404")
        other_group = create(9, new("남의 그룹", at(20)), group=12)
        check(code_of(lambda: mt.get_meeting(11, other_group["id"], m, s)) == 404, "다른 그룹의 약속 번호를 넣으면 404")
        s.close()

        # ---------- 4) 약속 수정 ----------
        with Session(engine) as s:
            s.add(MeetingRecord(group_id=11, meeting_id=a["id"], title="첫 약속", meet_date=at(3).date()))
            s.commit()
        s, u, m = ctx(2)  # 일반 멤버도 수정 가능
        out = mt.update_meeting(11, a["id"], mt.MeetingUpdate(meeting_time=at(10, 12)), m, s)
        check(out["meeting_time"][:16] == at(10, 12).strftime("%Y-%m-%dT%H:%M"), "날짜 수정")
        rec = s.scalar(select(MeetingRecord).where(MeetingRecord.meeting_id == a["id"]))
        check(rec.meet_date == at(10, 12).date(), "지난 기록의 날짜도 같이 맞춰진다")
        check(code_of(lambda: mt.update_meeting(11, a["id"], mt.MeetingUpdate(meeting_time=at(6, 18, 30)), m, s)) == 409, "수정한 시간이 다른 약속과 겹치면 409")
        same = mt.update_meeting(11, a["id"], mt.MeetingUpdate(meeting_time=at(10, 12)), m, s)
        check(same["id"] == a["id"], "시간이 그대로면 자기 자신과 겹침 검사를 하지 않는다")
        check(code_of(lambda: mt.update_meeting(11, a["id"], mt.MeetingUpdate(meeting_time=None), m, s)) == 400, "날짜를 null 로 보내면 400")

        out = mt.update_meeting(11, a["id"], mt.MeetingUpdate(location="  새 장소 ", place_id="n1", place_address="새 주소", place_lat=37.1, place_lng=127.1), m, s)
        check(out["location"] == "새 장소" and out["place_lat"] == 37.1, "장소를 보내면 이름과 좌표가 통째로 바뀐다")
        rec = s.scalar(select(MeetingRecord).where(MeetingRecord.meeting_id == a["id"]))
        check(rec.place_name == "새 장소" and rec.place_lat == 37.1, "기록의 장소도 같이 바뀐다")
        out = mt.update_meeting(11, a["id"], mt.MeetingUpdate(location="이름만"), m, s)
        check(out["place_lat"] is None and out["place_id"] is None, "좌표 없이 이름만 보내면 이전 좌표는 비워진다")
        check(code_of(lambda: mt.update_meeting(11, a["id"], mt.MeetingUpdate(location="   "), m, s)) == 400, "공백뿐인 장소는 400")
        out = mt.update_meeting(11, a["id"], mt.MeetingUpdate(participant_ids=[1, 3]), m, s)
        check(out["participant_ids"] == [1, 3], "참여 멤버를 통째로 바꾼다")
        out = mt.update_meeting(11, a["id"], mt.MeetingUpdate(participant_ids=[]), m, s)
        check(out["participant_ids"] == [], "빈 목록이면 모두 비운다")
        check(code_of(lambda: mt.update_meeting(11, a["id"], mt.MeetingUpdate(participant_ids=[9]), m, s)) == 400, "그룹 밖 사람은 참여 멤버로 고를 수 없다")
        before = mt.get_meeting(11, a["id"], m, s)["location"]
        mt.update_meeting(11, a["id"], mt.MeetingUpdate(), m, s)
        check(mt.get_meeting(11, a["id"], m, s)["location"] == before, "아무것도 안 보내면 아무것도 안 바뀐다")
        check(code_of(lambda: mt.update_meeting(11, other_group["id"], mt.MeetingUpdate(location="x"), m, s)) == 404, "다른 그룹 약속은 수정할 수 없다 (404)")
        s.close()

        # 확정이 아닌 약속은 수정·삭제 불가
        with Session(engine) as s:
            pend = Meeting(group_id=11, title="투표중", location="x", meeting_time=at(30), status="pending")
            s.add(pend)
            s.commit()
            pid = pend.id
        s, u, m = ctx(1)
        check(code_of(lambda: mt.update_meeting(11, pid, mt.MeetingUpdate(location="y"), m, s)) == 400, "확정되지 않은 약속은 수정 불가 (400)")
        check(code_of(lambda: mt.delete_meeting(11, pid, m, u, s)) == 400, "확정되지 않은 약속은 삭제 불가 (400)")

        # ---------- 5) 약속 삭제 ----------
        cid = c["id"]
        mt.delete_meeting(11, cid, m, u, s)
        check(s.get(Meeting, cid) is None, "약속을 삭제한다")
        check(s.scalars(select(MeetingParticipant).where(MeetingParticipant.meeting_id == cid)).all() == [], "참여 멤버 기록도 함께 지워진다")
        check(code_of(lambda: mt.delete_meeting(11, cid, m, u, s)) == 404, "이미 지운 약속은 404")
        check(code_of(lambda: mt.delete_meeting(11, other_group["id"], m, u, s)) == 404, "다른 그룹 약속은 지울 수 없다 (404)")
        s.close()

        # ---------- 6) 달력 (되는 날 / 안 되는 날) ----------
        d1, d2, d3 = (datetime.now(KST).date() + timedelta(days=n) for n in (2, 3, 4))

        def mark(user, days, status, period="all"):
            s, u, m = ctx(user)
            try:
                return mt.set_my_availability(11, mt.AvailabilitySet(days=days, status=status, period=period), m, u, s)
            finally:
                s.close()

        def view(start, end, user=1):
            s, u, m = ctx(user)
            try:
                return mt.list_availability(11, start, end, m, s)
            finally:
                s.close()

        mark(1, [d1, d2], "available")
        mark(2, [d1], "unavailable")
        got = view(d1, d3)
        check(len(got) == 3, "그룹 멤버끼리 서로의 표시를 볼 수 있다")
        check({(r["user_id"], r["day"], r["status"]) for r in got} == {(1, d1.isoformat(), "available"), (1, d2.isoformat(), "available"), (2, d1.isoformat(), "unavailable")}, "누가 어느 날 어떻게 표시했는지 나온다")
        mark(1, [d1], "available", "am")
        check([r["period"] for r in view(d1, d1) if r["user_id"] == 1] == ["am"], "되는 날은 오전/오후를 고를 수 있다")
        mark(1, [d1], "unavailable", "pm")
        check([r["period"] for r in view(d1, d1) if r["user_id"] == 1] == ["all"], "안 되는 날에는 시간대를 저장하지 않는다")
        mark(1, [d1], "unknown")
        check([r for r in view(d1, d1) if r["user_id"] == 1] == [], "unknown 은 내 표시를 지운다")
        check([r["user_id"] for r in view(d1, d1)] == [2], "내 표시를 바꿔도 다른 사람 표시는 그대로")
        mark(1, [d2, d2, d1], "available")
        check(len([r for r in view(d1, d3) if r["user_id"] == 1]) == 2, "같은 날짜를 여러 번 보내도 한 번만 저장")
        check(code_of(lambda: mark(1, [datetime.now(KST).date() - timedelta(days=1)], "available")) == 400, "지난 날짜는 바꿀 수 없다 (400)")
        check(code_of(lambda: mark(1, [datetime.now(KST).date() + timedelta(days=400)], "available")) == 400, "1년 이후 날짜는 표시할 수 없다 (400)")
        check(rejects(mt.AvailabilitySet, days=[], status="available"), "날짜가 비어 있으면 거절")
        check(rejects(mt.AvailabilitySet, days=[d1], status="maybe"), "알 수 없는 상태는 거절")
        check(code_of(lambda: view(d3, d1)) == 400, "끝 날짜가 시작 날짜보다 빠르면 400")
        check(code_of(lambda: view(d1, d1 + timedelta(days=mt.AVAILABILITY_MAX_DAYS + 1))) == 400, "조회 기간 제한 (400)")
        check(view(d1 + timedelta(days=30), d1 + timedelta(days=31)) == [], "표시가 없는 기간은 빈 목록")

        # ---------- 7) 후보 만들기 / 목록 ----------
        def cand(user, title="후보", location="장소", poll=None, group=11, **kw):
            s, u, m = ctx(user, group)
            try:
                return mt.create_candidate(group, mt.CandidateCreate(title=title, location=location, poll_id=poll, **kw), m, u, s)
            finally:
                s.close()

        c1 = cand(1, "  후보1  ", "  홍대  ", poll="P1")
        c2 = cand(1, "후보2", "강남", poll="P1")
        c3 = cand(1, "후보3", "잠실", poll="P1")
        o1 = cand(2, "다른 투표 후보1", "신촌", poll="P2")
        o2 = cand(2, "다른 투표 후보2", "이대", poll="P2")
        check(c1["title"] == "후보1" and c1["location"] == "홍대" and c1["created_by"] == 1, "후보 제목·장소 공백 제거, 만든 사람 기록")
        check(c1["meeting_time"] and c1["vote_count"] == 0 and c1["closed"] is False, "날짜를 안 보내면 만든 시각이 들어간다")
        check(rejects(mt.CandidateCreate, title="", location="x"), "빈 후보 제목은 거절")
        s, u, m = ctx(1)
        check(code_of(lambda: mt.create_candidate(11, mt.CandidateCreate(title="  ", location="x"), m, u, s)) == 400, "공백뿐인 후보 제목은 400")
        s.close()

        # ---------- 8) 투표 ----------
        def vote(user, cid, group=11):
            s, u, m = ctx(user, group)
            try:
                return mt.vote_candidate(group, cid, m, u, s)
            finally:
                s.close()

        def listing(user=1):
            s, u, m = ctx(user)
            try:
                return {x["id"]: x for x in mt.list_candidates(11, m, u, s)}
            finally:
                s.close()

        check(vote(1, c1["id"])["candidate_id"] == c1["id"], "투표 성공")
        vote(2, c1["id"])
        vote(3, c2["id"])
        info = listing(1)
        check(info[c1["id"]]["vote_count"] == 2 and info[c2["id"]]["vote_count"] == 1, "득표 수가 센다")
        check(info[c1["id"]]["voted_by_me"] is True and info[c2["id"]]["voted_by_me"] is False, "내가 투표한 항목 표시")
        check([v["user_id"] for v in info[c1["id"]]["voters"]] == [1, 2], "누가 투표했는지 닉네임과 함께 나온다")
        vote(1, c2["id"])
        info = listing(1)
        check(info[c1["id"]]["vote_count"] == 1 and info[c2["id"]]["vote_count"] == 2, "같은 투표에서 다시 누르면 표를 옮긴다 (한 사람 한 표)")
        vote(1, o1["id"])
        info = listing(1)
        check(info[c2["id"]]["vote_count"] == 2 and info[o1["id"]]["vote_count"] == 1, "다른 투표의 표는 그대로")
        check(code_of(lambda: vote(1, 99999)) == 404, "없는 후보에는 투표할 수 없다 (404)")
        check(code_of(lambda: vote(9, c1["id"], group=12)) == 404, "다른 그룹의 후보 번호로는 투표할 수 없다 (404)")

        # ---------- 9) 결과 / 확정 ----------
        s, u, m = ctx(1)
        res = mt.meeting_vote_results(11, m, s)
        check(res["highest_vote_count"] == 2 and res["winner_candidate_ids"] == [c2["id"]] and res["is_tie"] is False, "최다 득표 후보")
        s.close()

        def confirm(user, cid, tie=False):
            s, u, m = ctx(user)
            try:
                return mt.confirm_candidate(11, cid, tie, m, u, s)
            finally:
                s.close()

        check(code_of(lambda: confirm(2, c2["id"])) == 403, "투표를 만든 사람이 아니면 확정할 수 없다 (403)")
        check(code_of(lambda: confirm(1, c1["id"])) == 409, "최다 득표가 아닌 후보는 확정할 수 없다 (409)")
        z1 = cand(2, "무표 후보", "z", poll="Z")
        check(code_of(lambda: confirm(2, z1["id"])) == 400, "투표가 하나도 없으면 확정할 수 없다 (400)")
        done = confirm(1, c2["id"])
        check(done["candidate"]["chosen"] is True and done["candidate"]["closed"] is True, "확정하면 선택된 후보가 표시되고 투표가 닫힌다")
        info = listing(1)
        check(info[c1["id"]]["closed"] and info[c3["id"]]["closed"] and not info[c1["id"]]["chosen"], "같은 투표의 다른 후보도 닫히고 선택되지 않은 것으로 표시")
        check(info[o1["id"]]["closed"] is False, "다른 투표는 영향받지 않는다")
        check(code_of(lambda: confirm(1, c2["id"])) == 409, "이미 확정된 투표는 다시 확정할 수 없다 (409)")
        check(code_of(lambda: vote(2, c1["id"])) == 409, "확정된 투표에는 더 투표할 수 없다 (409)")
        with Session(engine) as s:
            check(s.scalars(select(Meeting).where(Meeting.title == "후보2")).all() == [], "투표를 확정해도 약속은 자동으로 만들어지지 않는다")

        # 동률
        t1 = cand(1, "동률1", "a", poll="T")
        t2 = cand(1, "동률2", "b", poll="T")
        vote(1, t1["id"])
        vote(2, t2["id"])
        s, u, m = ctx(1)
        res = mt.meeting_vote_results(11, m, s)
        s.close()
        byid = {x["id"]: x["vote_count"] for x in res["candidates"]}
        check(byid[t1["id"]] == 1 and byid[t2["id"]] == 1 and res["highest_vote_count"] == 2, "결과 조회는 그룹 전체 후보를 집계한다 (최고 득표는 그룹 전체 기준)")
        check(code_of(lambda: confirm(1, t1["id"])) == 409, "동률인데 선택 없이 확정하면 409")
        check(code_of(lambda: confirm(1, t1["id"], tie=True)) == 0, "동률이면 방장이 resolve_tie 로 하나를 골라 확정")
        t3 = cand(1, "동률3", "c", poll="T2")
        t4 = cand(1, "동률4", "d", poll="T2")
        t5 = cand(1, "동률5", "e", poll="T2")
        vote(1, t3["id"])
        vote(2, t4["id"])
        check(code_of(lambda: confirm(1, t5["id"], tie=True)) == 409, "동률이 아닌 후보를 골라 확정할 수 없다 (409)")

        # ---------- 10) 후보 삭제 ----------
        s, u, m = ctx(1)
        n = len(s.scalars(select(MeetingVote).where(MeetingVote.candidate_id == t3["id"])).all())
        mt.delete_candidate(11, t3["id"], m, s)
        check(s.get(MeetingCandidate, t3["id"]) is None, "후보를 삭제한다")
        check(n == 1 and s.scalars(select(MeetingVote).where(MeetingVote.candidate_id == t3["id"])).all() == [], "그 후보의 표도 함께 지워진다")
        check(code_of(lambda: mt.delete_candidate(11, t3["id"], m, s)) == 404, "이미 지운 후보는 404")
        s.close()

    print(f"\n{checks} checks passed")


if __name__ == "__main__":
    main()
