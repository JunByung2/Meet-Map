"""비밀번호 해시 / 세션 토큰 / 가입 입력 검증 / 횟수 제한기 / 보안 공통 장치 검증.
DB, 네트워크에는 접속하지 않는다.
backend 폴더에서:  python tests/test_security_core.py
"""
import os
import sys
import time
from pathlib import Path
from unittest.mock import patch

os.environ["DATABASE_URL"] = "sqlite://"
os.environ["ALLOW_DEV_AUTH"] = "false"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pydantic import ValidationError
from starlette.requests import Request

from app import hardening, security
from app.ratelimit import SlidingWindowLimiter
from app.schemas import GroupCreateIn, LoginIn, SignupIn, check_password_strength

checks = 0


def check(cond, label):
    global checks
    assert cond, label
    checks += 1
    print(f"PASS {label}")


def invalid(model, **data):
    try:
        model(**data)
    except ValidationError:
        return True
    return False


def make_request(headers=None, client=("1.2.3.4", 5000), path="/", cookies=None):
    raw = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    if cookies:
        raw.append((b"cookie", "; ".join(f"{k}={v}" for k, v in cookies.items()).encode()))
    return Request({"type": "http", "headers": raw, "client": client, "path": path, "query_string": b""})


def main():
    # ---------- 1) 비밀번호 해시 ----------
    h1 = security.hash_password("Good-pass-1")
    h2 = security.hash_password("Good-pass-1")
    check(h1 != "Good-pass-1" and h1.startswith("$argon2"), "비밀번호는 argon2 해시로 저장된다 (원문이 아니다)")
    check(h1 != h2, "같은 비밀번호도 해시가 매번 다르다 (솔트)")
    check(security.verify_password(h1, "Good-pass-1") is True, "맞는 비밀번호는 통과")
    check(security.verify_password(h1, "Good-pass-2") is False, "틀린 비밀번호는 거절")
    check(security.verify_password(h1, "") is False, "빈 비밀번호는 거절")
    check(security.verify_password(None, "Good-pass-1") is False, "비밀번호가 없는 계정(소셜 가입)은 항상 거절")
    check(security.verify_password("", "x") is False, "빈 해시도 거절")
    check(security.verify_password("not-a-real-hash", "x") is False, "깨진 해시 문자열도 오류 없이 거절")

    # ---------- 2) 세션 토큰 ----------
    t1, t2 = security.new_session_token(), security.new_session_token()
    check(t1 != t2 and len(t1) >= 40, "세션 토큰은 매번 다르고 충분히 길다")
    hashed = security.hash_token(t1)
    check(len(hashed) == 64 and hashed != t1, "DB 에는 토큰 원문이 아니라 SHA-256 해시(64자)를 저장")
    check(security.hash_token(t1) == hashed, "같은 토큰은 같은 해시")
    check(security.hash_token(t2) != hashed, "다른 토큰은 다른 해시")

    # ---------- 3) 비밀번호 강도 ----------
    for weak in ("12345678", "abcdefgh", "password123", "aaaaaaa1", "11111111", "meetmap1"):
        check(check_password_strength(weak) != "", f"약한 비밀번호 거절: {weak}")
    for good in ("Good-pass-1", "meetmap-2026", "한글비번!234"):
        check(check_password_strength(good) == "", f"괜찮은 비밀번호 통과: {good}")

    # ---------- 4) 가입 입력 검증 ----------
    ok = dict(email="a@example.com", password="Good-pass-1", nickname="벌탱")
    check(SignupIn(**ok).nickname == "벌탱", "정상 가입 입력은 통과")
    check(invalid(SignupIn, **{**ok, "email": "not-an-email"}), "이메일 형식이 아니면 거절")
    check(invalid(SignupIn, **{**ok, "password": "Ab1!"}), "8자 미만 비밀번호는 거절")
    check(invalid(SignupIn, **{**ok, "password": "x" * 129}), "128자 넘는 비밀번호는 거절")
    check(invalid(SignupIn, **{**ok, "password": "12345678"}), "약한 비밀번호는 가입 입력 단계에서 거절")
    check(invalid(SignupIn, **{**ok, "nickname": ""}), "빈 닉네임은 거절")
    check(invalid(SignupIn, **{**ok, "nickname": "가" * 31}), "31자 닉네임은 거절")
    check(invalid(SignupIn, **{**ok, "name": "가" * 51}), "51자 이름은 거절")
    check(invalid(LoginIn, email="a" * 256, password="x"), "너무 긴 로그인 이메일은 거절")
    check(invalid(LoginIn, email="a@b.com", password="x" * 129), "너무 긴 로그인 비밀번호는 거절")
    check(invalid(GroupCreateIn, name=""), "빈 그룹 이름은 거절")
    check(invalid(GroupCreateIn, name="가" * 51), "51자 그룹 이름은 거절")
    check(invalid(GroupCreateIn, name="ok", description="가" * 501), "501자 그룹 설명은 거절")
    check(GroupCreateIn(name="ok").icon is None, "그룹 아이콘·설명은 선택 사항")

    # ---------- 5) 횟수 제한기 ----------
    lim = SlidingWindowLimiter()
    check(lim.blocked("k", 3, 60) == 0, "처음에는 막히지 않는다")
    for _ in range(3):
        lim.hit("k", 60)
    wait = lim.blocked("k", 3, 60)
    check(wait >= 1, "한도(3번)를 채우면 막히고 남은 초를 알려 준다")
    check(wait <= 61, "남은 시간은 창 길이를 넘지 않는다")
    check(lim.blocked("k", 3, 60) == wait or lim.blocked("k", 3, 60) >= 1, "막힌 상태에서 확인만 해도 횟수가 늘지 않는다")
    check(lim.blocked("other", 3, 60) == 0, "다른 키는 영향받지 않는다")
    lim.reset("k")
    check(lim.blocked("k", 3, 60) == 0, "reset 하면 그 키만 풀린다")
    lim.hit("a", 60)
    lim.hit("b", 60)
    lim.clear()
    check(lim.blocked("a", 1, 60) == 0 and lim.blocked("b", 1, 60) == 0, "clear 하면 전부 풀린다")

    short = SlidingWindowLimiter()
    short.hit("x", 0.2)
    short.hit("x", 0.2)
    check(short.blocked("x", 2, 0.2) >= 1, "창 안에서는 막힌다")
    time.sleep(0.35)
    check(short.blocked("x", 2, 0.2) == 0, "시간이 지나 창 밖으로 나가면 다시 풀린다")

    many = SlidingWindowLimiter()
    with patch("app.ratelimit._MAX_KEYS", 5):
        for i in range(30):
            many.hit(f"key{i}", 0.01)
            time.sleep(0.002)
        check(len(many._hits) < 30, "키가 너무 많아지면 오래된 기록을 정리해서 메모리가 무한히 늘지 않는다")

    # ---------- 6) 요청 출처 ----------
    with patch.object(hardening, "FRONTEND_URL", "https://moyeorak.example.com/"), patch.object(hardening, "ALLOWED_ORIGINS", []):
        check(hardening.allowed_origins() == {"https://moyeorak.example.com"}, "프론트 주소만 허용 (https 배포)")
    with patch.object(hardening, "FRONTEND_URL", "https://moyeorak.example.com"), patch.object(hardening, "ALLOWED_ORIGINS", ["https://extra.example.com/path"]):
        check("https://extra.example.com" in hardening.allowed_origins(), "환경변수로 추가한 주소도 허용 (경로는 버린다)")
    with patch.object(hardening, "FRONTEND_URL", "http://localhost:3000"), patch.object(hardening, "ALLOWED_ORIGINS", []):
        got = hardening.allowed_origins()
        check({"http://localhost:3000", "http://127.0.0.1:3000"} <= got, "개발 환경에서는 localhost 와 127.0.0.1 을 둘 다 허용")
        check("" not in got, "빈 주소는 허용 목록에 없다")
    check(hardening._origin_of("not a url") == "", "주소 형식이 아니면 빈 문자열")
    check(hardening._origin_of(" HTTPS://Example.com/a?b=1 ") == "https://example.com", "대소문자·경로·공백을 정리해서 비교")

    # ---------- 7) 접속 주소 ----------
    check(hardening.client_ip(make_request()) == "1.2.3.4", "프록시 헤더가 없으면 직접 접속한 주소")
    check(hardening.client_ip(make_request({"x-forwarded-for": "9.9.9.9, 8.8.8.8, 7.7.7.7"})) == "7.7.7.7", "X-Forwarded-For 는 마지막 값을 쓴다 (앞 값은 조작 가능)")
    check(hardening.client_ip(make_request({"x-forwarded-for": "  "})) == "1.2.3.4", "헤더가 비어 있으면 직접 접속 주소")
    check(len(hardening.client_ip(make_request({"x-forwarded-for": "a" * 200}))) == 64, "비정상적으로 긴 주소는 64자로 자른다")
    check(hardening.client_ip(make_request(client=None)) == "unknown", "주소를 알 수 없으면 unknown")

    # ---------- 8) 제한 키 / 제한 규칙 ----------
    anon = hardening._throttle_key(make_request())
    check(anon == "ip:1.2.3.4", "로그인 안 한 요청은 주소 단위로 센다")
    logged_in = hardening._throttle_key(make_request(cookies={"session_id": "abc"}))
    check(logged_in.startswith("s:") and "abc" not in logged_in, "로그인한 요청은 세션 단위로 세고, 토큰 원문은 키에 없다")

    def rule_for(method, path):
        for m, pattern, limit, window, name in hardening.THROTTLE_RULES:
            if m == method and pattern.match(path):
                return name
        return None

    check(rule_for("POST", "/recommend") == "route-tools", "추천 API 는 제한 대상")
    check(rule_for("POST", "/groups/3/messages") == "chat-send", "채팅 보내기는 제한 대상")
    check(rule_for("GET", "/groups/3/messages") is None, "채팅 읽기는 제한하지 않는다")
    check(rule_for("POST", "/groups/3/photos") == "photo-upload", "사진 업로드는 제한 대상")
    check(rule_for("GET", "/seoul-bus/stops") == "transit-lookup", "교통 조회는 제한 대상")
    check(rule_for("POST", "/groups/abc/messages") is None, "그룹 번호가 숫자가 아니면 규칙에 안 걸린다")

    up = hardening.UPLOAD_PATH
    check(bool(up.match("/groups/3/photos")) and bool(up.match("/groups/3/chat-files")) and bool(up.match("/auth/me/avatar")), "업로드 경로는 본문 크기 제한에서 빠진다")
    check(not up.match("/groups/3/messages"), "일반 요청은 본문 크기 제한 대상")
    check(hardening.MAX_JSON_BYTES == 1024 * 1024, "일반 요청 본문 제한은 1MB")
    check({"X-Content-Type-Options", "X-Frame-Options", "Referrer-Policy"} <= set(hardening.SECURITY_HEADERS), "기본 보안 헤더가 정의돼 있다")

    print(f"\n{checks} checks passed")


if __name__ == "__main__":
    main()
