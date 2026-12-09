'use client'

import {
  useEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from 'react'
import Link from 'next/link'
import { api } from '@/lib/api'
import { loadKakao, searchKeyword } from '@/lib/kakao'
import BaseKakaoMap, { type MapPlace } from './BaseKakaoMap'
import styles from './meetingPlaces.module.css'
import Ico from '@/components/Ico'
import Pager, { pageCount } from '@/components/Pager'

const LIST_SIZE = 5 // 목록은 5개씩 나눠서 보여 준다

type Group = { id: number; name: string; icon: string | null }

type Meeting = {
  id: number
  group_id: number
  title: string
  location: string
  place_address: string | null
  place_lat: number | null
  place_lng: number | null
  meeting_time: string
  status: string
}

type Item = {
  meeting: Meeting
  group: Group
  color: string
  lat: number | null
  lng: number | null
}

// 그룹마다 다른 마커 색 (그룹 번호가 작은 순서대로 배정해서, 늘 같은 그룹은 같은 색)
const GROUP_COLORS = [
  '#E5574F', // 빨강
  '#3B82C4', // 파랑
  '#E09A2B', // 주황
  '#8E5BC2', // 보라
  '#D2578F', // 분홍
  '#7A8B2E', // 올리브
  '#A8704A', // 갈색
  '#4F5BD5', // 남색
]

const FETCH_LIMIT = 15 // 좌표가 없는 약속을 장소 검색으로 찾는 최대 개수

function whenText(iso: string) {
  return new Date(iso).toLocaleString('ko-KR', {
    month: 'long',
    day: 'numeric',
    weekday: 'short',
    hour: 'numeric',
    minute: '2-digit',
  })
}

function dayDiff(iso: string) {
  const d = new Date(iso)
  const n = new Date()
  const a = new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime()
  const b = new Date(n.getFullYear(), n.getMonth(), n.getDate()).getTime()
  return Math.round((a - b) / 86400000)
}

function dLabel(iso: string) {
  const diff = dayDiff(iso)
  if (diff === 0) return '오늘'
  return diff > 0 ? `D-${diff}` : '지난 약속'
}

// 화면 폭이 좁은지(휴대폰) 알려 준다. 서버 렌더링 때는 false.
function useIsMobile(query = '(max-width: 650px)') {
  return useSyncExternalStore(
    (notify) => {
      const mq = window.matchMedia(query)
      mq.addEventListener('change', notify)
      return () => mq.removeEventListener('change', notify)
    },
    () => window.matchMedia(query).matches,
    () => false,
  )
}

function startOfToday() {
  const d = new Date()
  d.setHours(0, 0, 0, 0)
  return d.getTime()
}

/** 내가 속한 모든 그룹의 약속 장소를 지도에 찍는다. 그룹마다 마커 색이 다르다. */
export default function MeetingPlacesMap({
  transitHref,
  groupId,
}: {
  transitHref?: string
  groupId?: string | null // 있으면 그 그룹의 약속만, 없으면 내 모든 그룹의 약속
}) {
  const [items, setItems] = useState<Item[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [range, setRange] = useState<'upcoming' | 'all'>('all')
  const [hidden, setHidden] = useState<Set<number>>(new Set())
  const [selectedId, setSelectedId] = useState('')
  const isMobile = useIsMobile()
  const [q, setQ] = useState('')
  const cardsRef = useRef<HTMLDivElement>(null)
  const [page, setPage] = useState(1)

  useEffect(() => {
    let cancelled = false

    async function load() {
      try {
        const allGroups = await api<Group[]>('/groups')
        // 색은 전체 그룹 기준으로 정해서, 어느 화면에서든 같은 그룹은 같은 색
        const ordered = [...allGroups].sort((a, b) => a.id - b.id)
        const groups = groupId
          ? allGroups.filter((g) => String(g.id) === groupId)
          : allGroups
        const colorOf = new Map(
          ordered.map((g, i) => [g.id, GROUP_COLORS[i % GROUP_COLORS.length]]),
        )
        const results = await Promise.allSettled(
          groups.map((g) => api<Meeting[]>(`/groups/${g.id}/meetings`)),
        )
        if (cancelled) return

        const list: Item[] = []
        groups.forEach((g, i) => {
          const r = results[i]
          if (r.status !== 'fulfilled') return
          for (const m of r.value) {
            if (m.status === 'cancelled') continue
            list.push({
              meeting: m,
              group: g,
              color: colorOf.get(g.id) ?? GROUP_COLORS[0],
              lat: m.place_lat,
              lng: m.place_lng,
            })
          }
        })
        setItems(list)
        setLoading(false)

        // 예전 약속처럼 좌표가 없으면, 장소 이름으로 한 번 검색해서 찾아 본다
        const missing = Array.from(
          new Set(
            list
              .filter((it) => it.lat === null || it.lng === null)
              .map((it) => it.meeting.location),
          ),
        ).slice(0, FETCH_LIMIT)
        if (missing.length === 0) return
        try {
          const kakao = await loadKakao()
          const found = new Map<string, { lat: number; lng: number }>()
          for (const loc of missing) {
            const [first] = await searchKeyword(kakao, loc)
            if (first) found.set(loc, { lat: first.lat, lng: first.lng })
          }
          if (cancelled || found.size === 0) return
          setItems((cur) =>
            cur.map((it) => {
              if (it.lat !== null && it.lng !== null) return it
              const hit = found.get(it.meeting.location)
              return hit ? { ...it, lat: hit.lat, lng: hit.lng } : it
            }),
          )
        } catch {
          /* 카카오 검색을 못 쓰면 좌표 없는 약속은 목록에만 보인다 */
        }
      } catch {
        if (!cancelled) {
          setError('약속 정보를 불러오지 못했어요.')
          setLoading(false)
        }
      }
    }

    void load()
    return () => {
      cancelled = true
    }
  }, [groupId])

  // 그룹 목록(범례): 약속이 있는 그룹만
  const legend = useMemo(() => {
    const map = new Map<
      number,
      { group: Group; color: string; count: number }
    >()
    for (const it of items) {
      const cur = map.get(it.group.id)
      if (cur) cur.count += 1
      else map.set(it.group.id, { group: it.group, color: it.color, count: 1 })
    }
    return Array.from(map.values()).sort((a, b) => a.group.id - b.group.id)
  }, [items])

  const visible = useMemo(() => {
    const from = startOfToday()
    return items
      .filter((it) => !hidden.has(it.group.id))
      .filter(
        (it) =>
          range === 'all' ||
          new Date(it.meeting.meeting_time).getTime() >= from,
      )
      .sort(
        (a, b) =>
          new Date(a.meeting.meeting_time).getTime() -
          new Date(b.meeting.meeting_time).getTime(),
      )
  }, [items, hidden, range])

  // 데스크톱에서도 모바일과 같은 검색을 제공한다. 검색어가 비어 있으면 기존 목록/마커가 그대로 표시된다.
  const shownItems = useMemo(() => {
    const term = q.trim().toLowerCase()
    if (!term) return visible
    return visible.filter((it) =>
      `${it.meeting.title} ${it.meeting.location} ${it.meeting.place_address ?? ''} ${it.group.name}`
        .toLowerCase()
        .includes(term),
    )
  }, [visible, q])

  // places 가 새로 만들어질 때마다 지도가 다시 맞춰지므로, 바뀔 때만 만든다
  const places: MapPlace[] = useMemo(
    () =>
      shownItems
        .filter((it) => it.lat !== null && it.lng !== null)
        .map((it) => ({
          id: `meeting-${it.meeting.id}`,
          name: `${it.meeting.title} · ${it.group.name}`,
          latitude: it.lat as number,
          longitude: it.lng as number,
          color: it.color,
        })),
    [shownItems],
  )

  // 휴대폰 화면: 검색창 글자로 약속 제목 · 장소 · 그룹 이름을 걸러 낸다
  const mobileItems = useMemo(
    () => shownItems.filter((it) => it.lat !== null && it.lng !== null),
    [shownItems],
  )
  const activeMobile =
    mobileItems.find((it) => `meeting-${it.meeting.id}` === selectedId) ??
    mobileItems[0]
  const activeMobileId = activeMobile
    ? `meeting-${activeMobile.meeting.id}`
    : ''

  // 지도에서 마커를 누르면 아래 카드 줄도 그 카드로 넘겨 준다
  useEffect(() => {
    if (!isMobile || !activeMobileId) return
    const list = cardsRef.current
    const selected = list?.querySelector<HTMLElement>(`[data-card="${activeMobileId}"]`)
    if (list && selected) {
      // 세로 카드 목록만 스크롤해 지도/페이지가 갑자기 이동하지 않도록 한다.
      list.scrollTo({
        top: Math.max(0, selected.offsetTop - (list.clientHeight - selected.offsetHeight) / 2),
        behavior: 'smooth',
      })
    }
  }, [isMobile, activeMobileId])

  const pages = pageCount(shownItems.length, LIST_SIZE)
  const safePage = Math.min(page, pages)
  const pageItems = shownItems.slice(
    (safePage - 1) * LIST_SIZE,
    safePage * LIST_SIZE,
  )

  // 지도에서 마커를 누르면 그 약속이 있는 페이지로 목록을 넘긴다
  function pickOnMap(id: string) {
    setSelectedId(id)
    const idx = shownItems.findIndex((it) => `meeting-${it.meeting.id}` === id)
    if (idx >= 0) setPage(Math.floor(idx / LIST_SIZE) + 1)
  }

  const selectedDesktop =
    shownItems.find(
      (it) => `meeting-${it.meeting.id}` === selectedId && it.lat !== null && it.lng !== null,
    ) ?? shownItems.find((it) => it.lat !== null && it.lng !== null)

  function toggleGroup(id: number) {
    setHidden((cur) => {
      const next = new Set(cur)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
    setSelectedId('')
    setPage(1)
  }

  if (loading)
    return (
      <p className="muted" role="status">
        약속 장소를 불러오고 있어요.
      </p>
    )
  if (error)
    return (
      <section className="card">
        <p className="error" role="alert">
          {error}
        </p>
      </section>
    )
  if (items.length === 0)
    return (
      <section className="card">
        <p className="muted">
          아직 확정된 약속이 없어요. 채팅에서 투표로 약속을 정하면 여기에 장소가
          찍혀요.
        </p>
      </section>
    )

  if (isMobile) {
    const mobilePlaces = places.filter((p) =>
      mobileItems.some((it) => `meeting-${it.meeting.id}` === p.id),
    )
    return (
      <section className={styles.stage}>
        <div className={styles.stageMap}>
          <BaseKakaoMap
            places={mobilePlaces}
            selectedPlaceId={activeMobileId}
            onPlaceClick={(p) => setSelectedId(p.id)}
            height="100%"
          />
        </div>
        <div className={styles.sheet}>
          <div className={styles.sheetHead}>
            <h1>어디서 만날까요?</h1>
            {transitHref && (
              <Link href={transitHref} className={styles.sheetLink}>
                교통 경로
              </Link>
            )}
          </div>
          <label className={styles.searchBox}>
            <svg
              width="18"
              height="18"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              aria-hidden="true"
            >
              <circle cx="11" cy="11" r="7" />
              <path d="m20 20-3.5-3.5" />
            </svg>
            <input
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder="장소, 지역을 검색하세요"
              aria-label="약속 장소 검색"
            />
          </label>
          {mobileItems.length > 0 ? (
            <div className={styles.cards} ref={cardsRef}>
              {mobileItems.map((it, i) => {
                const id = `meeting-${it.meeting.id}`
                return (
                  <button
                    key={it.meeting.id}
                    type="button"
                    data-card={id}
                    className={`${styles.card} ${id === activeMobileId ? styles.cardOn : ''}`}
                    onClick={() => setSelectedId(id)}
                  >
                    <span className={styles.pinNo}>
                      <span>{i + 1}</span>
                    </span>
                    <span className={styles.cardText}>
                      <b>{it.meeting.title}</b>
                      <small>
                        {it.group.name} · {whenText(it.meeting.meeting_time)}
                      </small>
                    </span>
                    <strong>{dLabel(it.meeting.meeting_time)}</strong>
                  </button>
                )
              })}
            </div>
          ) : (
            <p className={styles.sheetEmpty}>
              {q.trim()
                ? '검색과 맞는 약속 장소가 없어요.'
                : '지도에 찍을 수 있는 약속이 없어요.'}
            </p>
          )}
          {activeMobile ? (
            <Link
              href={`/groups/${activeMobile.group.id}/meetings`}
              className={styles.cta}
            >
              <Ico n="pin" /> {activeMobile.meeting.location}에서 만나요
            </Link>
          ) : (
            <span className={`${styles.cta} ${styles.ctaOff}`}>
              <Ico n="pin" /> 약속을 골라 주세요
            </span>
          )}
        </div>
      </section>
    )
  }

  return (
    <section className={`${styles.desktopLayout} meeting-spot-desktop`}>
      <aside className={styles.desktopPanel} aria-label="약속 장소 목록">
        <div className={styles.desktopPanelTop}>
          <p className={styles.kicker}>MEETING SPOT</p>
          <h1 className={styles.desktopTitle}>어디서 만날까요?</h1>
          <p className={styles.desktopIntro}>우리 그룹의 약속 장소를 지도에서 확인해요.</p>

          <div className={styles.viewTabs} role="group" aria-label="지도 보기 선택">
            <span className={styles.viewTabCurrent} aria-current="page">약속 장소</span>
            {transitHref && <Link className={styles.viewTabLink} href={transitHref}>교통 경로</Link>}
          </div>

          <div className={styles.desktopLegend} role="group" aria-label="그룹별 약속 표시">
            {legend.map(({ group, color, count }) => {
              const off = hidden.has(group.id)
              return (
                <button
                  key={group.id}
                  type="button"
                  className={`${styles.chip} ${off ? styles.chipOff : ''}`}
                  aria-pressed={!off}
                  title={`${group.name} 약속 ${count}개 ${off ? '표시' : '숨김'}`}
                  onClick={() => toggleGroup(group.id)}
                >
                  <i className={styles.dot} style={{ background: color }} />
                  {group.name}
                  <span className={styles.count}>{count}</span>
                </button>
              )
            })}
          </div>

          <label className={styles.desktopSearch}>
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
              <circle cx="11" cy="11" r="7" />
              <path d="m20 20-3.5-3.5" />
            </svg>
            <input
              type="search"
              value={q}
              onChange={(e) => { setQ(e.target.value); setPage(1) }}
              placeholder="약속, 장소, 지역을 검색하세요"
              aria-label="약속 장소 검색"
            />
          </label>

          <div className={styles.desktopListHeading}>
            <strong>우리 그룹의 약속 장소</strong>
            <span>날짜순 · {shownItems.length}곳</span>
          </div>
          <div className={styles.desktopSegment} role="group" aria-label="기간">
            <button
              type="button"
              className={range === 'upcoming' ? styles.desktopSegmentOn : ''}
              aria-pressed={range === 'upcoming'}
              onClick={() => { setRange('upcoming'); setPage(1); setSelectedId('') }}
            >
              다가오는 약속
            </button>
            <button
              type="button"
              className={range === 'all' ? styles.desktopSegmentOn : ''}
              aria-pressed={range === 'all'}
              onClick={() => { setRange('all'); setPage(1); setSelectedId('') }}
            >
              전체
            </button>
          </div>
        </div>

        <div className={styles.desktopCards}>
          {pageItems.map((it, i) => {
            const id = `meeting-${it.meeting.id}`
            const canShow = it.lat !== null && it.lng !== null
            const isActive = selectedDesktop && `meeting-${selectedDesktop.meeting.id}` === id
            return (
              <div key={`${it.group.id}-${it.meeting.id}`} className={`${styles.desktopCard} ${isActive ? styles.desktopCardActive : ''}`}>
                <button
                  type="button"
                  className={styles.desktopCardButton}
                  disabled={!canShow}
                  onClick={() => pickOnMap(id)}
                  aria-pressed={Boolean(isActive)}
                  aria-label={`${it.meeting.location}, ${it.meeting.title} 지도에서 보기`}
                >
                  <span className={styles.desktopPin} style={{ background: it.color }}>
                    <span>{(safePage - 1) * LIST_SIZE + i + 1}</span>
                  </span>
                  <span className={styles.desktopCardInfo}>
                    <strong>{it.meeting.location || it.meeting.title}</strong>
                    <small>{it.meeting.title} · {it.group.name}</small>
                    <small>{whenText(it.meeting.meeting_time)}</small>
                    {!canShow && <small>위치를 찾지 못했어요</small>}
                  </span>
                  <span className={styles.desktopDDay}>{dLabel(it.meeting.meeting_time)}</span>
                </button>
                <Link className={styles.desktopCardLink} href={`/groups/${it.group.id}/meetings`}>
                  약속 보기 <span aria-hidden="true">↗</span>
                </Link>
              </div>
            )
          })}
          {shownItems.length === 0 && (
            <p className={styles.desktopEmpty} role="status">
              {q.trim() ? '검색과 일치하는 약속 장소가 없어요.' : '현재 조건에 맞는 약속 장소가 없어요.'}
            </p>
          )}
        </div>
        <div className={styles.desktopPanelBottom}>
          <Pager page={safePage} pages={pages} onChange={setPage} />
        </div>
      </aside>

      <div className={styles.desktopMapArea}>
        {places.length > 0 ? (
          <div className={styles.desktopMapSurface}>
            <BaseKakaoMap
              places={places}
              selectedPlaceId={selectedId}
              onPlaceClick={(p) => pickOnMap(p.id)}
              height="100%"
            />
          </div>
        ) : (
          <div className={styles.desktopMapEmpty}>
            {shownItems.length === 0 ? '이 조건에 맞는 약속이 없어요.' : '지도에 표시할 수 있는 장소가 없어요.'}
          </div>
        )}

        {selectedDesktop && (
          <div className={styles.desktopSelectedCard} aria-live="polite">
            <div className={styles.desktopSelectedText}>
              <span className={styles.desktopSelectedBadge}>{dLabel(selectedDesktop.meeting.meeting_time)}</span>
              <h2>{selectedDesktop.meeting.location || selectedDesktop.meeting.title}</h2>
              <p><Ico n="pin" /> {selectedDesktop.group.name} · {whenText(selectedDesktop.meeting.meeting_time)}</p>
            </div>
            <Link className={styles.desktopSelectedAction} href={`/groups/${selectedDesktop.group.id}/meetings`}>
              여기서 만나요
            </Link>
          </div>
        )}
      </div>
    </section>
  )
}
