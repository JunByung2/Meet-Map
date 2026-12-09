"""그룹 채팅 목록 · 보내기 · 이전/이후 불러오기 · 번호 목록 검증.
임시 SQLite 만 쓰고 공유 DB 에는 접속하지 않는다.
(메시지 삭제와 사진 연동은 test_linked_delete.py 에서 본다)
backend 폴더에서:  python tests/test_messages.py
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
from sqlalchemy import BigInteger, create_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from app.db import Base
from app.deps.auth import require_group_member
from app.models import Group, GroupMember, User
from app.routers import messages as chat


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


def main():
    with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
        engine = create_engine(f"sqlite:///{Path(tmp) / 't.sqlite'}", connect_args={"check_same_thread": False})
        Base.metadata.create_all(engine)
        with Session(engine) as s:
            s.add_all([User(id=i, nickname=n, status="active") for i, n in ((1, "하나"), (2, "둘"), (3, "셋"), (4, "외부인"))])
            s.flush()
            s.add_all([Group(id=11, name="g11", created_by=1), Group(id=12, name="g12", created_by=4)])
            s.flush()
            s.add_all([
                GroupMember(group_id=11, user_id=1, role="owner"),
                GroupMember(group_id=11, user_id=2, role="member", nickname="둘이"),
                GroupMember(group_id=12, user_id=4, role="owner"),
            ])
            s.commit()

        def ctx(user, group):
            s = Session(engine, expire_on_commit=False)
            u = s.get(User, user)
            return s, u, require_group_member(group, u, s)

        def send(user, group, text):
            s, u, m = ctx(user, group)
            out = chat.send_message(group, chat.MessageIn(text=text), m, u, s)
            s.close()
            return out

        def read(user, group, **kw):
            s, u, m = ctx(user, group)
            out = chat.list_messages(group, kw.get("after_id"), m, u, s, kw.get("before_id"), kw.get("from_date"))
            s.close()
            return out

        # ---------- 1) 보내기 ----------
        out = send(1, 11, "  안녕하세요  ")
        check(out.text == "안녕하세요" and out.mine and out.user_id == 1, "앞뒤 공백을 지우고, 작성자는 로그인한 사람")
        check(out.nickname == "하나" and out.account_nickname == "하나", "별명이 없으면 원래 닉네임")
        out = send(2, 11, "저는 둘이에요")
        check(out.nickname == "둘이" and out.account_nickname == "둘", "그룹 별명이 있으면 별명, 원래 닉네임도 함께 준다")
        s, u, m = ctx(1, 11)
        check(code_of(lambda: chat.send_message(11, chat.MessageIn(text="   "), m, u, s)) == 422, "공백뿐인 메시지는 422")
        s.close()
        for bad in ("", "가" * 1001):
            try:
                chat.MessageIn(text=bad)
                rejected = False
            except ValidationError:
                rejected = True
            check(rejected, f"메시지 길이 제한 (빈 값·1001자 거절): {len(bad)}자")
        check(len(send(1, 11, "가" * 1000).text) == 1000, "1000자까지는 보낼 수 있다")

        # ---------- 2) 접근통제 ----------
        with Session(engine) as s:
            check(code_of(lambda: require_group_member(11, s.get(User, 3), s)) == 403, "그룹 멤버가 아니면 읽기·쓰기 모두 403")
            check(code_of(lambda: require_group_member(11, s.get(User, 4), s)) == 403, "다른 그룹 멤버도 이 그룹은 못 본다")

        # ---------- 3) 목록 ----------
        send(4, 12, "다른 그룹 메시지")
        got = read(1, 11)
        check([m.text for m in got][:2] == ["안녕하세요", "저는 둘이에요"], "오래된 것부터 순서대로")
        check(all(m.group_id == 11 for m in got), "다른 그룹 메시지는 섞이지 않는다")
        check([m.mine for m in got][:2] == [True, False], "내가 보낸 것에만 mine")
        check(len(read(4, 12)) == 1, "다른 그룹에서는 그 그룹 메시지만")

        # ---------- 4) 페이지 나누기 ----------
        with Session(engine) as s:
            base = datetime.now(timezone.utc).replace(tzinfo=None)
            for i in range(1, 121):
                s.add(chat.Message(group_id=11, user_id=1 if i % 2 else 2, text=f"m{i}", created_at=base + timedelta(seconds=i)))
            s.commit()
        first = read(1, 11)
        check(len(first) == chat.PAGE_LIMIT, "처음 열면 최근 100개만")
        check([m.id for m in first] == sorted(m.id for m in first), "100개도 오래된 것부터")
        check(first[-1].text == "m120", "가장 마지막은 가장 최근 메시지")
        older = read(1, 11, before_id=first[0].id)
        check(len(older) > 0 and older[-1].id < first[0].id, "before_id 로 이전 메시지를 불러온다")
        check(all(m.id < first[0].id for m in older), "이전 메시지는 기준보다 번호가 작다")
        check([m.id for m in older] == sorted(m.id for m in older), "이전 메시지도 오래된 것부터")
        newer = read(1, 11, after_id=first[-5].id)
        check([m.text for m in newer] == [m.text for m in first[-4:]], "after_id 로 그 이후 새 메시지만")
        check(read(1, 11, after_id=first[-1].id) == [], "더 새 메시지가 없으면 빈 목록")
        check(len(read(1, 11, after_id=0)) == chat.PAGE_LIMIT, "after_id=0 도 한 번에 100개까지")
        check(len(read(1, 11, from_date=date(2000, 1, 1))) > 0, "from_date 로 그 날짜 이후 대화를 불러온다")
        check(read(1, 11, from_date=date(2999, 1, 1)) == [], "먼 미래 날짜부터는 비어 있다")

        # ---------- 5) 번호 목록 ----------
        s, u, m = ctx(1, 11)
        ids = chat.list_message_ids(11, 0, m, s)
        check(len(ids) == 123 and ids == sorted(ids), "지금 남아 있는 메시지 번호를 순서대로 준다")
        check(chat.list_message_ids(11, ids[-1], m, s) == [ids[-1]], "min_id 이상만 준다")
        s.close()
        s, u, m = ctx(4, 12)
        check(len(chat.list_message_ids(12, 0, m, s)) == 1, "번호 목록도 그 그룹 것만")
        s.close()

        # ---------- 6) 나간 사람의 메시지 ----------
        with Session(engine) as s:
            s.delete(s.get(GroupMember, (11, 2)))
            s.commit()
        last = [m for m in read(1, 11) if m.user_id == 2][0]
        check(last.nickname == "둘" and last.account_nickname == "둘", "그룹을 나간 사람의 메시지는 원래 닉네임으로 보인다 (별명 없음)")

    print(f"\n{checks} checks passed")


if __name__ == "__main__":
    main()
