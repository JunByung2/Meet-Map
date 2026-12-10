"""사진 저장소(storage) / 프로필 사진(avatar) / 추억지도 조회(memory_api) 검증.
Supabase HTTP 는 가짜로 대체하고 임시 SQLite 만 쓴다. 실제 네트워크 접속은 없다.
backend 폴더에서:  python tests/test_storage_avatar_memory.py
"""
import io
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ["DATABASE_URL"] = "sqlite://"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx
from fastapi import HTTPException, Response, UploadFile
from sqlalchemy import BigInteger, create_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from app import storage
from app.db import Base
from app.deps.auth import require_group_member
from app.models import Group, GroupMember, Photo, User
from app.routers import avatar
from memory_api import routes as memory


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


def resp(status=200, text="", content=b"", headers=None, data=None):
    r = MagicMock()
    r.status_code, r.text, r.content, r.headers = status, text, content, headers or {}
    r.json.return_value = data
    return r


JPG = b"\xff\xd8\xff\xe0" + b"0" * 20
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20
WEBP = b"RIFF\x00\x00\x00\x00WEBP" + b"0" * 20


def main():
    with patch.object(storage, "SUPABASE_URL", "https://x.supabase.co"), \
         patch.object(storage, "SUPABASE_SERVICE_KEY", "secret"), \
         patch.object(storage, "PHOTO_BUCKET", "bk"):
        run_storage()
        run_avatar_and_memory()
    print(f"\n{checks} checks passed")


def run_storage():
    # ---------- 1) storage ----------
    check(storage.is_configured() is True, "주소와 키가 있으면 설정됨")
    with patch.object(storage, "SUPABASE_SERVICE_KEY", ""):
        check(storage.is_configured() is False, "키가 없으면 설정 안 됨")
    check(storage._headers() == {"Authorization": "Bearer secret", "apikey": "secret"}, "service_role 키 헤더")
    check(storage._enc("a b/한글.png") == "a%20b/%ED%95%9C%EA%B8%80.png", "경로 인코딩은 / 만 남긴다")
    check(storage.public_style_url("g/1 a.png") == "https://x.supabase.co/storage/v1/object/public/bk/g/1%20a.png", "기록용 고정 주소")

    # 업로드
    with patch.object(storage._client, "post", return_value=resp(200)) as p:
        storage.upload("groups/1/a.png", b"abc", "image/png")
        kw = p.call_args.kwargs
        check(p.call_args.args[0] == "https://x.supabase.co/storage/v1/object/bk/groups/1/a.png", "업로드 주소")
        check(kw["content"] == b"abc" and kw["headers"]["Content-Type"] == "image/png" and kw["headers"]["x-upsert"] == "false", "내용·타입 전달, 덮어쓰기 금지")
    with patch.object(storage._client, "post", return_value=resp(500, text="x" * 500)):
        try:
            storage.upload("a", b"", "image/png")
            check(False, "업로드 실패는 예외")
        except storage.StorageError as e:
            check("500" in str(e) and len(str(e)) < 300, "업로드 실패는 StorageError (본문은 200자까지만)")
    with patch.object(storage._client, "post", side_effect=httpx.ConnectError("no")):
        try:
            storage.upload("a", b"", "image/png")
            check(False, "연결 오류는 예외")
        except storage.StorageError as e:
            check("연결 실패" in str(e), "연결 오류는 StorageError")

    # 내려받기
    with patch("app.storage.httpx.get", return_value=resp(200, content=b"DATA", headers={"content-type": "image/png"})):
        check(storage.download("p") == (b"DATA", "image/png"), "원본 내려받기")
    for code in (404, 400):
        with patch("app.storage.httpx.get", return_value=resp(code)):
            try:
                storage.download("p")
                check(False, "없는 파일")
            except storage.StorageError as e:
                check("찾을 수 없어요" in str(e), f"{code} 는 '찾을 수 없음'")
    with patch("app.storage.httpx.get", return_value=resp(500)):
        try:
            storage.download("p")
            check(False, "다운로드 실패")
        except storage.StorageError as e:
            check("다운로드 실패" in str(e), "다운로드 서버 오류")

    # 삭제
    check(storage.remove([]) is None, "빈 목록은 요청하지 않는다")
    with patch.object(storage._client, "request", return_value=resp(200)) as r:
        storage.remove(["a", "b"])
        check(r.call_args.args[0] == "DELETE" and r.call_args.kwargs["json"] == {"prefixes": ["a", "b"]}, "삭제 요청 본문")
    with patch.object(storage._client, "request", return_value=resp(403)):
        try:
            storage.remove(["a"])
            check(False, "삭제 실패")
        except storage.StorageError:
            check(True, "삭제 실패는 StorageError")

    # 임시 주소 + 캐시
    storage.clear_signed_cache()
    answer = resp(200, data=[{"path": "a", "signedURL": "/object/sign/bk/a?token=1"}, {"path": "b", "error": "nope", "signedURL": None}])
    with patch.object(storage._client, "post", return_value=answer) as p:
        out = storage.signed_urls(["a", "b", "a"])
        check(out == {"a": "https://x.supabase.co/storage/v1/object/sign/bk/a?token=1"}, "임시 주소는 /storage/v1 을 붙이고, 실패한 경로는 빠진다")
        check(p.call_args.kwargs["json"]["paths"] == ["a", "b"], "중복 경로는 한 번만 요청")
        check(p.call_args.kwargs["json"]["expiresIn"] == storage.PHOTO_SIGNED_URL_SECONDS, "유효시간 전달")
        storage.signed_urls(["a"])
        check(p.call_count == 1, "받아 둔 임시 주소는 다시 요청하지 않는다")
        storage.signed_urls(["a", "c"])
        check(p.call_count == 2 and p.call_args.kwargs["json"]["paths"] == ["c"], "없는 것만 추가 요청")
    check(storage.signed_urls([]) == {}, "빈 목록은 빈 결과")
    with patch.object(storage._client, "request", return_value=resp(200)):
        storage.remove(["a"])
    check("a" not in storage._signed_cache, "지운 사진의 임시 주소는 캐시에서도 지운다")
    storage.clear_signed_cache()
    with patch.object(storage._client, "post", return_value=resp(500)):
        try:
            storage.signed_urls(["z"])
            check(False, "주소 발급 실패")
        except storage.StorageError:
            check(True, "주소 발급 실패는 StorageError")
    storage._signed_cache["old"] = (0.0, "stale")
    fresh = resp(200, data=[{"path": "old", "signedURL": "/object/sign/bk/old?t=2"}])
    with patch.object(storage._client, "post", return_value=fresh) as p:
        got = storage.signed_urls(["old"])
        check(p.call_count == 1 and got["old"].endswith("old?t=2"), "만료된 캐시는 버리고 새로 발급")
    storage.clear_signed_cache()
    check(storage._signed_cache == {}, "캐시 비우기")


