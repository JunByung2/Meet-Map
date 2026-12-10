"""소셜 로그인(카카오·구글) / 계정 연동 / 연결 해제 검증.
소셜 서버 호출(httpx)은 가짜로 대체하고 임시 SQLite 만 쓴다. 실제 네트워크 접속은 없다.
backend 폴더에서:  python tests/test_oauth.py
"""
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlparse

os.environ["DATABASE_URL"] = "sqlite://"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx
from fastapi import HTTPException, Request
from sqlalchemy import BigInteger, create_engine, select
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session as DbSession

from app.db import Base
from app.models import OAuthAccount, Session, User
from app.routers import oauth
from app.security import hash_token, new_session_token


@compiles(BigInteger, "sqlite")
def sqlite_big_integer(element, compiler, **kw):
    return "INTEGER"


class NaiveDT(datetime):
    """sqlite 는 시간대를 버리므로 now() 를 시간대 없는 UTC 로 바꿔 비교가 맞게 한다."""
    @classmethod
    def now(cls, tz=None):
        return datetime.now(timezone.utc).replace(tzinfo=None)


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


def make_request(cookies=None):
    header = "; ".join(f"{k}={v}" for k, v in (cookies or {}).items())
    scope = {"type": "http", "method": "GET", "path": "/", "headers": [(b"cookie", header.encode())] if header else [], "query_string": b""}
    return Request(scope)


def cookies_set(resp):
    """응답이 설정(삭제 포함)하는 쿠키 헤더들"""
    return [v.decode() for k, v in resp.raw_headers if k == b"set-cookie"]


def main():
    cfg_patch = {
        "kakao": {**oauth.PROVIDERS["kakao"], "client_id": "kid", "client_secret": "ksec", "redirect_uri": "http://api/auth/kakao/callback"},
        "google": {**oauth.PROVIDERS["google"], "client_id": "gid", "client_secret": "", "redirect_uri": "http://api/auth/google/callback"},
    }
    with patch.dict(oauth.PROVIDERS, cfg_patch), patch.object(oauth, "datetime", NaiveDT), patch.object(oauth, "FRONTEND_URL", "http://front"):
        run()
    print(f"\n{checks} checks passed")


