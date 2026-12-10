"""사진 모음(photos) + 채팅 첨부(chat_files) 검증: 올리기 검사, 묶음, 권한, 내려받기.
Supabase 저장소는 가짜로 대체하고 임시 SQLite 만 쓴다. 실제 네트워크 접속은 없다.
backend 폴더에서:  python tests/test_photos_chatfiles.py
"""
import io
import os
import sys
import tempfile
import uuid
from pathlib import Path
from unittest.mock import patch

os.environ["DATABASE_URL"] = "sqlite://"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi import HTTPException, UploadFile
from pydantic import ValidationError
from sqlalchemy import BigInteger, create_engine, select
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from app import storage
from app.db import Base
from app.deps.auth import require_group_member
from app.models import ChatAttachment, Group, GroupMember, Photo, User
from app.routers import chat_files as cf
from app.routers import photos as ph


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


JPG = b"\xff\xd8\xff\xe0" + b"0" * 30
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 30
WEBP = b"RIFF\x00\x00\x00\x00WEBP" + b"0" * 30
HEIC = b"\x00\x00\x00\x18ftypheic" + b"0" * 30
PDF = b"%PDF-1.4 " + b"0" * 30
ZIPB = b"PK\x03\x04" + b"0" * 30
OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"0" * 30


def uf(data, name):
    return UploadFile(file=io.BytesIO(data), filename=name)


def main():
    # ---------- 1) 순수 도우미 ----------
    check([ph._extension(n) for n in ("a.JPG", "a.jpeg", "a.tar.gz", "noext", None, "")] == ["jpg", "jpg", "gz", "", "", ""], "확장자 추출 (소문자, jpeg→jpg)")
    check(ph._looks_like_image("jpg", JPG) and ph._looks_like_image("png", PNG) and ph._looks_like_image("webp", WEBP) and ph._looks_like_image("heic", HEIC), "정상 사진 시그니처")
    check(not ph._looks_like_image("png", JPG) and not ph._looks_like_image("jpg", b"<html>") and not ph._looks_like_image("gif", b"GIF89a"), "확장자만 바꾼 가짜 파일은 거른다")
    check(not ph._looks_like_image("webp", b"RIFF\x00\x00\x00\x00WAVE"), "RIFF 이지만 WEBP 가 아니면 거절")

    check(ph._parse_place(None, None, None, None, None) is None and ph._parse_place(None, "  ", None, None, None) is None, "장소를 안 골랐으면 None")
    p = ph._parse_place(" id1 ", " 서울역 ", " 주소 ", 37.5, 127.0)
    check(p.id == "id1" and p.name == "서울역" and p.address == "주소" and p.lat == 37.5, "장소 값 앞뒤 공백 제거")
    for bad in (("i", "이름", None, None, None), ("i", "이름", None, 37.5, None), ("i", "", None, 37.5, 127.0), ("i", "이름", None, 91, 127), ("i", "이름", None, 37, 181)):
        check(code_of(lambda b=bad: ph._parse_place(*b)) == 422, f"잘못된 장소 입력은 422: {bad[1:]}")
    check(ph._place_columns(None) == {"place_id": None, "place_name": None, "place_address": None, "place_lat": None, "place_lng": None}, "장소가 없으면 컬럼을 모두 비운다")
    check(ph._place_columns(p)["place_lat"] == 37.5 and ph._place_columns(p)["place_name"] == "서울역", "장소 컬럼 변환")
    check(rejects(ph.CaptionIn, caption="가" * 201) and rejects(ph.RecordIn, title="가" * 61) and rejects(ph.RecordIn, memo="가" * 501), "설명 200자·제목 60자·메모 500자 제한")
    check(rejects(ph.BulkBatchDeleteIn, batch_ids=[]) and rejects(ph.BulkBatchDeleteIn, batch_ids=["a"] * 51), "묶음 삭제는 1~50개")

    check(cf._clean_name("../../etc/passwd") == "passwd" and cf._clean_name("C:\\dir\\문서.pdf") == "문서.pdf", "파일 이름에서 경로를 떼어낸다")
    check(cf._clean_name('a<b>:"|?*.txt') == "ab.txt", "위험 문자를 지운다")
    check(cf._clean_name("a\x00\x1fb.txt") == "ab.txt" and cf._clean_name("   ") == "파일" and cf._clean_name(None) == "파일", "제어문자 제거, 빈 이름은 '파일'")
    check(len(cf._clean_name("가" * 300)) == 150, "이름은 150자까지")
    check(cf._looks_like_file("pdf", PDF) and not cf._looks_like_file("pdf", ZIPB), "PDF 시그니처")
    check(cf._looks_like_file("docx", ZIPB) and cf._looks_like_file("zip", ZIPB) and not cf._looks_like_file("docx", PDF), "docx·zip 은 PK 시그니처")
    check(cf._looks_like_file("doc", OLE) and not cf._looks_like_file("hwp", ZIPB), "doc·hwp 는 OLE 시그니처")
    check(cf._looks_like_file("txt", b"hello") and not cf._looks_like_file("csv", b"a\x00b"), "텍스트 파일은 널 바이트가 있으면 거절")
    check(not cf._looks_like_file("exe", b"MZ") and not cf._looks_like_file("html", b"<html>") and "exe" not in cf.FILE_TYPES and "html" not in cf.FILE_TYPES and "svg" not in cf.FILE_TYPES, "실행 파일·html·svg 는 허용 목록에 없다")

    with patch.object(storage, "SUPABASE_URL", "https://x.supabase.co"), patch.object(storage, "SUPABASE_SERVICE_KEY", "k"):
        flows()
    print(f"\n{checks} checks passed")