def run_avatar_and_memory():
    # ---------- 2) 이미지 종류 판별 ----------
    check(avatar._detect_image(JPG) == ("jpg", "image/jpeg"), "JPG 시그니처")
    check(avatar._detect_image(PNG) == ("png", "image/png"), "PNG 시그니처")
    check(avatar._detect_image(WEBP) == ("webp", "image/webp"), "WEBP 시그니처")
    check(avatar._detect_image(b"GIF89a....") is None and avatar._detect_image(b"<?php") is None and avatar._detect_image(b"") is None, "그 밖의 파일은 거절")
    check(avatar._detect_image(b"RIFF\x00\x00\x00\x00WAVE") is None, "RIFF 이지만 WEBP 가 아니면 거절")

    # ---------- 3) 프로필 사진 API ----------
    with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
        engine = create_engine(f"sqlite:///{Path(tmp) / 't.sqlite'}", connect_args={"check_same_thread": False})
        Base.metadata.create_all(engine)
        with Session(engine) as s:
            s.add_all([User(id=i, nickname=f"u{i}", status="active") for i in (1, 2, 3)])
            s.flush()
            s.add_all([Group(id=11, name="g", created_by=1), Group(id=12, name="h", created_by=3)])
            s.flush()
            s.add_all([
                GroupMember(group_id=11, user_id=1, role="owner"),
                GroupMember(group_id=11, user_id=2, role="member"),
                GroupMember(group_id=12, user_id=3, role="owner"),
            ])
            s.commit()

        def up(user_id, data, name="a.jpg"):
            s = Session(engine, expire_on_commit=False)
            try:
                return avatar.upload_avatar(UploadFile(file=io.BytesIO(data), filename=name), s.get(User, user_id), s)
            finally:
                s.close()

        with patch.object(storage, "upload") as upl, patch.object(storage, "remove") as rem:
            out = up(1, JPG, "../../evil.php")
            path = Session(engine).get(User, 1).profile_image
            check(path.startswith("profiles/1/") and path.endswith(".jpg") and "evil" not in path and ".." not in path, "파일 이름은 서버가 새로 만든다 (사용자 이름은 쓰지 않는다)")
            check(out.profile_image == path and out.id == 1, "응답에 새 프로필 사진 경로")
            check(upl.call_args.args[2] == "image/jpeg", "시그니처로 판별한 Content-Type 으로 올린다")
            check(rem.call_count == 0, "이전 사진이 없으면 지울 것도 없다")
            up(1, PNG, "x.png")
            new_path = Session(engine).get(User, 1).profile_image
            check(new_path != path and new_path.endswith(".png"), "새로 올리면 경로가 바뀐다")
            check(rem.call_args.args[0] == [path], "이전에 올린 파일은 정리한다")

            check(code_of(lambda: up(1, b"GIF89a" + b"0" * 10)) == 422, "이미지가 아니면 422")
            check(code_of(lambda: up(1, JPG + b"0" * (2 * 1024 * 1024))) == 422, "2MB 넘으면 422")
            check(Session(engine).get(User, 1).profile_image == new_path, "실패한 업로드는 기존 사진을 바꾸지 않는다")

        with patch.object(storage, "upload", side_effect=storage.StorageError("x")):
            check(code_of(lambda: up(2, JPG)) == 502, "저장소 오류는 502")
            check(Session(engine).get(User, 2).profile_image is None, "저장에 실패하면 DB 도 바뀌지 않는다")
        with patch.object(storage, "SUPABASE_URL", ""):
            check(code_of(lambda: up(2, JPG)) == 503, "저장소 설정이 없으면 503")

        # 소셜 사진 주소는 지우려 해도 저장소 파일 삭제를 건드리지 않는다
        with patch.object(storage, "remove") as rem:
            avatar.remove_own_avatar_file(1, "https://kakao.com/me.jpg")
            avatar.remove_own_avatar_file(1, "profiles/2/other.jpg")
            avatar.remove_own_avatar_file(1, None)
            check(rem.call_count == 0, "소셜 주소·남의 파일·None 은 저장소에서 지우지 않는다")
        with patch.object(storage, "remove", side_effect=storage.StorageError("x")):
            avatar.remove_own_avatar_file(1, "profiles/1/a.jpg")
            check(True, "저장소 정리가 실패해도 예외가 퍼지지 않는다")

        # 삭제
        with patch.object(storage, "remove") as rem:
            s = Session(engine, expire_on_commit=False)
            avatar.delete_avatar(s.get(User, 1), s)
            s.close()
            check(Session(engine).get(User, 1).profile_image is None and rem.call_args.args[0] == [new_path], "프로필 사진 삭제: DB 비우고 파일도 지운다")

        # 조회: 본인 / 같은 그룹 / 다른 그룹
        with Session(engine) as s:
            s.get(User, 2).profile_image = "profiles/2/p.png"
            s.get(User, 3).profile_image = "https://kakao.com/p.jpg"
            s.commit()

        def view(viewer, target):
            s = Session(engine, expire_on_commit=False)
            try:
                return avatar.profile_image(target, s.get(User, viewer), s)
            finally:
                s.close()

        with patch.object(storage, "signed_urls", return_value={"profiles/2/p.png": "https://signed/p"}):
            r = view(2, 2)
            check(r.status_code == 302 and r.headers["location"] == "https://signed/p", "본인은 임시 주소로 이동")
            check(r.headers["cache-control"] == "private, max-age=300", "브라우저 캐시는 private 5분")
            check(view(1, 2).headers["location"] == "https://signed/p", "같은 그룹 멤버는 볼 수 있다")
        check(code_of(lambda: view(1, 3)) == 403, "다른 그룹 사람의 사진은 403")
        check(view(3, 3).headers["location"] == "https://kakao.com/p.jpg", "소셜 사진은 외부 주소 그대로")
        check(code_of(lambda: view(1, 1)) == 404, "사진이 없으면 404")
        check(code_of(lambda: view(1, 999)) == 403, "없는 회원은 같은 그룹이 아니라 403 (존재 여부를 알려주지 않는다)")
        with patch.object(storage, "signed_urls", return_value={}):
            check(code_of(lambda: view(1, 2)) == 404, "임시 주소를 못 받으면 404")
        with patch.object(storage, "signed_urls", side_effect=storage.StorageError("x")):
            check(code_of(lambda: view(1, 2)) == 502, "저장소 오류는 502")

        # ---------- 4) 추억지도 ----------
        def put(group, path, lat, lng, name="장소", user=1, n=[0]):
            n[0] += 1
            return Photo(group_id=group, user_id=user, storage_path=path, batch_id=f"b{n[0]}", place_lat=lat, place_lng=lng, place_name=name, place_id="pid", place_address="addr")

        with Session(engine) as s:
            s.add_all([
                put(11, "groups/11/photos/a/original.png", 37.5, 127.0),
                put(11, "groups/11/photos/b/original.png", 37.6, 127.1, user=2),
                put(11, "groups/11/photos/c/original.png", None, None, name=None),   # 장소 없음
                put(11, "groups/11/photos/d/original.png", 95.0, 127.0),               # 위도 범위 밖
                put(11, "groups/11/photos/e/original.png", 37.0, 200.0),               # 경도 범위 밖
                put(11, "groups/99/photos/f/original.png", 37.1, 127.1),               # 경로가 다른 그룹
                put(11, "groups/11/photos/../../x.png", 37.2, 127.2),                  # 경로 탈출 시도
                put(12, "groups/12/photos/z/original.png", 35.0, 129.0, user=3),        # 다른 그룹 사진
            ])
            s.commit()

        def mem(user, group=11):
            s = Session(engine, expire_on_commit=False)
            u = s.get(User, user)
            m = require_group_member(group, u, s)
            r = Response()
            try:
                return memory.memory_photos(group, r, m, s), r
            finally:
                s.close()

        def fake_sign(paths):
            return {p: f"https://signed/{p}" for p in paths}

        with patch.object(storage, "signed_urls", side_effect=fake_sign) as sg:
            out, r = mem(1)
            paths = [p["storage_path"] for p in out["photos"]]
            check(set(paths) == {"groups/11/photos/a/original.png", "groups/11/photos/b/original.png", "groups/99/photos/f/original.png", "groups/11/photos/../../x.png"}, "장소가 있고 좌표가 올바른 이 그룹 사진만 나온다")
            check(all(p["place_lat"] is not None for p in out["photos"]), "장소 없는 사진은 제외")
            check(not any(p["storage_path"].startswith("groups/12") for p in out["photos"]), "다른 그룹 사진은 섞이지 않는다")
            signed = sg.call_args.args[0]
            check("groups/99/photos/f/original.png" not in signed and "groups/11/photos/../../x.png" not in signed, "다른 그룹 경로와 '..' 경로는 임시 주소를 발급하지 않는다")
            by = {p["storage_path"]: p for p in out["photos"]}
            check(by["groups/11/photos/a/original.png"]["signed_url"] == "https://signed/groups/11/photos/a/original.png", "사진마다 임시 주소")
            check(by["groups/99/photos/f/original.png"]["signed_url"] is None, "허용되지 않은 경로의 임시 주소는 None")
            check(by["groups/11/photos/b/original.png"]["uploader_nickname"] == "u2" and by["groups/11/photos/b/original.png"]["can_edit"] is False, "올린 사람 닉네임, 수정 불가")
            check(out["storage_state"] == "ready" and out["limited"] is False, "허용된 경로가 모두 발급되면 ready")
            check(r.headers["Cache-Control"] == "private, no-store" and "db;dur=" in r.headers["Server-Timing"], "캐시 금지, Server-Timing 헤더")
        with Session(engine) as s:
            check(code_of(lambda: require_group_member(11, s.get(User, 3), s)) == 403, "그룹 밖 사람은 추억지도도 403")

        with patch.object(storage, "signed_urls", side_effect=storage.StorageError("x")):
            out, _ = mem(1)
            check(out["storage_state"] == "unavailable" and all(p["signed_url"] is None for p in out["photos"]), "저장소 장애여도 사진 목록은 주고 unavailable")
        with patch.object(storage, "SUPABASE_URL", ""):
            out, _ = mem(1)
            check(out["storage_state"] == "not_configured", "저장소 설정이 없으면 not_configured")

        with patch.object(storage, "signed_urls", return_value={"groups/11/photos/a": "u"}):
            check(memory.sign_paths(["groups/11/photos/a", "groups/11/photos/b"], 11)[1] == "partial", "일부만 발급되면 partial")
        check(memory.sign_paths([], 11) == ({}, "ready"), "경로가 없으면 ready")
        check(memory.sign_paths([None, 5, "groups/99/photos/a"], 11)[1] == "ready", "문자열이 아니거나 허용 경로가 없으면 발급하지 않는다")
        with patch.object(storage, "signed_urls", return_value={"groups/11/photos/a": "u"}):
            check(memory.sign_paths(["groups/11/photos/a", "groups/11/photos/a"], 11) == ({"groups/11/photos/a": "u"}, "ready"), "중복 경로는 한 번만, 모두 발급되면 ready")

        with patch.object(memory, "LIMIT", 2), patch.object(storage, "signed_urls", side_effect=fake_sign):
            out, _ = mem(1)
            check(out["limited"] is True and len(out["photos"]) <= 2, "개수 제한을 넘으면 limited=True")


if __name__ == "__main__":
    main()
