"""그룹 만들기·수정 / 멤버(별명·나가기·추방·방장 넘기기) / 초대 링크 검증.
임시 SQLite 만 쓰고 공유 DB 에는 접속하지 않는다.
backend 폴더에서:  python tests/test_groups_invites.py
"""
import os
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

os.environ["DATABASE_URL"] = "sqlite://"
os.environ["ALLOW_DEV_AUTH"] = "false"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi import HTTPException
from sqlalchemy import BigInteger, create_engine, select, text
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from app.db import Base
from app.deps.auth import require_group_member, require_group_owner
from app.models import Group, GroupMember, Invite, User
from app.routers import group_members as gm
from app.routers import groups, invites, location  # noqa: F401  (location: location_shares 표 등록)
from app.schemas import GroupCreateIn
from app.security import hash_token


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
    @classmethod
    def now(cls, tz=None):
        return datetime.now(timezone.utc).replace(tzinfo=None)


def naive_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def main():
    with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp, \
            patch.object(invites, "datetime", NaiveDT):
        engine = create_engine(f"sqlite:///{Path(tmp) / 't.sqlite'}", connect_args={"check_same_thread": False})
        Base.metadata.create_all(engine)

        with Session(engine) as s:
            s.add_all([User(id=i, nickname=n, status="active") for i, n in ((1, "방장"), (2, "둘째"), (3, "셋째"), (4, "넷째"), (5, "외부인"))])
            s.commit()

        def db():
            return Session(engine, expire_on_commit=False)

        def as_member(user, group, s):
            return require_group_member(group, s.get(User, user), s)

        def as_owner(user, group, s):
            return require_group_owner(as_member(user, group, s))

        # ---------- 1) 그룹 만들기 / 내 그룹 목록 ----------
        with db() as s:
            g1 = groups.create_group(GroupCreateIn(name="  우리모임  ", icon="🍀", description="설명"), s.get(User, 1), s)
            g2 = groups.create_group(GroupCreateIn(name="다른모임"), s.get(User, 5), s)
        gid, other = g1.id, g2.id
        check(g1.role == "owner" and g1.name == "우리모임", "그룹을 만들면 만든 사람이 방장, 이름 공백은 지운다")
        with db() as s:
            member = s.get(GroupMember, (gid, 1))
            check(member is not None and member.role == "owner", "방장 등록이 DB 에 저장된다")
            check([g.id for g in groups.list_my_groups(s.get(User, 1), s)] == [gid], "내 그룹 목록에는 내가 속한 그룹만 나온다")
            check([g.id for g in groups.list_my_groups(s.get(User, 2), s)] == [], "그룹이 없으면 빈 목록")
            check(code_of(lambda: as_member(1, other, s)) == 403, "속하지 않은 그룹은 멤버 확인에서 403")

        # 멤버를 초대 링크 없이 직접 넣어 둔다 (가입 순서: 2 → 3)
        with db() as s:
            now = naive_now()
            s.get(GroupMember, (gid, 1)).joined_at = now - timedelta(days=3)  # 방장이 가장 먼저 가입
            s.add(GroupMember(group_id=gid, user_id=2, role="member", joined_at=now - timedelta(days=2)))
            s.add(GroupMember(group_id=gid, user_id=3, role="member", joined_at=now - timedelta(days=1)))
            s.commit()

        # ---------- 2) 그룹 수정 (방장만) ----------
        with db() as s:
            check(code_of(lambda: as_owner(2, gid, s)) == 403, "일반 멤버는 방장 전용 기능을 못 쓴다 (403)")
            me = as_owner(1, gid, s)
            out = groups.update_group(gid, groups.GroupUpdateIn(name="  새이름 ", description="  새 설명  "), me, s)
            check(out.name == "새이름" and out.description == "새 설명" and out.icon == "🍀", "보낸 항목만 바뀌고 나머지는 그대로")
            check(code_of(lambda: groups.update_group(gid, groups.GroupUpdateIn(name="   "), me, s)) == 400, "공백뿐인 이름은 400")
            check(s.get(Group, gid).name == "새이름", "실패한 수정은 반영되지 않는다")
            out = groups.update_group(gid, groups.GroupUpdateIn(icon=""), me, s)
            check(out.icon is None, "빈 아이콘은 지운다")
            groups.update_group(gid, groups.GroupUpdateIn(started_on=date(2026, 3, 1)), me, s)
            check(s.get(Group, gid).started_on == date(2026, 3, 1), "첫 만남일 저장")
            groups.update_group(gid, groups.GroupUpdateIn(started_on=None), me, s)
            check(s.get(Group, gid).started_on is None, "null 을 보내면 첫 만남일을 지운다")
            groups.update_group(gid, groups.GroupUpdateIn(description=None), me, s)
            check(s.get(Group, gid).description is None, "설명도 null 이면 지운다")

        # ---------- 3) 그룹 상세 / 멤버 목록 ----------
        with db() as s:
            detail = gm.group_detail(gid, as_member(2, gid, s), s)
            check(detail.my_role == "member" and len(detail.members) == 3, "상세에는 내 역할과 멤버 3명")
            check([m.user_id for m in detail.members] == [1, 2, 3], "멤버는 가입한 순서대로")
            check([m.is_me for m in detail.members] == [False, True, False], "내 항목에만 is_me")
            check(detail.members[0].role == "owner", "방장 표시")

        # ---------- 4) 그룹 별명 ----------
        with db() as s:
            me2 = as_member(2, gid, s)
            out = gm.set_my_alias(gid, gm.AliasIn(nickname="  둘이  "), me2, s)
            check(out.nickname == "둘이" and out.account_nickname == "둘째" and out.group_nickname == "둘이", "별명을 정하면 화면 이름이 바뀌고 원래 닉네임은 따로 남는다")
            check(code_of(lambda: gm.set_my_alias(gid, gm.AliasIn(nickname="방장"), me2, s)) == 409, "다른 멤버의 닉네임을 별명으로 쓸 수 없다")
            check(code_of(lambda: gm.set_my_alias(gid, gm.AliasIn(nickname="셋째"), me2, s)) == 409, "다른 멤버 닉네임과 같은 별명은 409")
            me3 = as_member(3, gid, s)
            check(code_of(lambda: gm.set_my_alias(gid, gm.AliasIn(nickname="둘이"), me3, s)) == 409, "다른 멤버의 별명도 흉내 낼 수 없다")
            check(code_of(lambda: gm.set_my_alias(gid, gm.AliasIn(nickname="DOOLI"), me3, s)) == 0, "다르면 사용 가능")
            check(gm.set_my_alias(gid, gm.AliasIn(nickname="둘째"), me2, s).nickname == "둘째", "내 원래 닉네임을 별명으로 쓰는 건 괜찮다")
            out = gm.set_my_alias(gid, gm.AliasIn(nickname="   "), me2, s)
            check(out.group_nickname is None and out.nickname == "둘째", "비우면 별명이 해제된다")
            gm.set_my_alias(gid, gm.AliasIn(nickname=None), me3, s)

        # ---------- 5) 방장 넘기기 ----------
        with db() as s:
            me = as_owner(1, gid, s)
            check(code_of(lambda: groups.transfer_owner(gid, groups.OwnerTransferIn(user_id=1), me, s)) == 400, "자기 자신에게는 넘길 수 없다")
            check(code_of(lambda: groups.transfer_owner(gid, groups.OwnerTransferIn(user_id=5), me, s)) == 404, "그룹 멤버가 아닌 사람에게는 넘길 수 없다")
            groups.transfer_owner(gid, groups.OwnerTransferIn(user_id=2), me, s)
            check(s.get(GroupMember, (gid, 2)).role == "owner" and s.get(GroupMember, (gid, 1)).role == "member", "방장이 바뀌고 나는 일반 멤버가 된다")
            check(code_of(lambda: as_owner(1, gid, s)) == 403, "넘긴 뒤에는 방장 기능을 못 쓴다")
            groups.transfer_owner(gid, groups.OwnerTransferIn(user_id=1), as_owner(2, gid, s), s)  # 원래대로

        # ---------- 6) 추방 ----------
        with db() as s:
            me = as_owner(1, gid, s)
            check(code_of(lambda: gm.kick_member(gid, 1, me, s)) == 400, "자기 자신은 추방할 수 없다")
            check(code_of(lambda: gm.kick_member(gid, 5, me, s)) == 404, "멤버가 아닌 사람은 404")
            check(code_of(lambda: gm.kick_member(gid, 99, me, s)) == 404, "없는 회원도 404")
            check(code_of(lambda: as_owner(3, gid, s)) == 403, "일반 멤버는 추방 권한이 없다")
            now = naive_now()
            s.execute(text(
                "INSERT INTO location_shares (group_id, user_id, mode, cell_lat, cell_lng, started_at, updated_at, expires_at) "
                "VALUES (:g, 3, 'ten_min', 37.5, 127.0, :n, :n, :e)"
            ), {"g": gid, "n": now, "e": now + timedelta(minutes=10)})
            s.commit()
            gm.kick_member(gid, 3, me, s)
            check(s.get(GroupMember, (gid, 3)) is None, "추방하면 그룹에서 빠진다")
            check(s.execute(text("SELECT count(*) FROM location_shares WHERE group_id = :g AND user_id = 3"), {"g": gid}).scalar() == 0, "추방된 사람이 공유하던 위치도 지워진다")
            s.add(GroupMember(group_id=gid, user_id=3, role="member", joined_at=naive_now()))
            s.commit()

        # ---------- 7) 나가기 / 방장 승계 ----------
        with db() as s:
            gm.leave_group(gid, as_member(3, gid, s), s)
            check(s.get(GroupMember, (gid, 3)) is None, "일반 멤버가 나가면 그냥 빠진다")
            check(s.get(GroupMember, (gid, 1)).role == "owner", "방장은 그대로")
            s.add(GroupMember(group_id=gid, user_id=3, role="member", joined_at=naive_now()))
            s.commit()
        with db() as s:
            gm.leave_group(gid, as_member(1, gid, s), s)
            check(s.get(GroupMember, (gid, 1)) is None, "방장이 나가면 그룹에서 빠지고")
            check(s.get(GroupMember, (gid, 2)).role == "owner", "가장 먼저 들어온 멤버가 방장이 된다")
            check(s.get(GroupMember, (gid, 3)).role == "member", "다른 멤버는 그대로")
        with db() as s:
            s.add(Invite(group_id=gid, token_hash=hash_token("t"), expires_at=naive_now() + timedelta(days=1), max_uses=5, used_count=0))
            s.commit()
            gm.leave_group(gid, as_member(2, gid, s), s)
            gm.leave_group(gid, as_member(3, gid, s), s)
            check(s.scalars(select(GroupMember).where(GroupMember.group_id == gid)).all() == [], "모두 나가면 멤버가 없다")
            check(s.scalars(select(Invite).where(Invite.group_id == gid)).all() == [], "마지막 멤버가 나가면 초대 링크가 모두 지워진다")

        # ---------- 8) 초대 링크 ----------
        with db() as s:
            g3 = groups.create_group(GroupCreateIn(name="초대방"), s.get(User, 1), s)
        ig = g3.id

        with db() as s:
            owner = as_owner(1, ig, s)
            first = invites.issue_invite(ig, None, owner, s)
            check(first.token and first.invite_url.endswith(f"/invite/{first.token}"), "초대 링크는 /invite/토큰 형태")
            check(first.max_uses == 50, "기본 사용 횟수는 50회")
            row = s.scalars(select(Invite).where(Invite.group_id == ig)).one()
            check(row.token_hash == hash_token(first.token) and row.token_hash != first.token, "DB 에는 토큰의 해시만 저장")
            check(timedelta(hours=23) < row.expires_at - naive_now() <= timedelta(hours=24, minutes=1), "기본 유효 시간은 24시간")
            check(invites.invite_status(ig, owner, s).active is True, "발급 직후에는 active")

            second = invites.issue_invite(ig, invites.InviteCreateIn(expires_hours=1, max_uses=2), owner, s)
            check(second.token != first.token and second.max_uses == 2, "새 링크는 새 토큰")
            rows = s.scalars(select(Invite).where(Invite.group_id == ig)).all()
            check(sum(r.revoked_at is None for r in rows) == 1, "새로 발급하면 이전 링크는 자동 회수 (유효한 링크는 1개)")
            check(code_of(lambda: invites.join_group(first.token, s.get(User, 2), s)) == 404, "회수된 이전 링크로는 가입할 수 없다")
            check(s.get(GroupMember, (ig, 2)) is None, "가입 실패하면 멤버가 늘지 않는다")

            for bad in (dict(expires_hours=0), dict(expires_hours=169), dict(max_uses=0), dict(max_uses=101)):
                try:
                    invites.InviteCreateIn(**bad)
                    ok = False
                except Exception:
                    ok = True
                check(ok, f"발급 옵션 범위 제한: {bad}")

        # 가입
        with db() as s:
            out = invites.join_group(second.token, s.get(User, 2), s)
            check(out.group_id == ig and out.already_member is False, "초대 링크로 가입")
            check(s.get(GroupMember, (ig, 2)).role == "member", "가입한 사람은 일반 멤버")
            used = s.scalars(select(Invite).where(Invite.token_hash == hash_token(second.token))).one().used_count
            check(used == 1, "사용 횟수가 1 늘어난다")
            again = invites.join_group(second.token, s.get(User, 2), s)
            check(again.already_member is True, "이미 멤버가 다시 눌러도 성공으로 돌려준다")
            used = s.scalars(select(Invite).where(Invite.token_hash == hash_token(second.token))).one().used_count
            check(used == 1, "이미 멤버면 사용 횟수를 쓰지 않는다")
            owner_again = invites.join_group(second.token, s.get(User, 1), s)
            check(owner_again.already_member is True, "방장이 자기 링크를 눌러도 이미 멤버")

            check(invites.invite_status(ig, as_owner(1, ig, s), s).used_count == 1, "상태 조회에 사용 횟수가 나온다")
            invites.join_group(second.token, s.get(User, 3), s)
            check(invites.invite_status(ig, as_owner(1, ig, s), s).active is False, "사용 횟수를 다 쓰면 active 가 False")
            check(code_of(lambda: invites.join_group(second.token, s.get(User, 4), s)) == 404, "사용 횟수를 넘으면 가입 불가 (404)")
            check(s.get(GroupMember, (ig, 4)) is None, "횟수 초과로 가입 실패하면 멤버가 늘지 않는다")
            check(s.scalars(select(Invite).where(Invite.token_hash == hash_token(second.token))).one().used_count == 2, "횟수 초과 시도는 사용 횟수를 올리지 않는다")

        # 만료 / 회수 / 없는 링크 — 모두 같은 메시지
        with db() as s:
            owner = as_owner(1, ig, s)
            fresh = invites.issue_invite(ig, invites.InviteCreateIn(expires_hours=1, max_uses=5), owner, s)
            row = s.scalars(select(Invite).where(Invite.token_hash == hash_token(fresh.token))).one()
            row.expires_at = naive_now() - timedelta(minutes=1)
            s.commit()
            check(invites.invite_status(ig, owner, s).active is False, "만료된 링크는 active 가 False")
            messages = set()
            for token in (fresh.token, "no-such-token"):
                try:
                    invites.join_group(token, s.get(User, 4), s)
                except HTTPException as e:
                    check(e.status_code == 404, "만료된 링크와 없는 링크 모두 404")
                    messages.add(e.detail)
            check(messages == {invites.INVALID_INVITE_MSG}, "어떤 이유로 실패했는지 알려 주지 않는 같은 문구")

            live = invites.issue_invite(ig, None, owner, s)
            invites.revoke_invite(ig, owner, s)
            check(invites.invite_status(ig, owner, s).active is False, "회수하면 active 가 False")
            check(code_of(lambda: invites.join_group(live.token, s.get(User, 4), s)) == 404, "회수한 링크로는 가입 불가")
            check(code_of(lambda: as_owner(3, ig, s)) == 403, "일반 멤버는 초대 링크를 발급·회수할 수 없다")
            check(code_of(lambda: as_member(5, ig, s)) == 403, "그룹 밖 사람은 초대 링크 기능에 접근할 수 없다")

        with db() as s:
            empty = invites.invite_status(ig, as_owner(1, ig, s), s)
            check(empty.active is False, "링크가 없거나 회수됐으면 active=False")
            s.delete(s.get(Group, ig))
            s.commit()

    print(f"\n{checks} checks passed")


if __name__ == "__main__":
    main()
