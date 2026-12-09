"""가입 / 로그인 / 로그아웃 / 세션 확인 / 내 정보 수정 / 회원 탈퇴 검증.
임시 SQLite 만 쓰고 공유 DB 에는 접속하지 않는다.
(횟수 제한·CSRF·보안 헤더는 test_hardening.py, 해시·입력 검증은 test_security_core.py 에서 본다)
backend 폴더에서:  python tests/test_auth_account.py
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

from fastapi import HTTPException, Response
from pydantic import ValidationError
from sqlalchemy import BigInteger, create_engine, select, text
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session
from starlette.requests import Request

from app.db import Base
from app.deps import auth as deps_auth
from app.deps.auth import get_current_user
from app.models import Group, GroupMember, OAuthAccount, Session as SessionRow, User
from app.ratelimit import limiter
from app.routers import account, auth, location  # noqa: F401  (location: 표 등록)
from app.routers import messages
from app.schemas import LoginIn, SignupIn
from app.security import hash_password, hash_token, verify_password
from meeting_tools.planning.models import PlanningBase  # 출발지 표 등록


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


class NaiveDT(datetime):
    """SQLite 는 시간대 없는 값을 돌려주므로, 지금 시각도 시간대 없는 UTC 로 맞춘다."""

    @classmethod
    def now(cls, tz=None):
        return datetime.now(timezone.utc).replace(tzinfo=None)


def request(cookies=None, headers=None):
    raw = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    if cookies:
        raw.append((b"cookie", "; ".join(f"{k}={v}" for k, v in cookies.items()).encode()))
    return Request({"type": "http", "headers": raw, "client": ("1.2.3.4", 1), "path": "/", "query_string": b""})


def main():
    with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp, \
            patch.object(deps_auth, "datetime", NaiveDT), \
            patch.object(account, "remove_own_avatar_file", lambda *a, **k: None):
        engine = create_engine(f"sqlite:///{Path(tmp) / 't.sqlite'}", connect_args={"check_same_thread": False})
        Base.metadata.create_all(engine)
        PlanningBase.metadata.create_all(engine)
        limiter.clear()

        def db():
            return Session(engine, expire_on_commit=False)

        def signup(email, password="Good-pass-1", nickname="  벌탱  "):
            with db() as s:
                return auth.signup(SignupIn(email=email, password=password, nickname=nickname), request(), s)

        def login(email, password="Good-pass-1"):
            response = Response()
            with db() as s:
                out = auth.login(LoginIn(email=email, password=password), request(), response, s)
            return out, response

        def cookie_token(response):
            header = response.headers["set-cookie"]
            return header.split("session_id=")[1].split(";")[0]

        # ---------- 1) 가입 ----------
        u = signup("  Hello@Example.COM ")
        check(u.email == "hello@example.com", "이메일은 앞뒤 공백을 지우고 소문자로 저장")
        check(u.nickname == "벌탱", "닉네임 앞뒤 공백은 지운다")
        with db() as s:
            row = s.get(User, u.id)
        check(row.password.startswith("$argon2") and "Good-pass-1" not in row.password, "비밀번호는 해시로만 저장")
        check(row.status == "active", "가입하면 active 상태")
        check(code_of(lambda: signup("hello@example.com")) == 409, "같은 이메일로 다시 가입하면 409")
        check(code_of(lambda: signup("HELLO@example.com")) == 409, "대소문자만 다른 이메일도 같은 이메일")
        check("password" not in u.model_dump(), "가입 응답에 비밀번호가 없다")

        # ---------- 2) 로그인 ----------
        out, response = login("Hello@Example.com")
        check(out.id == u.id and out.email == "hello@example.com", "대소문자 달라도 로그인된다")
        header = response.headers["set-cookie"].lower()
        check("httponly" in header and "samesite=lax" in header and "path=/" in header, "세션 쿠키는 HttpOnly + SameSite=Lax")
        token = cookie_token(response)
        with db() as s:
            row = s.get(SessionRow, hash_token(token))
            check(row is not None and row.user_id == u.id, "DB 에는 토큰의 해시로 세션이 저장된다")
            check(s.get(SessionRow, token) is None, "토큰 원문으로는 세션을 찾을 수 없다")
        out2, response2 = login("hello@example.com")
        check(cookie_token(response2) != token, "로그인할 때마다 새 세션 토큰을 발급한다")

        wrong_pw = code_of(lambda: login("hello@example.com", "Wrong-pass-9"))
        unknown = code_of(lambda: login("nobody@example.com"))
        check(wrong_pw == 401 and unknown == 401, "틀린 비밀번호와 없는 이메일 모두 401")
        limiter.clear()
        try:
            login("hello@example.com", "Wrong-pass-9")
        except HTTPException as e:
            a = e.detail
        try:
            login("nobody@example.com", "Good-pass-1")
        except HTTPException as e:
            b = e.detail
        check(a == b == auth.LOGIN_FAIL, "어느 쪽이 틀렸는지 알려 주지 않는 같은 문구")
        limiter.clear()

        # ---------- 3) 휴면(탈퇴) 계정은 로그인 불가 ----------
        d = signup("dormant@example.com")
        with db() as s:
            s.get(User, d.id).status = "dormant"
            s.commit()
        check(code_of(lambda: login("dormant@example.com")) == 401, "휴면 계정은 비밀번호가 맞아도 로그인 불가")
        limiter.clear()

        # ---------- 4) 세션으로 로그인 확인 ----------
        with db() as s:
            me = get_current_user(request(cookies={"session_id": token}), None, s)
        check(me.id == u.id, "유효한 세션 쿠키면 그 회원으로 확인된다")
        with db() as s:
            check(code_of(lambda: get_current_user(request(), None, s)) == 401, "쿠키가 없으면 401")
            check(code_of(lambda: get_current_user(request(cookies={"session_id": "made-up"}), None, s)) == 401, "없는 세션 값은 401")
            check(code_of(lambda: get_current_user(request(cookies={"session_id": hash_token(token)}), None, s)) == 401, "DB 에 저장된 해시값을 쿠키로 내밀어도 안 된다")

        # 만료된 세션은 거절하고 지운다
        with db() as s:
            s.add(SessionRow(id=hash_token("old"), user_id=u.id, expires_at=datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=1)))
            s.commit()
        with db() as s:
            check(code_of(lambda: get_current_user(request(cookies={"session_id": "old"}), None, s)) == 401, "만료된 세션은 401")
        with db() as s:
            check(s.get(SessionRow, hash_token("old")) is None, "만료된 세션은 DB 에서 지워진다")

        # 휴면 회원의 세션은 통하지 않는다
        dormant_login = hash_token("dormant-token")
        with db() as s:
            s.add(SessionRow(id=dormant_login, user_id=d.id, expires_at=datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=1)))
            s.commit()
        with db() as s:
            check(code_of(lambda: get_current_user(request(cookies={"session_id": "dormant-token"}), None, s)) == 401, "휴면 회원의 세션은 401")

        # ---------- 5) 개발용 임시 인증 ----------
        with db() as s:
            check(code_of(lambda: get_current_user(request(), u.id, s)) == 401, "ALLOW_DEV_AUTH 가 꺼져 있으면 X-User-Id 헤더는 무시")
        with patch.object(deps_auth, "ALLOW_DEV_AUTH", True):
            with db() as s:
                check(get_current_user(request(), u.id, s).id == u.id, "ALLOW_DEV_AUTH 가 켜지면 X-User-Id 로 통과 (개발 전용)")
                check(code_of(lambda: get_current_user(request(), d.id, s)) == 401, "켜져 있어도 휴면 회원은 거절")
                check(code_of(lambda: get_current_user(request(), 99999, s)) == 401, "켜져 있어도 없는 회원은 거절")

        # ---------- 6) 로그아웃 ----------
        out3, response3 = login("hello@example.com")
        t3 = cookie_token(response3)
        response = Response()
        with db() as s:
            auth.logout(request(cookies={"session_id": t3}), response, s)
        with db() as s:
            check(s.get(SessionRow, hash_token(t3)) is None, "로그아웃하면 서버에서 세션이 지워진다")
            check(code_of(lambda: get_current_user(request(cookies={"session_id": t3}), None, s)) == 401, "로그아웃한 쿠키는 더 못 쓴다")
            check(s.get(SessionRow, hash_token(token)) is not None, "다른 기기 세션은 그대로")
        check(response.status_code == 204 and "session_id=" in response.headers["set-cookie"], "쿠키를 지우라고 응답한다")
        with db() as s:
            auth.logout(request(), Response(), s)
            auth.logout(request(cookies={"session_id": "unknown"}), Response(), s)
        check(True, "로그인 안 한 상태에서 로그아웃해도 오류 없음")

        # ---------- 7) 내 정보 / 닉네임 수정 ----------
        with db() as s:
            user = s.get(User, u.id)
            check(auth.me(user).id == u.id, "/auth/me 는 내 정보")
            changed = account.update_me(account.ProfileUpdate(nickname="  새닉네임  "), user, s)
            check(changed.nickname == "새닉네임", "닉네임 수정 (공백 제거)")
            check(code_of(lambda: account.update_me(account.ProfileUpdate(nickname="   "), user, s)) == 400, "공백뿐인 닉네임은 400")
            check(s.get(User, u.id).nickname == "새닉네임", "실패한 수정은 반영되지 않는다")
            for bad in ("", "가" * 31):
                try:
                    account.ProfileUpdate(nickname=bad)
                    rejected = False
                except ValidationError:
                    rejected = True
                check(rejected, f"닉네임 길이 제한 (빈 값·31자 거절): {len(bad)}자")

        # ---------- 8) 회원 탈퇴 ----------
        a = signup("owner@example.com", nickname="방장")
        b = signup("member@example.com", nickname="멤버")
        c = signup("later@example.com", nickname="나중")
        with db() as s:
            s.add(Group(id=1, name="g1", created_by=a.id))
            s.add(Group(id=2, name="g2", created_by=b.id))
            s.flush()
            now = datetime.now(timezone.utc).replace(tzinfo=None)
            s.add(GroupMember(group_id=1, user_id=a.id, role="owner", joined_at=now - timedelta(days=3)))
            s.add(GroupMember(group_id=1, user_id=b.id, role="member", joined_at=now - timedelta(days=2)))
            s.add(GroupMember(group_id=1, user_id=c.id, role="member", joined_at=now - timedelta(days=1)))
            s.add(GroupMember(group_id=2, user_id=a.id, role="member", joined_at=now))
            s.add(GroupMember(group_id=2, user_id=b.id, role="owner", joined_at=now - timedelta(days=5)))
            s.add(OAuthAccount(user_id=a.id, provider="kakao", provider_user_id="k-1"))
            s.add(SessionRow(id=hash_token("a-session"), user_id=a.id, expires_at=now + timedelta(days=1)))
            s.add(messages.Message(group_id=1, user_id=a.id, text="안녕"))
            s.commit()
            s.execute(text(
                "INSERT INTO location_shares (group_id, user_id, mode, cell_lat, cell_lng, started_at, updated_at, expires_at) "
                "VALUES (1, :u, 'ten_min', 37.5, 127.0, :n, :n, :e)"
            ), {"u": a.id, "n": now, "e": now + timedelta(minutes=10)})
            s.execute(text(
                "INSERT INTO meeting_place_departures (plan_id, user_id, place_id, name, address, latitude, longitude, updated_at) "
                "VALUES ('plan-1', :u, 'p', '집', '주소', 37.5, 127.0, :n)"
            ), {"u": a.id, "n": now})
            s.commit()

        with db() as s:
            user = s.get(User, a.id)
            check(code_of(lambda: account.withdraw(account.WithdrawIn(confirm="안녕", password="Good-pass-1"), user, s)) == 400, "확인 문구가 다르면 400")
            check(code_of(lambda: account.withdraw(account.WithdrawIn(confirm="탈퇴"), user, s)) == 403, "비밀번호 가입자가 비밀번호 없이 탈퇴하면 403")
            check(code_of(lambda: account.withdraw(account.WithdrawIn(confirm="탈퇴", password="Wrong-pass-9"), user, s)) == 403, "비밀번호가 틀리면 403")
            check(s.get(User, a.id).status == "active", "거절된 탈퇴 요청은 아무것도 바꾸지 않는다")

        with db() as s:
            user = s.get(User, a.id)
            response = account.withdraw(account.WithdrawIn(confirm="탈퇴", password="Good-pass-1"), user, s)
        check(response.status_code == 204, "탈퇴 성공은 204")
        with db() as s:
            row = s.get(User, a.id)
            check(row.status == "dormant" and row.nickname == account.WITHDRAWN_NICKNAME, "탈퇴하면 휴면 상태 + 이름이 '탈퇴한 사용자'")
            check(row.email is None and row.password is None and row.name is None and row.profile_image is None, "이메일·비밀번호·이름·프로필 사진이 비워진다")
            check(s.scalars(select(GroupMember).where(GroupMember.user_id == a.id)).all() == [], "속한 모든 그룹에서 빠진다")
            check(s.get(GroupMember, (1, b.id)).role == "owner", "방장이 탈퇴하면 가장 먼저 들어온 멤버가 방장이 된다")
            check(s.get(GroupMember, (1, c.id)).role == "member", "나머지 멤버는 그대로")
            check(s.get(GroupMember, (2, b.id)).role == "owner", "다른 그룹의 방장은 그대로")
            check(s.scalars(select(SessionRow).where(SessionRow.user_id == a.id)).all() == [], "로그인 세션이 모두 지워진다")
            check(s.scalars(select(OAuthAccount).where(OAuthAccount.user_id == a.id)).all() == [], "소셜 로그인 연결이 끊긴다")
            check(s.execute(text("SELECT count(*) FROM location_shares WHERE user_id = :u"), {"u": a.id}).scalar() == 0, "공유 중이던 위치 정보가 지워진다")
            check(s.execute(text("SELECT count(*) FROM meeting_place_departures WHERE user_id = :u"), {"u": a.id}).scalar() == 0, "저장해 둔 출발지가 지워진다")
            check(s.scalars(select(messages.Message).where(messages.Message.user_id == a.id)).all() != [], "채팅 기록은 남는다 (작성자 연결 유지)")
        check(code_of(lambda: login("owner@example.com")) == 401, "탈퇴한 이메일로는 로그인할 수 없다")
        limiter.clear()
        check(signup("owner@example.com").id != a.id, "탈퇴한 이메일로 새로 가입할 수 있다")

        # 소셜 가입자(비밀번호 없음)는 비밀번호 없이 탈퇴
        with db() as s:
            social = User(nickname="소셜", email="social@example.com", password=None, status="active")
            s.add(social)
            s.commit()
            response = account.withdraw(account.WithdrawIn(confirm="탈퇴"), social, s)
            check(response.status_code == 204 and s.get(User, social.id).status == "dormant", "비밀번호 없는 소셜 가입자는 확인 문구만으로 탈퇴")

        # 마지막 멤버가 탈퇴하면 초대 링크가 모두 사라진다
        with db() as s:
            from app.models import Invite
            lone = User(nickname="혼자", email="lone@example.com", password=hash_password("Good-pass-1"), status="active")
            s.add(lone)
            s.flush()
            s.add(Group(id=3, name="혼자방", created_by=lone.id))
            s.flush()
            s.add(GroupMember(group_id=3, user_id=lone.id, role="owner"))
            s.add(Invite(group_id=3, token_hash=hash_token("inv"), expires_at=datetime.now(timezone.utc) + timedelta(days=1), max_uses=5, used_count=0))
            s.commit()
            account.withdraw(account.WithdrawIn(confirm="탈퇴", password="Good-pass-1"), lone, s)
            check(s.scalars(select(Invite).where(Invite.group_id == 3)).all() == [], "마지막 멤버가 탈퇴하면 초대 링크가 모두 지워진다")

    print(f"\n{checks} checks passed")


if __name__ == "__main__":
    main()
