"""서버 전체(app.main) 연결 상태 + 장소 추천/교통 API(meeting_tools) + 별도 실행 진입점 검증.
외부 교통 API 는 가짜로 대체한다. 실제 네트워크 접속은 없다.
backend 폴더에서:  python tests/test_api_routes.py
"""
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ["DATABASE_URL"] = "sqlite://"
os.environ["ALLOW_DEV_AUTH"] = "false"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.deps.auth import get_current_user
from app.main import app
from meeting_tools import api as tools_api
from meeting_tools.recommendation.recommend_service import MAX_DEPARTURES, MIN_DEPARTURES
from meeting_tools.transit.kakao_route import TransitError
from meeting_tools.transit.tago_bus import TagoError

checks = 0


def check(cond, label):
    global checks
    assert cond, label
    checks += 1
    print(f"PASS {label}")


def rejects(model, **data):
    try:
        model(**data)
    except ValidationError:
        return True
    return False


def loc(x=127.0, y=37.5):
    return {"x": x, "y": y}


def main():
    client = TestClient(app, raise_server_exceptions=False)
    paths = set(app.openapi()["paths"])

    # ---------- 1) 서버 연결 상태 ----------
    r = client.get("/health")
    check(r.status_code == 200 and r.json() == {"status": "ok"}, "/health 는 로그인 없이 ok")
    check("app;dur=" in r.headers["Server-Timing"], "모든 응답에 처리 시간(Server-Timing)이 붙는다")
    check(r.headers.get("X-Content-Type-Options") == "nosniff", "보안 헤더가 붙는다 (hardening 설치)")
    check(all(client.get(p).status_code == 404 for p in ("/docs", "/redoc", "/openapi.json")), "운영 설정에서는 API 문서를 열 수 없다")
    for path in ("/auth/signup", "/auth/login", "/auth/me", "/auth/me/avatar", "/groups", "/memory/groups/{group_id}/photos",
                 "/groups/{group_id}/meetings", "/groups/{group_id}/messages", "/transit", "/recommend", "/tago-bus/cities",
                 "/auth/{provider}/login", "/profiles/{user_id}/image"):
        check(path in paths, f"라우터 연결됨: {path}")
    check(not any(p.startswith("/dev") for p in paths), "개발용 임시 인증 라우터는 꺼져 있을 때 등록되지 않는다")

    # ---------- 2) 로그인 없이는 보호된 API 를 못 쓴다 ----------
    for method, path, body in (
        ("post", "/transit", {"start": loc(), "end": loc()}),
        ("post", "/recommend", {"departures": [loc(), loc()]}),
        ("get", "/tago-bus/cities", None),
        ("get", "/tago-bus/stations?latitude=37.5&longitude=127", None),
        ("get", "/auth/me", None),
        ("get", "/groups", None),
        ("get", "/memory/groups/1/photos", None),
        ("get", "/profiles/1/image", None),
        ("get", "/auth/me/identities", None),
    ):
        res = getattr(client, method)(path, json=body) if body is not None else getattr(client, method)(path)
        check(res.status_code == 401, f"로그인 없이 {method.upper()} {path} → 401")

    # ---------- 3) 요청 모양 검증 ----------
    check(rejects(tools_api.Location, x=181, y=0) and rejects(tools_api.Location, x=0, y=91) and rejects(tools_api.Location, x=-181, y=0) and rejects(tools_api.Location, x=0, y=-91), "좌표 범위 (경도 ±180, 위도 ±90)")
    check(not rejects(tools_api.Location, x=180, y=90) and not rejects(tools_api.Location, x=-180, y=-90), "범위 끝값은 허용")
    check(rejects(tools_api.RecommendRequest, departures=[loc()] * (MIN_DEPARTURES - 1)), f"출발지가 {MIN_DEPARTURES}곳 미만이면 거절")
    check(rejects(tools_api.RecommendRequest, departures=[loc()] * (MAX_DEPARTURES + 1)), f"출발지가 {MAX_DEPARTURES}곳 초과면 거절")
    check(not rejects(tools_api.RecommendRequest, departures=[loc()] * MAX_DEPARTURES), "최대 인원은 허용")
    check(rejects(tools_api.TransitRequest, start=loc()), "도착지가 없으면 거절")

    # ---------- 4) 교통·추천 API (로그인한 것으로 가정) ----------
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=1)
    try:
        routes = [{"properties": {"time": 600}}, {"properties": {"time": 900}}]
        with patch.object(tools_api, "fetch_transit_routes", return_value=routes) as f, \
             patch.object(tools_api, "get_fastest_seconds", return_value=630.0):
            r = client.post("/transit", json={"start": loc(127, 37), "end": loc(126, 36)})
            check(r.status_code == 200 and r.json() == {"seconds": 630.0, "minutes": 10.5, "route_count": 2}, "이동시간: 초·분(소수 1자리)·경로 수")
            check(f.call_args.args == ({"x": 127.0, "y": 37.0}, {"x": 126.0, "y": 36.0}), "출발·도착 좌표를 그대로 전달")
        with patch.object(tools_api, "fetch_transit_routes", side_effect=TransitError("교통 서버 오류", "UPSTREAM")):
            r = client.post("/transit", json={"start": loc(), "end": loc()})
            check(r.status_code == 502 and r.json()["detail"] == "교통 서버 오류", "교통 조회 오류는 502 와 안내 문구")
        check(client.post("/transit", json={"start": loc(200, 0), "end": loc()}).status_code == 422, "범위 밖 좌표는 422")

        with patch.object(tools_api, "recommend_places", return_value={"places": ["a"]}) as rp:
            r = client.post("/recommend", json={"departures": [loc(127, 37), loc(126, 36)]})
            check(r.status_code == 200 and r.json() == {"places": ["a"]}, "장소 추천 결과를 그대로 돌려준다")
            check(rp.call_args.args[0] == [{"x": 127.0, "y": 37.0}, {"x": 126.0, "y": 36.0}], "출발지 목록을 dict 로 전달")
        with patch.object(tools_api, "recommend_places", side_effect=TransitError("실패")):
            check(client.post("/recommend", json={"departures": [loc(), loc()]}).status_code == 502, "추천 중 교통 오류는 502")
        check(client.post("/recommend", json={"departures": [loc()]}).status_code == 422, "출발지 1곳이면 422")

        with patch("meeting_tools.transit.tago_bus.fetch_cities", return_value=[{"code": "1", "name": "서울"}]):
            r = client.get("/tago-bus/cities")
            check(r.status_code == 200 and r.json()[0]["name"] == "서울", "도시 목록")
        with patch("meeting_tools.transit.tago_bus.fetch_cities", side_effect=TagoError("키 없음", status_code=503)):
            r = client.get("/tago-bus/cities")
            check(r.status_code == 503 and r.json()["detail"] == "키 없음", "TAGO 오류는 오류가 가진 상태 코드로 응답")
        with patch("meeting_tools.transit.tago_bus.fetch_nearby", return_value=[{"id": 1}]) as nb:
            r = client.get("/tago-bus/stations?latitude=37.5&longitude=127.0")
            check(r.status_code == 200 and nb.call_args.args == (37.5, 127.0), "정류장 조회: 위도·경도 전달")
        check(client.get("/tago-bus/stations?latitude=91&longitude=0").status_code == 422, "정류장 조회: 위도 범위 검사")
        check(client.get("/tago-bus/stations?latitude=37").status_code == 422, "정류장 조회: 경도가 없으면 422")
        with patch("meeting_tools.transit.tago_bus.fetch_nearby", side_effect=TagoError("느림")):
            check(client.get("/tago-bus/stations?latitude=37&longitude=127").status_code == 502, "TAGO 기본 오류 코드는 502")
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    # ---------- 5) 별도 실행 진입점 ----------
    from meeting_tools import main as tools_main
    tc = TestClient(tools_main.app)
    check(tc.get("/health").json() == {"status": "ok", "service": "meeting-recommendation"}, "meeting_tools 단독 서버 /health")
    cors = tc.options("/transit", headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type"})
    check(cors.headers.get("access-control-allow-origin") == "http://localhost:3000", "단독 서버는 localhost:3000 만 허용")
    cors = tc.options("/transit", headers={"Origin": "http://evil.example", "Access-Control-Request-Method": "POST"})
    check("access-control-allow-origin" not in cors.headers, "다른 출처는 허용하지 않는다")
    with patch.object(tools_main, "fetch_transit_routes", return_value=[{"properties": {"time": 60}}]), patch.object(tools_main, "get_fastest_seconds", return_value=60.0):
        check(tc.post("/transit", json={"start": loc(), "end": loc()}).json()["minutes"] == 1.0, "단독 서버 /transit")
    with patch.object(tools_main, "recommend_places", side_effect=TransitError("x")):
        check(tc.post("/recommend", json={"departures": [loc(), loc()]}).status_code == 502, "단독 서버 /recommend 오류는 502")

    import memory_api.main as memory_main
    check(memory_main.app is app, "memory_api.main 은 기존 서버를 그대로 쓴다")
    check("/memory/groups/{group_id}/photos" in memory_main.app.openapi()["paths"], "추억지도 조회 경로가 등록돼 있다")

    print(f"\n{checks} checks passed")


if __name__ == "__main__":
    main()