def flows():
    uploaded, removed = [], []

    def fake_upload(path, data, content_type):
        uploaded.append((path, content_type, len(data)))

    def fake_remove(paths):
        removed.extend(paths)

    def fake_sign(paths):
        return {p: f"https://signed/{p}" for p in paths}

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

        def ctx(user, group=11):
            s = Session(engine, expire_on_commit=False)
            u = s.get(User, user)
            return s, u, require_group_member(group, u, s)

        pat = [patch.object(storage, "upload", side_effect=fake_upload), patch.object(storage, "remove", side_effect=fake_remove),
               patch.object(storage, "signed_urls", side_effect=fake_sign)]
        for p in pat:
            p.start()

        def up(user, files, group=11, **kw):
            s, u, m = ctx(user, group)
            args = dict(captions=[], title="", memo="", place_id=None, place_name=None, place_address=None, place_lat=None, place_lng=None, batch_id=None, start_index=0)
            args.update(kw)
            try:
                return ph.upload_photos(group, files, member=m, user=u, db=s, **args)
            finally:
                s.close()

        # ---------- 2) 사진 올리기 ----------
        out = up(1, [uf(JPG, "a.jpg"), uf(PNG, "b.PNG")], captions=["  첫째  ", ""], title=" 여행 ", memo=" 좋았다 ", place_id="p1", place_name="서울역", place_lat=37.55, place_lng=126.97)
        check(len(out) == 2 and out[0].batch_id == out[1].batch_id, "여러 장은 한 묶음")
        check([o.sort_order for o in out] == [0, 1] and out[0].caption == "첫째" and out[1].caption is None, "순서 번호, 설명 공백 제거, 빈 설명은 None")
        check(out[0].title == "여행" and out[0].memo == "좋았다" and out[0].place_name == "서울역" and out[1].place_lat == 37.55, "제목·메모·장소가 묶음 전체에 들어간다")
        check(all(o.storage_path.startswith("groups/11/photos/") and o.storage_path.endswith("/original." + e) for o, e in zip(out, ("jpg", "png"))), "저장 경로는 서버가 정한다")
        check(uploaded[-2][1] == "image/jpeg" and uploaded[-1][1] == "image/png", "Content-Type 은 확장자 기준")
        check(out[0].signed_url == f"https://signed/{out[0].storage_path}" and out[0].can_edit is True and out[0].uploader_nickname == "u1", "임시 주소·수정 가능·올린 사람")
        batch = out[0].batch_id
        n_up = len(uploaded)

        before_rows = len(Session(engine).scalars(select(Photo)).all())
        for label, files, kw, status_code in (
            ("허용되지 않은 확장자", [uf(b"GIF89a", "a.gif")], {}, 422),
            ("확장자만 바꾼 가짜 사진", [uf(PDF, "a.jpg")], {}, 422),
            ("사진 한 장이라도 문제면 전체 취소", [uf(JPG, "ok.jpg"), uf(PDF, "bad.png")], {}, 422),
            ("제목 61자", [uf(JPG, "a.jpg")], {"title": "가" * 61}, 422),
            ("메모 501자", [uf(JPG, "a.jpg")], {"memo": "가" * 501}, 422),
            ("설명 201자", [uf(JPG, "a.jpg")], {"captions": ["가" * 201]}, 422),
            ("한 번에 21장", [uf(JPG, f"{i}.jpg") for i in range(21)], {}, 422),
            ("장소 이름만 있고 좌표 없음", [uf(JPG, "a.jpg")], {"place_name": "x"}, 422),
            ("잘못된 묶음 번호", [uf(JPG, "a.jpg")], {"batch_id": "nope"}, 422),
        ):
            check(code_of(lambda f=files, k=kw: up(1, f, **k)) == status_code, f"올리기 거절: {label}")
        check(len(uploaded) == n_up and len(Session(engine).scalars(select(Photo)).all()) == before_rows, "거절된 요청은 저장소에도 DB 에도 아무것도 남기지 않는다")
        with patch.object(ph, "PHOTO_MAX_BYTES", 10):
            check(code_of(lambda: up(1, [uf(JPG, "a.jpg")])) == 413, "용량 초과는 413")
        check(code_of(lambda: up(1, [])) in (422,), "사진을 안 고르면 422")
        with patch.object(storage, "SUPABASE_URL", ""):
            check(code_of(lambda: up(1, [uf(JPG, "a.jpg")])) == 503, "저장소 설정이 없으면 503")

        # 중간 실패 → 이미 올린 파일 정리
        calls = {"n": 0}

        def flaky(path, data, ct):
            calls["n"] += 1
            if calls["n"] == 2:
                raise storage.StorageError("끊김")
            uploaded.append((path, ct, len(data)))

        removed.clear()
        rows_before = len(Session(engine).scalars(select(Photo)).all())
        with patch.object(storage, "upload", side_effect=flaky):
            check(code_of(lambda: up(1, [uf(JPG, "1.jpg"), uf(JPG, "2.jpg"), uf(JPG, "3.jpg")])) == 502, "저장소 오류는 502")
        check(len(removed) == 1 and len(Session(engine).scalars(select(Photo)).all()) == rows_before, "중간에 실패하면 이미 올린 파일을 지우고 DB 에도 남기지 않는다 (반쪽 묶음 방지)")

        # 나눠 올리기
        bid = str(uuid.uuid4())
        a = up(2, [uf(JPG, "1.jpg"), uf(JPG, "2.jpg")], batch_id=bid, start_index=0)
        check({x.batch_id for x in a} == {bid}, "batch_id 를 주면 그 묶음에 올라간다")
        n_up = len(uploaded)
        again = up(2, [uf(JPG, "1.jpg"), uf(JPG, "2.jpg"), uf(PNG, "3.png")], batch_id=bid, start_index=0)
        check(len(uploaded) == n_up + 1 and [x.sort_order for x in again] == [0, 1, 2], "재시도하면 이미 올라간 자리는 건너뛰고 새 사진만 올린다 (중복 없음)")
        check(again[0].id == a[0].id and again[1].id == a[1].id, "이미 있던 자리는 같은 사진을 돌려준다")
        check(code_of(lambda: up(1, [uf(JPG, "x.jpg")], batch_id=bid, start_index=3)) == 403, "남의 묶음에는 사진을 더할 수 없다 (403)")
        check(code_of(lambda: up(3, [uf(JPG, "x.jpg")], group=12, batch_id=bid, start_index=3)) == 403, "다른 그룹에서 같은 묶음 번호로 접근할 수 없다")
        check(code_of(lambda: up(2, [uf(JPG, "x.jpg")], batch_id=str(uuid.uuid4()), start_index=20)) == 422, "나눠 올려도 묶음은 20장까지")

        # ---------- 3) 목록 / 상세 ----------
        s, u, m = ctx(2)
        detail = ph.photo_detail(11, out[0].id, m, u, s)
        check(detail.photo.id == out[0].id and [x.id for x in detail.batch] == [out[0].id, out[1].id], "상세: 같은 묶음 사진이 순서대로 나온다")
        check(detail.photo.can_edit is False, "남이 올린 사진은 수정할 수 없다")
        check(code_of(lambda: ph.photo_detail(11, 99999, m, u, s)) == 404, "없는 사진은 404")
        s.close()
        s, u, m = ctx(3, 12)
        check(code_of(lambda: ph.photo_detail(12, out[0].id, m, u, s)) == 404, "다른 그룹의 사진 번호는 404 (존재 여부를 숨긴다)")
        s.close()
        with Session(engine) as s:
            check(code_of(lambda: require_group_member(11, s.get(User, 3), s)) == 403, "그룹 밖 사람은 403")

        # ---------- 4) 수정 ----------
        s, u, m = ctx(2)
        check(code_of(lambda: ph.update_caption(11, out[0].id, ph.CaptionIn(caption="x"), m, u, s)) == 403, "남의 사진 설명은 못 고친다")
        check(code_of(lambda: ph.update_record(11, batch, ph.RecordIn(title="x"), m, u, s)) == 403, "남의 묶음은 못 고친다")
        s.close()
        s, u, m = ctx(1)  # 방장은 남의 것도 수정 가능
        r = ph.update_caption(11, a[0].id, ph.CaptionIn(caption="  방장이 수정  "), m, u, s)
        check(r.caption == "방장이 수정", "방장은 남의 사진 설명도 고칠 수 있다 (공백 제거)")
        check(ph.update_caption(11, a[0].id, ph.CaptionIn(caption="  "), m, u, s).caption is None, "빈 설명은 None")
        res = ph.update_record(11, batch, ph.RecordIn(title=" 새 제목 ", memo="", place=ph.PlaceIn(name="홍대", lat=37.55, lng=126.92)), m, u, s)
        check(all(x.title == "새 제목" and x.memo is None and x.place_name == "홍대" for x in res), "묶음의 제목·메모·장소를 한꺼번에 바꾼다")
        res = ph.update_record(11, batch, ph.RecordIn(), m, u, s)
        check(all(x.place_name is None and x.place_lat is None and x.title is None for x in res), "place 를 안 보내면 장소가 해제된다")
        check(code_of(lambda: ph.update_record(11, "없는묶음", ph.RecordIn(), m, u, s)) == 404, "없는 묶음은 404")
        s.close()

        # ---------- 5) 내려받기 ----------
        s, u, m = ctx(2)
        with patch.object(storage, "download", return_value=(b"IMG", "image/png")):
            r = ph.download_photo(11, out[1].id, m, s)
            check(r.body == b"IMG" and r.media_type == "image/png", "원본 내려받기")
            check(r.headers["content-disposition"] == f'attachment; filename="meetmap-photo-{out[1].id}.png"', "항상 attachment 로 내려준다")
            check(r.headers["x-content-type-options"] == "nosniff" and r.headers["cache-control"] == "private, no-store", "nosniff, 캐시 금지")
        with patch.object(storage, "download", side_effect=storage.StorageError("없음")):
            check(code_of(lambda: ph.download_photo(11, out[1].id, m, s)) == 502, "저장소 오류는 502")
        check(code_of(lambda: ph.download_photo(11, 99999, m, s)) == 404, "없는 사진은 404")
        s.close()

        # ---------- 6) 삭제 ----------
        s, u, m = ctx(2)
        check(code_of(lambda: ph.delete_batch(11, batch, m, u, s)) == 403, "남의 묶음은 지울 수 없다 (403)")
        r = ph.bulk_delete_batches(11, ph.BulkBatchDeleteIn(batch_ids=[batch, bid]), m, u, s)
        check(r == {"deleted": [bid], "skipped": [batch]}, "여러 개 삭제: 내 것만 지우고 권한 없는 건 건너뛴다")
        check(code_of(lambda: ph.delete_batch(11, "없는묶음", m, u, s)) == 404, "없는 묶음 삭제는 404")
        s.close()
        s, u, m = ctx(1)
        removed.clear()
        ph.delete_batch(11, batch, m, u, s)
        check(len(removed) == 2 and s.scalars(select(Photo).where(Photo.batch_id == batch)).all() == [], "방장은 남의 묶음도 지운다 (저장소 파일과 DB 모두)")
        s.close()

        # ---------- 7) 채팅 첨부 ----------
        def chat(user, data, name, kind, group=11, **kw):
            s, u, m = ctx(user, group)
            args = dict(light=False, place_id=None, place_name=None, place_address=None, place_lat=None, place_lng=None)
            args.update(kw)
            try:
                return cf.upload_chat_file(group, uf(data, name), kind, m, u, s, **args)
            finally:
                s.close()

        img = chat(1, JPG, "../사진.jpg", "image", place_name="강남", place_lat=37.5, place_lng=127.0)
        check(img.kind == "image" and img.filename == "사진.jpg" and img.content_type == "image/jpeg" and img.signed_url, "채팅 사진: 이름 정리, 임시 주소 포함")
        with Session(engine) as s:
            pho = s.scalar(select(Photo).where(Photo.storage_path == s.get(ChatAttachment, img.id).storage_path))
            check(pho is not None and pho.title == "채팅 사진" and pho.place_name == "강남", "채팅 사진은 사진 모음에도 장소와 함께 등록된다")
        check(chat(1, PNG, "a.png", "image", light=True).signed_url is None, "light=true 면 임시 주소를 만들지 않는다")

        doc = chat(2, PDF, "계획서.pdf", "file")
        check(doc.kind == "file" and doc.content_type == "application/pdf" and doc.signed_url is None and doc.size == len(PDF), "문서 첨부: 임시 주소 없음")
        with Session(engine) as s:
            row = s.get(ChatAttachment, doc.id)
            check(row.storage_path.startswith("db:") and row.data == PDF, "문서는 저장소가 아니라 DB 에 저장된다")
        n_up = len(uploaded)
        chat(2, ZIPB, "a.zip", "file")
        check(len(uploaded) == n_up, "문서 파일은 사진 저장소에 올리지 않는다")

        for label, args, status_code in (
            ("kind 가 이상함", (PDF, "a.pdf", "video"), 422),
            ("빈 파일", (b"", "a.pdf", "file"), 422),
            ("사진이 아닌 내용", (PDF, "a.jpg", "image"), 422),
            ("사진 확장자가 아님", (JPG, "a.pdf", "image"), 422),
            ("실행 파일", (b"MZ" + b"0" * 20, "a.exe", "file"), 422),
            ("html 파일", (b"<html>", "a.html", "file"), 422),
            ("확장자만 pdf 인 가짜", (ZIPB, "a.pdf", "file"), 422),
        ):
            check(code_of(lambda a=args: chat(1, *a)) == status_code, f"채팅 첨부 거절: {label}")
        with patch.object(cf, "FILE_MAX_BYTES", 10):
            check(code_of(lambda: chat(1, PDF, "a.pdf", "file")) == 413, "문서 용량 초과는 413")
        with patch.object(storage, "upload", side_effect=storage.StorageError("x")):
            check(code_of(lambda: chat(1, JPG, "a.jpg", "image")) == 502, "채팅 사진 저장 실패는 502")
        with patch.object(storage, "SUPABASE_URL", ""):
            check(code_of(lambda: chat(1, JPG, "a.jpg", "image")) == 503, "저장소 설정이 없으면 사진은 503")
            check(chat(1, PDF, "ok.pdf", "file").kind == "file", "저장소가 없어도 문서 첨부는 된다 (DB 에 저장)")
        check(code_of(lambda: chat(1, PNG, "a.png", "image", place_name="x")) == 422, "채팅 사진: 장소 이름만 있고 좌표 없으면 422")

        # 정보 / 내려받기
        s, u, m = ctx(2)
        check(cf.chat_file_info(11, img.id, m, s).signed_url, "사진 정보에는 임시 주소")
        check(cf.chat_file_info(11, doc.id, m, s).signed_url is None, "문서 정보에는 임시 주소 없음")
        check(code_of(lambda: cf.chat_file_info(11, 99999, m, s)) == 404, "없는 첨부는 404")
        r = cf.download_chat_file(11, doc.id, m, s)
        check(r.body == PDF and r.media_type == "application/pdf", "문서 내려받기")
        check(r.headers["content-disposition"] == "attachment; filename*=UTF-8''%EA%B3%84%ED%9A%8D%EC%84%9C.pdf", "한글 파일 이름은 RFC 5987 로 인코딩")
        check(r.headers["x-content-type-options"] == "nosniff" and r.headers["cache-control"] == "private, no-store", "내려받기 헤더")
        txt = chat(2, b"hi", "a.txt", "file")
        check(cf.download_chat_file(11, txt.id, m, s).media_type == "text/plain", "txt 는 text/plain")
        with patch.object(storage, "download", return_value=(b"OLD", "image/jpeg")):
            check(cf.download_chat_file(11, img.id, m, s).body == b"OLD", "저장소에 올린 예전 파일은 저장소에서 받아 온다")
        s.close()
        s, u, m = ctx(3, 12)
        check(code_of(lambda: cf.chat_file_info(12, doc.id, m, s)) == 404 and code_of(lambda: cf.download_chat_file(12, doc.id, m, s)) == 404, "다른 그룹의 첨부 번호는 404")
        s.close()

        # 여러 개 한 번에
        s, u, m = ctx(2)
        got = cf.chat_files_info(11, f"{img.id},{doc.id},99999,{img.id}", m, s)
        check([g.id for g in got] == [img.id, doc.id], "ids: 중복·없는 번호는 빠지고 요청 순서 유지")
        check(got[0].signed_url and got[1].signed_url is None, "ids: 사진만 임시 주소")
        check(code_of(lambda: cf.chat_files_info(11, "a,b", m, s)) == 422 and code_of(lambda: cf.chat_files_info(11, "", m, s)) == 422, "ids 형식 오류·빈 값은 422")
        check(code_of(lambda: cf.chat_files_info(11, ",".join(str(i) for i in range(1, 102)), m, s)) == 422, "ids 는 100개까지")
        with patch.object(storage, "signed_urls", side_effect=storage.StorageError("x")):
            check(cf.chat_files_info(11, str(img.id), m, s)[0].signed_url is None, "임시 주소 발급이 실패해도 목록은 준다")
        s.close()

        for p in pat:
            p.stop()


if __name__ == "__main__":
    main()
