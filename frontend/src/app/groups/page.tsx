'use client';

import { useCallback, useEffect, useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { api, ApiError } from '@/lib/api';
import AppShell from '@/components/AppShell';
import GroupsMeetingCalendar from '@/features/calendar/GroupsMeetingCalendar';
import Panel from '@/components/Panel';
import './groups-page.css';

type CalMeeting = {
  id: number;
  group_id: number;
  title: string;
  location: string;
  meeting_time: string;
  status: string;
};

type Group = {
  id: number;
  name: string;
  icon: string | null;
  description: string | null;
  role: string;
};

export default function GroupsPage() {
  const router = useRouter();

  const [groups, setGroups] = useState<Group[]>([]);
  const [meetings, setMeetings] = useState<CalMeeting[] | undefined>(undefined);
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [creating, setCreating] = useState(false);
  const [showCreateCard, setShowCreateCard] = useState(false);

  const loadGroups = useCallback(async () => {
    try {
      const [data, mine] = await Promise.all([
        api<Group[]>('/groups'),
        api<{ meetings: CalMeeting[] }>('/me/meetings').catch(() => null),
      ]);

      setGroups(data);
      setMeetings(mine ? mine.meetings : undefined);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        router.push('/login');
        return;
      }

      setError(err instanceof ApiError ? err.message : '오류가 발생했습니다.');
    } finally {
      setLoading(false);
    }
  }, [router]);

  useEffect(() => {
    try {
      const pending = sessionStorage.getItem('pending_invite');

      if (pending) {
        sessionStorage.removeItem('pending_invite');

        if (pending.startsWith('/invite/')) {
          router.replace(pending);
          return;
        }
      }
    } catch {
      // sessionStorage를 사용할 수 없는 환경이면 넘어간다.
    }

    loadGroups();
  }, [loadGroups, router]);

  async function onCreate(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setError('');
    setCreating(true);

    try {
      await api('/groups', {
        method: 'POST',
        body: {
          name,
          description: description || null,
        },
      });

      setName('');
      setDescription('');
      setShowCreateCard(false);

      await loadGroups();
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        router.push('/login');
        return;
      }

      setError(err instanceof ApiError ? err.message : '오류가 발생했습니다.');
    } finally {
      setCreating(false);
    }
  }

  function renderCreateForm(idSuffix: 'desktop' | 'mobile') {
    return (
      <>
        <p className="muted" style={{ marginBottom: 18 }}>
          만든 뒤에 초대 링크로 친구를 불러올 수 있어요.
        </p>

        <form onSubmit={onCreate}>
          <div className="field">
            <label htmlFor={`group-name-${idSuffix}`}>그룹 이름 *</label>
            <input
              id={`group-name-${idSuffix}`}
              className="input"
              type="text"
              placeholder="예. 느린 주말"
              value={name}
              onChange={(e) => setName(e.target.value)}
              maxLength={50}
              required
            />
            <span className="hint">
              친구들이 알아볼 수 있는 이름 · {name.length} / 50자
            </span>
          </div>

          <div className="field">
            <label htmlFor={`group-desc-${idSuffix}`}>그룹 소개 (선택)</label>
            <input
              id={`group-desc-${idSuffix}`}
              className="input"
              type="text"
              placeholder="함께하고 싶은 이야기를 적어 주세요"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
            />
          </div>

          <button className="btn block" type="submit" disabled={creating}>
            {creating ? '만드는 중…' : '그룹 만들기 →'}
          </button>
        </form>

        <p className="meta" style={{ marginTop: 14 }}>
          초대한 친구만 참여할 수 있어요. 그룹은 검색에 노출되지 않아요.
        </p>
      </>
    );
  }

  return (
    <AppShell>
      <div className="page-head gp-head">
        <div>
          <p className="eyebrow">우리만의 공간</p>
          <h1 className="page-title">내 그룹</h1>
          <p className="page-sub">
            함께할 친구들과 대화, 약속, 사진을 나눌 작은 공간이에요.
          </p>
        </div>
      </div>

      {error && <div className="error">{error}</div>}

      <div
        className={`gp-board${groups.length > 0 && !loading ? '' : ' gp-solo'}`}
      >
        {groups.length > 0 && !loading && (
          <Panel
            title="우리 약속 달력"
            kicker="SCHEDULE"
            className="gp-calendar"
            action={
              <Link className="panel-action" href="/meetings">
                약속 목록 →
              </Link>
            }
          >
            <div className="gp-cal-frame">
              <GroupsMeetingCalendar
                groups={groups}
                meetings={meetings}
                listHref="/meetings"
                dashboard
                selectionOnly
              />
            </div>
          </Panel>
        )}

        <div className="gp-side">
          <Panel title="함께하는 그룹" kicker="MY GROUPS" className="gp-groups">
            {loading ? (
              <p className="muted">불러오는 중...</p>
            ) : groups.length === 0 ? (
              <div className="gp-empty">
                <p className="card-title">아직 그룹이 없어요</p>
                <p className="muted" style={{ marginTop: 6 }}>
                  아래의 새 그룹 만들기 버튼을 눌러 첫 그룹을 만들어 보세요.
                </p>
              </div>
            ) : (
              <div className="gp-list">
                {groups.map((g, index) => (
                  <Link key={g.id} href={`/groups/${g.id}`} className="gp-row">
                    <div className="gp-row-top">
                      <span className="gp-row-number">
                        {String(index + 1).padStart(2, '0')}
                      </span>

                      <span className="gp-row-icon">
                        {g.icon || g.name.slice(0, 1)}
                      </span>

                      <div className="gp-row-copy">
                        <strong>{g.name}</strong>

                        {g.description && (
                          <span className="gp-row-description">
                            {g.description}
                          </span>
                        )}
                      </div>
                    </div>

                    <div className="gp-row-bottom">
                      <span className="gp-role">
                        {g.role === 'owner' ? '방장' : '멤버'}
                      </span>

                      <span className="gp-open">열기 →</span>
                    </div>
                  </Link>
                ))}
              </div>
            )}
          </Panel>

          {/* PC에서는 기존 생성 폼을 항상 표시 */}
          <Panel
            title="새 그룹 만들기"
            kicker="NEW GROUP"
            className="gp-new gp-new-desktop"
          >
            {renderCreateForm('desktop')}
          </Panel>

          {/* 모바일 전용 생성 버튼 */}
          <button
            type="button"
            className="gp-create-trigger"
            aria-expanded={showCreateCard}
            onClick={() => setShowCreateCard((prev) => !prev)}
          >
            <span className="gp-create-trigger-icon">
              {showCreateCard ? '−' : '+'}
            </span>
            <span>
              {showCreateCard ? '새 그룹 만들기 닫기' : '새 그룹 만들기'}
            </span>
          </button>

          {/* 모바일에서는 버튼을 눌렀을 때만 생성 폼 표시 */}
          {showCreateCard && (
            <Panel
              title="새 그룹 만들기"
              kicker="NEW GROUP"
              className="gp-new gp-new-mobile"
            >
              {renderCreateForm('mobile')}

              <button
                type="button"
                className="gp-create-cancel"
                onClick={() => setShowCreateCard(false)}
              >
                취소
              </button>
            </Panel>
          )}
        </div>
      </div>

      {groups.length === 0 && !loading && (
        <div className="notice" style={{ marginTop: 20 }}>
          <strong>친구가 모이면, 첫 약속부터 시작해 보세요.</strong>
          <span className="muted">
            그룹 만들기 → 초대 링크 보내기 → 약속 만들기 → 사진 모으기
          </span>
        </div>
      )}
    </AppShell>
  );
}