def run():
    # ---------- 1) 사용자 정보 해석 ----------
    check(oauth.parse_kakao({"id": 77, "kakao_account": {"profile": {"nickname": "카", "profile_image_url": "http://i"}}}) == ("77", "카", "http://i"), "카카오: 계정 정보에서 번호·닉네임·사진")
    check(oauth.parse_kakao({"id": 1, "properties": {"nickname": "옛", "profile_image": "http://p"}}) == ("1", "옛", "http://p"), "카카오: properties 로 대체")
    check(oauth.parse_kakao({"id": 1}) == ("1", "카카오사용자", None), "카카오: 닉네임이 없으면 기본값")
    check(oauth.parse_kakao({})[0] is None, "카카오: id 가 없으면 None")
    check(oauth.parse_google({"sub": "g1", "name": "구", "picture": "http://g"}) == ("g1", "구", "http://g"), "구글 해석")
    check(oauth.parse_google({"sub": "g1", "given_name": "이름"})[1] == "이름", "구글: name 이 없으면 given_name")
    check(oauth.parse_google({"sub": "g1"})[1] == "구글사용자" and oauth.parse_google({})[0] is None, "구글: 기본 닉네임, sub 가 없으면 None")

    # ---------- 2) 제공자 설정 ----------
    check(code_of(lambda: oauth.get_provider("naver")) == 404, "모르는 제공자는 404")
    with patch.dict(oauth.PROVIDERS, {"kakao": {**oauth.PROVIDERS["kakao"], "client_id": ""}}):
        check(code_of(lambda: oauth.get_provider("kakao")) == 503, "클라이언트 ID 가 없으면 503")

    # ---------- 3) 로그인 시작 ----------
    r = oauth.oauth_login("kakao")
    loc = urlparse(r.headers["location"])
    q = {k: v[0] for k, v in parse_qs(loc.query).items()}
    check(r.status_code == 302 and loc.netloc == "kauth.kakao.com", "카카오 로그인 화면으로 이동")
    check(q["client_id"] == "kid" and q["response_type"] == "code" and q["redirect_uri"].endswith("/auth/kakao/callback"), "client_id·redirect_uri·code 방식")
    check(len(q["state"]) >= 40, "state 는 길고 무작위")
    sc = cookies_set(r)
    state_cookie = next(c for c in sc if c.startswith("oauth_state=") and q["state"] in c)
    check("HttpOnly" in state_cookie and "SameSite=lax" in state_cookie and "Max-Age=600" in state_cookie, "state 쿠키: HttpOnly·lax·10분")
    check(any(c.startswith("oauth_link=") and "Max-Age=0" in c for c in sc), "일반 로그인은 연동 표시 쿠키를 지운다")
    check(oauth.oauth_login("kakao").headers["location"] != r.headers["location"], "로그인 시도마다 state 가 다르다")
    g = parse_qs(urlparse(oauth.oauth_login("google").headers["location"]).query)
    check(g["prompt"] == ["select_account"] and g["scope"] == ["openid profile"], "구글: 계정 선택 화면, 이메일은 요청하지 않는다")
    lk = oauth._start_oauth("kakao", link=True)
    check(any(c.startswith("oauth_link=1") for c in cookies_set(lk)), "연동 시작은 연동 표시 쿠키를 심는다")

    # ---------- 4) 토큰 교환 ----------
    with patch.object(oauth.httpx, "post") as post:
        post.return_value.json.return_value = {"access_token": "AT"}
        check(oauth.exchange_code(oauth.PROVIDERS["kakao"], "CODE") == "AT", "code 를 access_token 으로 교환")
        form = post.call_args.kwargs["data"]
        check(form["code"] == "CODE" and form["grant_type"] == "authorization_code" and form["client_secret"] == "ksec", "client_secret 이 있으면 같이 보낸다")
        oauth.exchange_code(oauth.PROVIDERS["google"], "C")
        check("client_secret" not in post.call_args.kwargs["data"], "client_secret 이 비어 있으면 보내지 않는다")
    with patch.object(oauth.httpx, "get") as get:
        get.return_value.json.return_value = {"id": 1}
        check(oauth.fetch_userinfo(oauth.PROVIDERS["kakao"], "AT") == {"id": 1}, "사용자 정보 조회")
        check(get.call_args.kwargs["headers"] == {"Authorization": "Bearer AT"}, "Bearer 토큰으로 조회")

    with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
        engine = create_engine(f"sqlite:///{Path(tmp) / 't.sqlite'}", connect_args={"check_same_thread": False})
        Base.metadata.create_all(engine)

        def db():
            return DbSession(engine, expire_on_commit=False)

        # ---------- 5) 회원 찾기/만들기 ----------
        with db() as s:
            u = oauth.find_or_create_user(s, "kakao", "K1", "카카오사용자", "http://img")
            check(u.id and u.nickname == "카카오사용자" and u.profile_image == "http://img" and u.password is None, "처음 로그인하면 비밀번호 없는 새 회원 생성")
            check(s.scalar(select(OAuthAccount).where(OAuthAccount.user_id == u.id)).provider == "kakao", "소셜 계정 행이 함께 만들어진다")
            again = oauth.find_or_create_user(s, "kakao", "K1", "진짜닉", "http://img")
            check(again.id == u.id and len(s.scalars(select(User)).all()) == 1, "다시 로그인하면 같은 회원 (새로 만들지 않는다)")
            check(again.nickname == "진짜닉", "기본 닉네임이면 이번에 받은 진짜 닉네임으로 바꾼다")
            u.nickname = "내가정한닉"
            s.commit()
            oauth.find_or_create_user(s, "kakao", "K1", "소셜닉", None)
            check(s.get(User, u.id).nickname == "내가정한닉", "직접 바꾼 닉네임은 건드리지 않는다")
            long = oauth.find_or_create_user(s, "google", "G9", "가" * 80, "x" * 900)
            check(len(long.nickname) == 30 and len(long.profile_image) == 500, "닉네임 30자·사진 주소 500자로 자른다")
            other = oauth.find_or_create_user(s, "google", "K1", "다른사람", None)
            check(other.id != u.id, "제공자가 다르면 번호가 같아도 다른 회원")

        # ---------- 6) 연동 ----------
        with db() as s:
            me = User(nickname="나", password="hash")
            you = User(nickname="너")
            s.add_all([me, you])
            s.commit()
            check(oauth.link_account(s, me, "kakao", "L1") == "ok", "연동 성공")
            check(oauth.link_account(s, me, "kakao", "L1") == "already", "이미 내 계정에 연결돼 있으면 already")
            check(oauth.link_account(s, you, "kakao", "L1") == "taken", "다른 회원에게 연결된 계정은 taken")
            check(oauth.link_account(s, me, "kakao", "L2") == "dup", "같은 종류를 두 개 연결할 수 없다 (dup)")
            check(oauth.link_account(s, me, "google", "L1") == "ok", "다른 종류는 같은 번호여도 연결 가능")
            me_id, you_id = me.id, you.id

        # ---------- 7) 세션 확인 ----------
        def login_session(user_id, days=1, status=None):
            token = new_session_token()
            with db() as s:
                s.add(Session(id=hash_token(token), user_id=user_id, expires_at=datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=days)))
                if status:
                    s.get(User, user_id).status = status
                s.commit()
            return token

        t = login_session(me_id)
        with db() as s:
            check(oauth._current_user_or_none(make_request({oauth.SESSION_COOKIE_NAME: t}), s).id == me_id, "세션 쿠키로 로그인한 회원 찾기")
            check(oauth._current_user_or_none(make_request(), s) is None, "쿠키가 없으면 None")
            check(oauth._current_user_or_none(make_request({oauth.SESSION_COOKIE_NAME: "엉터리"}), s) is None, "모르는 토큰은 None")
            check(oauth._current_user_or_none(make_request({oauth.SESSION_COOKIE_NAME: login_session(me_id, days=-1)}), s) is None, "만료된 세션은 None")

        # ---------- 8) 콜백 ----------
        def callback(provider, cookies, code="CODE", state="S", error=None, info=None, boom=None):
            with db() as s, patch.object(oauth, "exchange_code", side_effect=boom or (lambda c, k: "AT")), \
                    patch.object(oauth, "fetch_userinfo", return_value=info if info is not None else {"id": 555, "kakao_account": {"profile": {"nickname": "신규"}}}):
                return oauth.oauth_callback(provider, make_request(cookies), code, state, error, s)

        def where(r):
            return r.headers["location"]

        ok_cookies = {"oauth_state": "S"}
        check(where(callback("kakao", {}, state="S")) == "http://front/login?error=login_failed", "state 쿠키가 없으면 실패 (CSRF 방지)")
        check(where(callback("kakao", ok_cookies, state="X")).endswith("login_failed"), "state 가 다르면 실패")
        check(where(callback("kakao", ok_cookies, state=None)).endswith("login_failed"), "state 가 없으면 실패")
        check(where(callback("kakao", ok_cookies, code=None)).endswith("login_failed"), "code 가 없으면 실패")
        check(where(callback("kakao", ok_cookies, error="access_denied")).endswith("login_failed"), "사용자가 취소하면 실패")
        check(where(callback("kakao", ok_cookies, boom=httpx.ConnectError("x"))).endswith("login_failed"), "토큰 교환 오류는 실패 (자세한 이유는 숨긴다)")
        check(where(callback("kakao", ok_cookies, boom=KeyError("access_token"))).endswith("login_failed"), "응답 형식이 이상해도 실패로 처리")
        check(where(callback("kakao", ok_cookies, info={})).endswith("login_failed"), "회원 번호가 없으면 실패")
        check(code_of(lambda: callback("naver", ok_cookies)) == 404, "모르는 제공자는 404")
        check(not any("session" in c.lower() and "Max-Age=0" not in c for c in cookies_set(callback("kakao", ok_cookies, state="X"))), "실패하면 세션 쿠키를 주지 않는다")

        good = callback("kakao", ok_cookies)
        check(good.status_code == 302 and where(good) == "http://front/groups", "성공하면 그룹 화면으로 이동")
        sess_cookie = next(c for c in cookies_set(good) if c.startswith(oauth.SESSION_COOKIE_NAME + "="))
        check("HttpOnly" in sess_cookie and "SameSite=lax" in sess_cookie, "세션 쿠키: HttpOnly·lax")
        token = sess_cookie.split("=", 1)[1].split(";", 1)[0]
        with db() as s:
            row = s.get(Session, hash_token(token))
            check(row is not None and s.get(Session, token) is None, "세션은 토큰이 아니라 해시로 저장된다")
            check(s.scalar(select(OAuthAccount).where(OAuthAccount.provider_user_id == "555")) is not None, "처음 로그인이면 회원이 만들어진다")
        check(any(c.startswith("oauth_state=") and "Max-Age=0" in c for c in cookies_set(good)), "성공 후 state 쿠키를 지운다")
        t2 = next(c for c in cookies_set(callback("kakao", ok_cookies)) if c.startswith(oauth.SESSION_COOKIE_NAME + "=")).split("=", 1)[1].split(";", 1)[0]
        check(t2 != token, "로그인할 때마다 새 세션 토큰")

        # 탈퇴·정지 회원은 로그인 불가
        with db() as s:
            acc = s.scalar(select(OAuthAccount).where(OAuthAccount.provider_user_id == "555"))
            s.get(User, acc.user_id).status = "dormant"
            s.commit()
        check(where(callback("kakao", ok_cookies)).endswith("login_failed"), "활성 상태가 아닌 회원은 로그인 실패")

        # 연동 모드
        link_cookies = {"oauth_state": "S", "oauth_link": "1"}
        info = {"id": 9001, "kakao_account": {"profile": {"nickname": "n"}}}
        r = callback("kakao", {**link_cookies}, info=info)
        check(where(r) == "http://front/settings?link=login", "연동 모드인데 로그인 상태가 아니면 link=login")
        tk = login_session(you_id)
        r = callback("kakao", {**link_cookies, oauth.SESSION_COOKIE_NAME: tk}, info=info)
        check(where(r) == "http://front/settings?link=ok", "연동 성공은 link=ok")
        with db() as s:
            check(s.scalar(select(OAuthAccount).where(OAuthAccount.user_id == you_id, OAuthAccount.provider_user_id == "9001")) is not None, "새 회원을 만들지 않고 내 계정에 붙는다")
        r = callback("kakao", {**link_cookies, oauth.SESSION_COOKIE_NAME: login_session(me_id)}, info=info)
        check(where(r).endswith("link=taken"), "이미 다른 회원이 쓰는 소셜 계정은 link=taken")
        check(where(callback("kakao", {**link_cookies, "oauth_state": "bad"}, info=info)).endswith("link=error"), "연동 중 state 가 틀리면 link=error")

        # ---------- 9) 연결 목록 / 해제 ----------
        with db() as s:
            mine = s.get(User, me_id)
            out = oauth.my_identities(mine, s)
            check(out == {"providers": ["google", "kakao"], "has_password": True}, "연결된 로그인 수단과 비밀번호 사용 여부")
            check(code_of(lambda: oauth.unlink_identity("naver", mine, s)) == 404, "모르는 제공자 해제는 404")
            oauth.unlink_identity("google", mine, s)
            check(oauth.my_identities(mine, s)["providers"] == ["kakao"], "연동 해제")
            check(code_of(lambda: oauth.unlink_identity("google", mine, s)) == 404, "연결돼 있지 않으면 404")
            oauth.unlink_identity("kakao", mine, s)
            check(oauth.my_identities(mine, s)["providers"] == [], "비밀번호가 있으면 마지막 소셜도 해제 가능")

        with db() as s:
            only = oauth.find_or_create_user(s, "kakao", "ONLY", "혼자", None)
            check(code_of(lambda: oauth.unlink_identity("kakao", only, s)) == 400, "비밀번호 없이 소셜 하나뿐이면 해제할 수 없다 (400)")
            check(oauth.my_identities(only, s)["has_password"] is False, "비밀번호가 없는 회원 표시")
            oauth.link_account(s, only, "google", "ONLY-G")
            oauth.unlink_identity("kakao", only, s)
            check(oauth.my_identities(only, s)["providers"] == ["google"], "다른 수단이 남아 있으면 해제 가능")


if __name__ == "__main__":
    main()
