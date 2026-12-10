"""지난 기록 자동 생성(records_sync) + 지명 조회(geo) 검증.
카카오 API 는 가짜로 대체하고 임시 SQLite 만 쓴다. 실제 네트워크 접속은 없다.
backend 폴더에서:  python tests/test_records_geo.py
"""
import os
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

os.environ["DATABASE_URL"] = "sqlite://"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import requests
from sqlalchemy import BigInteger, create_engine, select, text
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from app import geo, records_sync as rs
from app.db import Base
from app.models import Group, MeetingRecord, Photo, User


@compiles(BigInteger, "sqlite")
def sqlite_big_integer(element, compiler, **kw):
    return "INTEGER"


checks = 0


def check(cond, label):
    global checks
    assert cond, label
    checks += 1
    print(f"PASS {label}")


class FakeResponse:
    def __init__(self, data=None, fail=False):
        self._data, self._fail = data, fail

    def raise_for_status(self):
        if self._fail:
            raise requests.HTTPError("boom")

    def json(self):
        return self._data


def main():
    # ---------- 1) 날짜 도우미 ----------
    check(rs.to_kst_date("2026-03-05") == date(2026, 3, 5), "날짜 문자열")
    check(rs.to_kst_date("2026-03-05T20:00:00Z") == date(2026, 3, 6), "UTC 저녁 8시는 한국 시간으로 다음 날")
    check(rs.to_kst_date("2026-03-05T14:59:59+00:00") == date(2026, 3, 5), "UTC 14:59 는 한국 시간 같은 날 23:59")
    check(rs.to_kst_date("엉터리") is None, "알 수 없는 문자열은 None")
    check(rs.to_kst_date(None) is None and rs.to_kst_date(123) is None, "None·숫자는 None")
    check(rs.to_kst_date(date(2026, 1, 1)) == date(2026, 1, 1), "date 는 그대로")
    check(rs.to_kst_date(datetime(2026, 1, 1, 23, 0)) == date(2026, 1, 1), "시간대 없는 datetime 은 날짜만 쓴다")
    check(rs.to_kst_date(datetime(2026, 1, 1, 16, 0, tzinfo=timezone.utc)) == date(2026, 1, 2), "시간대 있는 datetime 은 한국 시간으로 변환")
    start, end = rs.kst_day_bounds(date(2026, 3, 5))
    check(start == datetime(2026, 3, 4, 15, 0, tzinfo=timezone.utc) and end == datetime(2026, 3, 5, 15, 0, tzinfo=timezone.utc), "한국 하루 = UTC 전날 15시 ~ 당일 15시")
    check(end - start == timedelta(days=1), "하루는 24시간")

    # ---------- 2) records_sync (임시 DB) ----------
    with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
        engine = create_engine(f"sqlite:///{Path(tmp) / 't.sqlite'}", connect_args={"check_same_thread": False})
        Base.metadata.create_all(engine)
        today = datetime.now(rs.KST).date()
        past, future = today - timedelta(days=5), today + timedelta(days=5)

        with Session(engine) as s:
            s.add(User(id=1, nickname="u1", status="active"))
            s.flush()
            s.add_all([Group(id=11, name="g", created_by=1), Group(id=12, name="h", created_by=1)])
            s.commit()

        def make_meetings(columns_sql, rows):
            with engine.begin() as c:
                c.execute(text("DROP TABLE IF EXISTS meetings"))
                if columns_sql:
                    c.execute(text(f"CREATE TABLE meetings ({columns_sql})"))
                    for r in rows:
                        c.execute(text(r))
            rs.clear_columns_cache()

        full = "id INTEGER PRIMARY KEY, group_id INTEGER, title TEXT, location TEXT, meeting_time TEXT, status TEXT, place_id TEXT, place_address TEXT, place_lat REAL, place_lng REAL"

        def ins(i, g, title, when, status="confirmed", place="서울역", lat="NULL"):
            return f"INSERT INTO meetings VALUES ({i},{g},'{title}','{place}','{when}','{status}',NULL,NULL,{lat},NULL)"

        # 표가 없으면 아무 일도 없다
        make_meetings(None, [])
        with Session(engine) as s:
            check(rs.load_confirmed_meetings(s, 11) == [], "meetings 표가 없으면 빈 목록 (기능은 멈추지 않는다)")
            rs.sync_group_records(s, 11)
            check(s.scalars(select(MeetingRecord)).all() == [], "표가 없어도 sync 는 조용히 끝난다")

        # 필수 컬럼이 없으면 빈 목록
        make_meetings("x INTEGER", [])
        with Session(engine) as s:
            check(rs.load_confirmed_meetings(s, 11) == [], "id·group_id 컬럼이 없으면 빈 목록")

        make_meetings(full, [
            ins(1, 11, "지난 약속", f"{past}T10:00:00+00:00", lat="37.5"),
            ins(2, 11, "다가올 약속", f"{future}T10:00:00+00:00"),
            ins(3, 11, "오늘 약속", f"{today}T10:00:00+09:00"),
            ins(4, 11, "투표중", f"{past}T10:00:00+00:00", status="pending"),
            ins(5, 12, "다른 그룹", f"{past}T10:00:00+00:00"),
            ins(6, 11, "  ", f"{past - timedelta(days=1)}T10:00:00+00:00"),
        ])
        with Session(engine) as s:
            got = rs.load_confirmed_meetings(s, 11)
            ids = [m.id for m in got]
            check(ids == [6, 3, 2, 1], "확정된 약속만, 이 그룹 것만, 최신 번호 순")
            check(4 not in ids and 5 not in ids, "투표중·다른 그룹 약속은 빠진다")
            m1 = next(m for m in got if m.id == 1)
            check(m1.title == "지난 약속" and m1.place_name == "서울역" and m1.meet_date == past and m1.place_lat == 37.5, "제목·장소·날짜·좌표를 읽는다")
            check(next(m for m in got if m.id == 6).title == "약속 6", "제목이 비어 있으면 '약속 번호'로 채운다")

            rs.sync_group_records(s, 11)
            recs = {r.meeting_id: r for r in s.scalars(select(MeetingRecord)).all()}
            check(set(recs) == {1, 6}, "날짜가 지난 확정 약속만 기록이 생긴다 (오늘·미래·투표중·다른 그룹은 제외)")
            check(recs[1].created_by is None and recs[1].meet_date == past and recs[1].title == "지난 약속", "자동 기록: 만든 사람 없음, 약속 날짜·제목 복사")
            check(recs[1].place_lat == 37.5 and recs[6].place_lat is None, "좌표가 있는 약속만 기록에 좌표를 남긴다")

            rs.sync_group_records(s, 11)
            check(len(s.scalars(select(MeetingRecord)).all()) == 2, "sync 를 다시 돌려도 중복 기록이 생기지 않는다")
            again = rs.ensure_record(s, 11, got[-1])
            check(again.id == recs[1].id or again.id == recs[6].id, "ensure_record 는 이미 있으면 기존 기록을 돌려준다")


        # 오늘 약속이 정확히 하나일 때만 사진이 붙는다
        def fake_photo(s, name):
            cols = {c.name for c in Photo.__table__.columns if not c.nullable and not c.primary_key and c.default is None and c.server_default is None}
            data = {}
            for c in Photo.__table__.columns:
                if c.name in cols:
                    t = str(c.type).upper()
                    data[c.name] = 11 if c.name == "group_id" else (1 if "INT" in t else ("x" + name))
            ph = Photo(**data)
            s.add(ph)
            s.commit()
            return ph

        with Session(engine) as s:
            ph = fake_photo(s, "a")
            rs.auto_link_photos(s, 11, [ph])
            rec_today = s.scalar(select(MeetingRecord).where(MeetingRecord.meeting_id == 3))
            check(rec_today is not None and ph.record_id == rec_today.id, "오늘 확정된 약속이 하나면 사진이 그 기록에 붙는다")

            rec_today.deleted = True
            s.commit()
            ph2 = fake_photo(s, "b")
            rs.auto_link_photos(s, 11, [ph2])
            check(ph2.record_id is None, "사용자가 지운 기록에는 사진을 다시 붙이지 않는다")

        make_meetings(full, [
            ins(1, 11, "오늘 A", f"{today}T10:00:00+09:00"),
            ins(2, 11, "오늘 B", f"{today}T20:00:00+09:00"),
        ])
        with Session(engine) as s:
            ph3 = fake_photo(s, "c")
            rs.auto_link_photos(s, 11, [ph3])
            check(ph3.record_id is None, "오늘 약속이 둘이면 엉뚱한 곳에 섞이지 않게 아무것도 하지 않는다")
        make_meetings(None, [])
        with Session(engine) as s:
            ph4 = fake_photo(s, "d")
            rs.auto_link_photos(s, 11, [ph4])
            check(ph4.record_id is None, "약속 표가 없어도 업로드는 그대로 성공한다")

        # 컬럼 이름이 달라도 읽는다 (name / date / place)
        make_meetings("id INTEGER PRIMARY KEY, group_id INTEGER, name TEXT, date TEXT, place TEXT",
                      [f"INSERT INTO meetings VALUES (1,11,'다른 구조','{past}','홍대')"])
        with Session(engine) as s:
            got = rs.load_confirmed_meetings(s, 11)
            check(len(got) == 1 and got[0].title == "다른 구조" and got[0].place_name == "홍대" and got[0].meet_date == past, "컬럼 이름이 달라도 후보 이름 중 있는 것을 쓴다")

    # ---------- 3) geo ----------
    geo._cache.clear()
    with patch.dict(os.environ, {}, clear=False):
        os.environ.pop("KAKAO_REST_API_KEY", None)
        with patch("app.geo.requests.get") as g:
            check(geo._kakao_get("x", {}) is None and not g.called, "API 키가 없으면 요청 자체를 하지 않는다")
            check(geo.area_name(37.5, 127.0) is None, "키가 없으면 지명은 None")

    os.environ["KAKAO_REST_API_KEY"] = "k"
    with patch("app.geo.requests.get", return_value=FakeResponse({"documents": [1]})) as g:
        out = geo._kakao_get("search/category.json", {"a": 1})
        check(out == {"documents": [1]}, "정상 응답은 JSON 을 돌려준다")
        check(g.call_args.kwargs["headers"]["Authorization"] == "KakaoAK k" and g.call_args.kwargs["timeout"] == 2, "KakaoAK 헤더와 2초 타임아웃")
    with patch("app.geo.requests.get", return_value=FakeResponse(fail=True)):
        check(geo._kakao_get("x", {}) is None, "HTTP 오류는 None")
    with patch("app.geo.requests.get", side_effect=requests.ConnectionError()):
        check(geo._kakao_get("x", {}) is None, "연결 오류는 None")

    subway = {"documents": [{"place_name": "홍대입구역 2호선"}]}
    region = {"documents": [{"region_type": "B", "region_2depth_name": "법정구", "region_3depth_name": "법정동"},
                            {"region_type": "H", "region_2depth_name": "마포구", "region_3depth_name": "서교동"}]}
    with patch("app.geo._kakao_get", return_value=subway) as k:
        check(geo._lookup(37.55, 126.92) == "홍대입구역 근처", "가까운 지하철역이 있으면 '역 근처'")
        check(k.call_args.args[1]["radius"] == 1000 and k.call_args.args[1]["category_group_code"] == "SW8", "1km 안 지하철역(SW8) 검색")
    with patch("app.geo._kakao_get", side_effect=[{"documents": []}, region]):
        check(geo._lookup(37.55, 126.92) == "마포구 서교동", "지하철역이 없으면 행정동(H) 이름")
    with patch("app.geo._kakao_get", side_effect=[None, {"documents": [{"region_type": "B", "region_2depth_name": "강남구"}]}]):
        check(geo._lookup(1, 1) == "강남구", "행정동이 없으면 첫 지역, 빈 이름은 건너뛴다")
    with patch("app.geo._kakao_get", side_effect=[None, None]):
        check(geo._lookup(1, 1) is None, "둘 다 실패하면 None")
    with patch("app.geo._kakao_get", side_effect=[{"documents": []}, {"documents": [{"region_type": "H"}]}]):
        check(geo._lookup(1, 1) is None, "이름이 비어 있으면 None")

    # 캐시
    geo._cache.clear()
    with patch("app.geo._lookup", return_value="성수역 근처") as lk:
        check(geo.area_name(37.5446, 127.0557) == "성수역 근처", "area_name 결과")
        geo.area_name(37.5446, 127.0557)
        check(lk.call_count == 1, "같은 좌표는 캐시에서 가져온다")
        check(geo._cache[(37.5446, 127.0557)][1] - __import__("time").time() > 23 * 3600, "성공은 하루 동안 기억")
    geo._cache.clear()
    with patch("app.geo._lookup", return_value=None) as lk:
        geo.area_name(1.0, 1.0)
        geo.area_name(1.0, 1.0)
        check(lk.call_count == 1, "실패도 잠깐은 다시 묻지 않는다")
        check(geo._cache[(1.0, 1.0)][1] - __import__("time").time() <= 61, "실패는 1분만 기억")
    geo._cache[(1.0, 1.0)] = (None, 0)
    with patch("app.geo._lookup", return_value="복구") as lk:
        check(geo.area_name(1.0, 1.0) == "복구", "실패 캐시가 만료되면 다시 조회")
    geo._cache.clear()
    with patch("app.geo.MAX_CACHE", 3), patch("app.geo._lookup", return_value="a"):
        for i in range(5):
            geo.area_name(float(i), 0.0)
        check(len(geo._cache) <= 3, "캐시가 가득 차면 비워서 무한히 커지지 않는다")

    print(f"\n{checks} checks passed")


if __name__ == "__main__":
    main()
