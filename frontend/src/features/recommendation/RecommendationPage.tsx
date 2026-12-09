'use client'

import { memo, useCallback, useEffect, useRef, useState } from 'react'
import { useRouter, useSearchParams } from 'next/navigation'
import Link from 'next/link'

import BaseKakaoMap, {
  connectionColor,
  memberColor,
  type MapPlace,
} from '../map/BaseKakaoMap'
import styles from '../map/map.module.css'
import layout from './recommendation.module.css'
import css from './nearby.module.css'
import { usePlacePlan } from './usePlacePlan'
import NearbyPlaces, { type PickedPlace } from './NearbyPlaces'
import PickTray from './PickTray'
import { saveVotePicks } from '@/lib/votePicks'
import { api, watchApi } from '@/lib/api'
import Avatar from '@/components/Avatar'
import { LAST_GROUP_KEY } from '@/components/Sidebar'

// 투표 후보로 담을 수 있는 최대 장소 수 (채팅 투표 항목 최대 개수와 같다)
const MAX_PICKS = 6

// 상태 조회 응답이 같으면 지도는 다시 그리지 않아 사용자의 확대/이동을 유지한다.
const StableKakaoMap = memo(
  BaseKakaoMap,
  (previous, next) =>
    previous.selectedPlaceId === next.selectedPlaceId &&
    previous.height === next.height &&
    previous.connectDepartures === next.connectDepartures &&
    previous.onPlaceClick === next.onPlaceClick &&
    JSON.stringify(previous.places) === JSON.stringify(next.places),
)

interface SearchPlace {
  id: string
  place_name: string
  road_address_name: string
  address_name: string
  x: string
  y: string
}

function travelTime(minutes: number) {
  if (!Number.isFinite(minutes) || minutes < 0) return '시간 정보 없음'
  if (minutes > 0 && minutes < 1) return '1분 미만'
  const whole = Math.floor(minutes)
  const hours = Math.floor(whole / 60)
  const rest = whole % 60
  if (hours === 0) return `${rest}분`
  return rest === 0 ? `${hours}시간` : `${hours}시간 ${rest}분`
}

/**
 * 추천 화면에 처음 들어왔을 때는 이전 버전의 안내 페이지를 렌더링하지 않는다.
 * 실제 그룹 데이터가 오기 전에도 현재 모바일 추천 화면과 동일한 외형을 표시한다.
 */
export function RecommendationEntryState({ error }: { error?: string }) {
  return (
    <div className={`${styles.page} ${layout.page} ${layout.entryState}`}>
      <header className={layout.header}>
        <nav className={`shell-header ${layout.mobileTopbar}`} aria-label="모여락 모바일 상단 메뉴">
          <span className="group-mark" aria-hidden="true">모</span>
          <Link className="brand" href="/groups" aria-label="모여락 그룹 홈으로">
            <span>모여락</span>
          </Link>
          <div className={`header-right ${layout.mobileHeaderRight}`}>
            <Link href="/groups" className={layout.entryHomeLink}>그룹 홈</Link>
          </div>
        </nav>
        <div className={layout.headerCopy}>
          <p className={layout.eyebrow}>MEETING PLACE · 약속 장소 정하기</p>
          <h1>우리 어디서 만날까요?</h1>
          <p className={styles.hint}>
            각자의 이동시간을 살펴보고, 함께 만나기 좋은 장소를 골라요.
          </p>
        </div>
      </header>
      <div className={layout.summary}>
        <span className={layout.mobileGroupIcon} aria-hidden="true">♧</span>
        <div className={layout.groupCopy}>
          <strong>약속 장소 정하기</strong>
        </div>
        {!error && <span className={layout.summaryBadge}>불러오는 중</span>}
      </div>
      <div className={layout.entryNotice} role={error ? 'alert' : 'status'}>
        <p>{error || '그룹의 출발지 정보를 불러오고 있어요.'}</p>
        {error && (
          <p>
            <Link href="/groups">내 그룹으로 돌아가기</Link>
          </p>
        )}
      </div>
    </div>
  )
}

export default function RecommendationPage() {
  const params = useSearchParams()
  const groupId = params.get('groupId') ?? ''
  const planId = params.get('planId') ?? ''
  if (
    !/^[1-9]\d*$/.test(groupId) ||
    !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(
      planId,
    )
  ) {
    return <RecommendationEntryState error="추천 링크가 올바르지 않아요. 그룹 채팅에서 장소 선택을 다시 눌러 주세요." />
  }
  return (
    <DepartureEditor
      key={`${groupId}-${planId}`}
      groupId={groupId}
      planId={planId}
    />
  )
}

function DepartureEditor({
  groupId,
  planId,
}: {
  groupId: string
  planId: string
}) {
  const {
    plan,
    error,
    saving,
    recommending,
    connected,
    saveDeparture: persistDeparture,
    recommend,
  } = usePlacePlan(groupId, planId)
  const router = useRouter()
  // 기존 모여락 공통 헤더에서 사용하는 계정/그룹 정보를 그대로 가져온다.
  // 추천 화면 전용 상단바라 공통 사이드바와 하단 메뉴는 추가하지 않는다.
  const [headerProfile, setHeaderProfile] = useState<{
    nickname?: string
    profile_image?: string | null
  } | null>(null)
  const [headerGroups, setHeaderGroups] = useState<{
    id: number
    name: string
    icon?: string | null
  }[]>([])
  useEffect(() => {
    const stopProfile = watchApi<{ nickname?: string; profile_image?: string | null }>(
      '/auth/me', setHeaderProfile, () => setHeaderProfile(null),
    )
    const stopGroups = watchApi<{ id: number; name: string; icon?: string | null }[]>(
      '/groups', setHeaderGroups, () => setHeaderGroups([]),
    )
    return () => { stopProfile(); stopGroups() }
  }, [])
  async function logoutFromRecommendation() {
    try {
      await api('/auth/logout', { method: 'POST' })
    } finally {
      try { localStorage.removeItem(LAST_GROUP_KEY) } catch { /* optional */ }
      router.push('/login')
    }
  }
  // 피그마 프로토타입의 모바일 카드 흐름만 별도로 적용한다.
  // 기존 출발지 수정, 공유 지도, 장소 추천, 투표 로직은 공통으로 사용한다.
  const [isMobile, setIsMobile] = useState(false)
  const [mobileOriginOpen, setMobileOriginOpen] = useState(false)
  const [mobileFriendsOpen, setMobileFriendsOpen] = useState(false)
  const [mobileMapOpen, setMobileMapOpen] = useState(false)
  useEffect(() => {
    const media = window.matchMedia('(max-width: 680px)')
    const sync = () => setIsMobile(media.matches)
    sync()
    media.addEventListener('change', sync)
    return () => media.removeEventListener('change', sync)
  }, [])
  useEffect(() => {
    if (!mobileMapOpen) return
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setMobileMapOpen(false)
    }
    window.addEventListener('keydown', closeOnEscape)
    return () => window.removeEventListener('keydown', closeOnEscape)
  }, [mobileMapOpen])
  const [editingUserId, setEditingUserId] = useState<number | null>(null)
  const [keyword, setKeyword] = useState('')
  const [results, setResults] = useState<SearchPlace[]>([])
  const [selectedId, setSelectedId] = useState('')
  const mapSectionRef = useRef<HTMLElement>(null)
  const originSectionRef = useRef<HTMLElement>(null)
  const selectRecommendation = (id: string) => {
    setSelectedId(`recommend-${id}`)
    if (isMobile) setMobileMapOpen(true)
    else mapSectionRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }
  const handlePlaceClick = useCallback(
    (place: MapPlace) => setSelectedId(place.id),
    [],
  )
  const [searching, setSearching] = useState(false)
  const [mapView, setMapView] = useState(0)
  // 주변 장소(식당·카페 등)를 지도 마커로 보여 준다. 역마다 따로 보관한다.
  const [nearby, setNearby] = useState<Record<string, MapPlace[]>>({})
  const setNearbyFor = useCallback((stationId: string, list: MapPlace[]) => {
    setNearby((cur) => {
      if (list.length === 0) {
        if (!(stationId in cur)) return cur
        const rest = { ...cur }
        delete rest[stationId]
        return rest
      }
      return { ...cur, [stationId]: list }
    })
  }, [])
  const selectNearby = (id: string) => {
    setSelectedId(id)
    if (isMobile) setMobileMapOpen(true)
    else mapSectionRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }
  // 투표 후보로 담은 장소
  const [picks, setPicks] = useState<PickedPlace[]>([])
  const [pickNotice, setPickNotice] = useState('')
  const togglePick = (place: PickedPlace) => {
    setPickNotice('')
    if (picks.some((p) => p.id === place.id)) {
      setPicks(picks.filter((p) => p.id !== place.id))
      return
    }
    if (picks.length >= MAX_PICKS) {
      setPickNotice(`투표 후보는 최대 ${MAX_PICKS}개까지 담을 수 있어요.`)
      return
    }
    setPicks([...picks, place])
  }
  // 담은 장소를 채팅의 투표 만들기 창으로 넘긴다
  const sendPicksToChat = () => {
    if (picks.length < 2) return
    saveVotePicks(
      groupId,
      picks.map((p) => ({
        id: p.id,
        name: p.name,
        address: p.address || null,
        lat: p.lat,
        lng: p.lng,
      })),
    )
    router.push(`/groups/${groupId}/chat`)
  }
  const [message, setMessage] = useState('')
  const searchVersion = useRef(0)
  const me = plan?.me
  const group = {
    id: Number(groupId),
    name: plan?.group_name ?? '',
    members: plan?.members ?? [],
  }
  const departure = plan?.own_departure ?? null
  const editingMember =
    group.members.find((m) => m.user_id === editingUserId) ??
    group.members.find((m) => m.user_id === me?.id)
  const editingDeparture = editingMember?.departure ?? null

  useEffect(
    () => () => {
      searchVersion.current += 1
    },
    [],
  )

  const searchPlaces = () => {
    const query = keyword.trim()
    if (!query || searching) {
      if (!query) setMessage('출발지를 입력해 주세요.')
      return
    }

    const kakao = window.kakao
    if (!kakao?.maps?.services?.Places) {
      setMessage('지도를 준비하고 있어요. 잠시 후 다시 검색해 주세요.')
      return
    }

    const version = ++searchVersion.current
    setSearching(true)
    setMessage('')
    setSelectedId('')

    const service = new kakao.maps.services.Places()
    service.keywordSearch(query, (data: SearchPlace[], status: string) => {
      if (version !== searchVersion.current) return
      setSearching(false)
      if (status === kakao.maps.services.Status.OK) {
        setResults(data)
      } else {
        setResults([])
        setMessage(
          status === kakao.maps.services.Status.ZERO_RESULT
            ? '검색 결과가 없어요. 다른 검색어를 입력해 주세요.'
            : '검색에 실패했어요. 다시 시도해 주세요.',
        )
      }
    })
  }

  const saveDeparture = async (place: SearchPlace) => {
    const latitude = Number(place.y)
    const longitude = Number(place.x)
    if (
      !Number.isFinite(latitude) ||
      !Number.isFinite(longitude) ||
      Math.abs(latitude) > 90 ||
      Math.abs(longitude) > 180
    ) {
      setMessage('장소 좌표가 올바르지 않습니다.')
      return
    }

    searchVersion.current += 1
    setSearching(false)
    const saved = await persistDeparture(
      {
        place_id: place.id,
        name: place.place_name,
        address: place.road_address_name || place.address_name || '',
        latitude,
        longitude,
      },
      editingMember?.user_id,
    )
    if (!saved) return
    setResults([])
    setKeyword('')
    setSelectedId('')
    setMessage(
      `${editingMember?.nickname ?? '멤버'}님의 출발지를 저장했어요. 입력한 멤버들의 위치로 추천받을 수 있어요.`,
    )
    if (isMobile) {
      setMobileOriginOpen(false)
      setMobileFriendsOpen(true)
    }
  }

  const removeDeparture = async (targetUserId = editingMember?.user_id) => {
    searchVersion.current += 1
    setSearching(false)
    if (!(await persistDeparture(null, targetUserId))) return
    setResults([])
    setSelectedId('')
    setMessage('')
  }

  const recommendations = !saving ? (plan?.result?.recommendations ?? []) : []
  const selectedRecommendation = recommendations.find(
    (place) => `recommend-${place.id}` === selectedId,
  )
  const memberPlaces: MapPlace[] = group.members.flatMap((member, index) => {
    const saved =
      member.departure ?? (member.user_id === me?.id ? departure : null)
    return saved
      ? [
          {
            id: `departure-${member.user_id}`,
            name: `${member.nickname}: ${saved.name}`,
            latitude: saved.latitude,
            longitude: saved.longitude,
            memberNumber: index + 1,
          },
        ]
      : []
  })

  const nearbyPlaces: MapPlace[] = Array.from(
    new Map(
      Object.values(nearby)
        .flat()
        .map((p) => [p.id, p] as const),
    ).values(),
  )
  const mapPlaces: MapPlace[] = [
    ...memberPlaces,
    ...recommendations.map((place, index) => ({
      ...place,
      id: `recommend-${place.id}`,
      name: `${index + 1}위 · ${place.name}`,
    })),
    ...nearbyPlaces,
    ...results.map((place) => ({
      id: `search-${place.id}`,
      name: place.place_name,
      latitude: Number(place.y),
      longitude: Number(place.x),
    })),
  ]
  const readyCount = group.members.filter((member) => member.ready).length
  const showAllDepartures = () => {
    searchVersion.current += 1
    setSearching(false)
    setResults([])
    setSelectedId('')
    setMapView((value) => value + 1)
    if (isMobile) setMobileMapOpen(true)
  }

  if (!plan || !me) {
    return <RecommendationEntryState error={error || undefined} />
  }

  return (
    <div className={`${styles.page} ${layout.page}`}>
      <header className={layout.header}>
        {/* 실제 AppShell과 같은 전역 클래스/구조를 사용해 상단바 크기까지 공유한다. */}
        <nav className={`shell-header ${layout.mobileTopbar}`} aria-label="모여락 모바일 상단 메뉴">
          <details className={`group-switch-wrap ${layout.mobileGroupSwitch}`}>
            <summary className={`group-switch ${layout.mobileGroupTrigger}`} aria-label="그룹 전환 메뉴">
              <span className="group-mark">
                {headerGroups.find(item => item.id === group.id)?.icon || group.name.slice(0, 1)}
              </span>
            </summary>
            <div className={`group-menu ${layout.mobileGroupMenu}`}>
              {headerGroups.map(item => (
                <Link key={item.id} href={`/groups/${item.id}`}>
                  {item.name}{item.id === group.id ? ' ✓' : ''}
                </Link>
              ))}
              <Link href="/groups">내 그룹 모두 보기</Link>
            </div>
          </details>
          <Link className="brand" href={`/groups/${group.id}`} aria-label="모여락 그룹 홈으로">
            <span>모여락</span>
          </Link>
          <div className={`header-right ${layout.mobileHeaderRight}`}>
            <Link href="/settings" className="header-user" aria-label="내 설정">
              <Avatar
                userId={me.id}
                name={headerProfile?.nickname || me.nickname}
                image={headerProfile?.profile_image}
              />
            </Link>
            <button
              type="button"
              className="btn secondary sm header-logout"
              aria-label="로그아웃"
              onClick={() => void logoutFromRecommendation()}
            >
              <span className="header-logout-text">로그아웃</span>
              <svg className="header-logout-icon" viewBox="0 0 24 24" width="16" height="16" fill="none"
                stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4" />
                <path d="M16 17l5-5-5-5" />
                <path d="M21 12H9" />
              </svg>
            </button>
          </div>
        </nav>
        <div className={layout.headerCopy}>
          <p className={layout.eyebrow}>MEETING PLACE · 약속 장소 정하기</p>
          <h1>우리 어디서 만날까요?</h1>
          <p className={styles.hint}>
            각자의 이동시간을 살펴보고, 함께 만나기 좋은 장소를 골라요.
          </p>
        </div>
        <Link className={layout.backLink} href={`/groups/${group.id}/chat`}>
          그룹 채팅으로 돌아가기 →
        </Link>
      </header>
      <div className={layout.summary}>
        <span className={layout.mobileGroupIcon} aria-hidden="true">♧</span>
        <div className={layout.groupCopy}>
          <p className={layout.summaryKicker}>GROUP PLAN</p>
          <strong>{group.name}</strong>
          <p className={`${styles.hint} ${layout.groupSubtitle}`}>{me.nickname}님 · 함께 정하는 약속 장소</p>
        </div>
        <div className={layout.summaryProgress}>
          <div className={layout.progressDots} aria-hidden="true">
            {group.members.map(member => (
              <span key={member.user_id} className={member.ready ? layout.dotReady : ''} />
            ))}
          </div>
          <span className={layout.summaryBadge}>
            {readyCount}/{group.members.length}명 출발지 입력
          </span>
        </div>
      </div>

      <div className={layout.panel}>
        {error && (
          <p className={styles.message} role="alert">
            {error}
          </p>
        )}
        <p className={`${styles.hint} ${layout.pollingHint}`}>
          {connected
            ? '3초마다 멤버 출발지와 추천 결과를 확인해요.'
            : '연결 확인 중 · 마지막으로 확인한 상태입니다.'}
        </p>
        <div className={layout.departureLayout}>
          <section ref={originSectionRef} data-open={mobileOriginOpen} className={`${styles.search} ${layout.origin}`}>
            <button
              className={layout.mobileOriginToggle}
              type="button"
              aria-expanded={mobileOriginOpen}
              onClick={() => setMobileOriginOpen(value => !value)}
            >
              <span className={layout.mobileToggleIcon} aria-hidden="true">⌖</span>
              <span className={layout.mobileToggleTitle}>{editingMember?.nickname ?? me.nickname} 출발지</span>
              <span className={layout.mobileToggleAction}>{mobileOriginOpen ? '접기' : '멤버 변경'} {mobileOriginOpen ? '⌃' : '⌄'}</span>
            </button>
            <div className={layout.mobileSavedStatus}>
              {editingDeparture ? `✓ ${editingDeparture.name}` : '아직 출발지를 입력하지 않았어요.'}
            </div>
            <div className={layout.sectionHead}>
              <p className={layout.sectionKicker}>DEPARTURE</p>
              <h3>출발지를 알려 주세요</h3>
              <p className={layout.sectionSubtitle}>
                출발할 역이나 장소를 검색해 주세요.
              </p>
            </div>
            <label className={layout.targetLabel}>
              누구의 출발지인가요?
              <select
                className={styles.input}
                value={editingMember?.user_id ?? ''}
                disabled={saving}
                onChange={(event) => {
                  setEditingUserId(Number(event.target.value))
                  searchVersion.current += 1
                  setSearching(false)
                  setResults([])
                  setKeyword('')
                  setMessage('')
                }}
              >
                {group.members.map((member) => (
                  <option key={member.user_id} value={member.user_id}>
                    {member.nickname}
                    {member.user_id === me.id ? ' (나)' : ''}
                  </option>
                ))}
              </select>
            </label>
            <p className={styles.hint}>
              친구와 확인한 출발지를 대신 입력할 수 있어요. 저장하면 기존
              출발지가 변경되고 추천은 초기화돼요.
            </p>
            {editingDeparture && (
              <div className={layout.savedOrigin}>
                <span>저장한 출발지</span>
                <strong>{editingDeparture.name}</strong>
                <button
                  type="button"
                  className={styles.removeButton}
                  disabled={saving}
                  onClick={() => void removeDeparture()}
                >
                  입력 삭제
                </button>
              </div>
            )}
            <form
              className={styles.searchRow}
              onSubmit={(event) => {
                event.preventDefault()
                searchPlaces()
              }}
            >
              <input
                className={styles.input}
                aria-label={`${editingMember?.nickname ?? '멤버'}님 출발지 검색`}
                placeholder="예: 홍대입구역"
                value={keyword}
                onChange={(event) => setKeyword(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === 'Enter' && event.nativeEvent.isComposing)
                    event.preventDefault()
                }}
              />
              <button
                type="submit"
                className={`${styles.button} ${layout.primaryButton}`}
                disabled={searching || saving}
              >
                {searching ? '검색 중' : '검색'}
              </button>
            </form>
            {message && (
              <p className={styles.message} role="status">
                {message}
              </p>
            )}
            <section className={`${styles.results} ${layout.searchResults}`}>
              <div className={styles.heading}>
                <h3>검색 결과</h3>
                <span className={styles.hint}>{results.length}개</span>
              </div>
              {results.length === 0 && (
                <p className={styles.empty}>검색한 장소가 여기에 표시돼요.</p>
              )}
              <div className={styles.resultList}>
                {results.map((place) => (
                  <div
                    key={place.id}
                    className={`${styles.resultCard} ${selectedId === `search-${place.id}` ? styles.resultSelected : ''}`}
                  >
                    <button
                      type="button"
                      className={styles.placeButton}
                      onClick={() => setSelectedId(`search-${place.id}`)}
                    >
                      <p className={styles.placeName}>{place.place_name}</p>
                      <p className={styles.hint}>
                        {place.road_address_name || place.address_name}
                      </p>
                    </button>
                    <button
                      type="button"
                      className={`${styles.button} ${styles.saveButton} ${layout.primaryButton}`}
                      disabled={saving}
                      onClick={() => void saveDeparture(place)}
                    >
                      {saving
                        ? '저장 중'
                        : `${editingMember?.nickname ?? '멤버'}님 출발지로 저장`}
                    </button>
                  </div>
                ))}
              </div>
            </section>
          </section>
          <div className={layout.friendsAndMap}>
            <section data-open={mobileFriendsOpen} className={`${styles.membersSection} ${layout.friends}`}>
              <button
                type="button"
                className={layout.mobileFriendsToggle}
                aria-expanded={mobileFriendsOpen}
                onClick={() => setMobileFriendsOpen(value => !value)}
              >
                <span className={layout.mobileToggleIcon} aria-hidden="true">♧</span>
                <strong>친구들 출발지</strong>
                <span>{mobileFriendsOpen ? '접기 ⌃' : '전체 보기 ⌄'}</span>
              </button>
              <div className={`${styles.heading} ${layout.sectionHead}`}>
                <div>
                  <p className={layout.sectionKicker}>OUR DEPARTURES</p>
                  <h2>친구들의 출발지</h2>
                </div>
                <span className={styles.badge}>
                  {readyCount}/{group.members.length}명 완료
                </span>
              </div>
              <div className={layout.memberGrid}>
                {group.members.map((member, index) => {
                  const isMe = member.user_id === me.id
                  const saved = member.departure ?? (isMe ? departure : null)
                  const color = memberColor(index + 1)
                  return (
                    <div
                      key={member.user_id}
                      className={`${styles.memberCard} ${layout.memberCard} ${isMe ? styles.memberActive : ''}`}
                      style={{ borderTop: `4px solid ${color}` }}
                    >
                      <div className={layout.memberTitle}>
                        <span
                          className={layout.memberNumber}
                          style={{ backgroundColor: color }}
                          aria-label={`${index + 1}번 멤버`}
                        >
                          {index + 1}
                        </span>
                        <p className={`${styles.memberName} ${layout.mobileMemberName}`}>
                          {member.nickname}
                          {isMe ? ' (나)' : ''}
                        </p>
                      </div>
                      <p className={`${styles.memberDeparture} ${layout.mobileMemberDeparture}`}>
                        {saved?.name ??
                          (member.ready
                            ? '출발지 정보를 불러오는 중'
                            : '출발지 입력 대기 중')}
                      </p>
                      {saved?.updated_by != null && (
                        <p className={`${styles.hint} ${layout.mobileMemberNote}`}>
                          {saved.updated_by === member.user_id
                            ? '본인이 입력'
                            : `${group.members.find((m) => m.user_id === saved.updated_by)?.nickname ?? '이전 그룹 멤버'}님이 대신 입력`}
                        </p>
                      )}
                      <div className={layout.memberActions}>
                        <button
                          type="button"
                          className={layout.mobileEditMember}
                          onClick={() => {
                            setEditingUserId(member.user_id)
                            setMobileOriginOpen(true)
                            setMobileFriendsOpen(false)
                            setKeyword('')
                            setResults([])
                            setMessage('')
                            originSectionRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' })
                          }}
                        >
                          {saved ? '수정' : '입력'}
                        </button>
                        {saved && (
                          <button
                            type="button"
                            className={styles.memberButton}
                            onClick={() =>
                              setSelectedId(`departure-${member.user_id}`)
                            }
                          >
                            지도에서 보기
                          </button>
                        )}
                        {saved && (
                          <button
                            type="button"
                            className={styles.removeButton}
                            disabled={saving}
                            onClick={() => void removeDeparture(member.user_id)}
                          >
                            출발지 삭제
                          </button>
                        )}
                      </div>
                    </div>
                  )
                })}
              </div>
              <p className={styles.hint}>
                입력한 출발지는 같은 그룹 멤버의 카드와 지도에 공유돼요. 카드의
                색상·번호가 지도 마커와 같으며, 같은 그룹 멤버가 대신
                입력·수정·삭제할 수 있어요.
              </p>
            </section>
            <div className={layout.mobileMapTeaser}>
              <button type="button" onClick={() => setMobileMapOpen(true)}>
                <span>▧ 지도에서 보기</span><span>›</span>
              </button>
              <p>
                {memberPlaces.length > 0
                  ? `${memberPlaces.length}명의 출발지를 지도에서 확인하세요.`
                  : '출발지를 입력하면 친구들의 위치를 지도에서 확인할 수 있어요.'}
              </p>
            </div>
            <section
              ref={mapSectionRef}
              role={isMobile && mobileMapOpen ? 'dialog' : undefined}
              aria-modal={isMobile && mobileMapOpen ? true : undefined}
              aria-label={isMobile && mobileMapOpen ? '멤버 출발지 지도' : undefined}
              className={`${styles.mapSection} ${layout.mapPanel} ${mobileMapOpen ? layout.mapPanelOpen : ''}`}
            >
              <button
                type="button"
                className={layout.mobileMapClose}
                onClick={() => setMobileMapOpen(false)}
                aria-label="지도 닫기"
              >✕</button>
              <div
                className={`${styles.mapHeader} ${layout.mapHeading} ${layout.sectionHead}`}
              >
                <div>
                  <p className={layout.sectionKicker}>START POINTS MAP</p>
                  <h3>멤버 출발지 지도</h3>
                  <p className={layout.sectionSubtitle}>
                    색상과 번호로 각 멤버의 출발지를 확인하세요.
                  </p>
                </div>
                <button
                  type="button"
                  className={layout.viewAll}
                  disabled={memberPlaces.length === 0}
                  onClick={showAllDepartures}
                >
                  전체 출발지 보기
                </button>
              </div>
              {(!isMobile || mobileMapOpen) && (
                <StableKakaoMap
                  key={`${mapView}-${isMobile ? 'mobile' : 'desktop'}`}
                  places={mapPlaces}
                  selectedPlaceId={selectedId}
                  onPlaceClick={handlePlaceClick}
                  height={isMobile ? 'min(58dvh, 540px)' : '320px'}
                  connectDepartures
                />
              )}
              <p className={styles.hint}>
                멤버 출발지 {memberPlaces.length}곳이 지도에 표시돼요.
                {selectedId.startsWith('recommend-') &&
                recommendations.some(
                  (place) => `recommend-${place.id}` === selectedId,
                )
                  ? ' 멤버별 색상·번호의 선은 선택한 추천 역과의 위치 연결선이며 실제 이동 경로가 아닙니다.'
                  : ' 추천 역을 누르면 각 멤버 출발지와 연결해서 볼 수 있어요.'}
              </p>
              {selectedRecommendation && (
                <div
                  aria-label="선택한 추천 역까지의 멤버별 연결"
                  style={{ marginTop: 12 }}
                >
                  <strong>{selectedRecommendation.name}까지 연결</strong>
                  <ul
                    style={{
                      margin: '8px 0',
                      paddingLeft: 0,
                      listStyle: 'none',
                      display: 'grid',
                      gap: 6,
                    }}
                  >
                    {group.members.map((member, index) => {
                      const position =
                        plan?.result?.member_ids.indexOf(member.user_id) ?? -1
                      const minutes =
                        position >= 0
                          ? selectedRecommendation.member_minutes[position]
                          : undefined
                      return memberPlaces.some(
                        (place) => place.id === `departure-${member.user_id}`,
                      ) ? (
                        <li
                          key={member.user_id}
                          style={{
                            display: 'flex',
                            alignItems: 'center',
                            gap: 8,
                          }}
                        >
                          <span
                            aria-hidden="true"
                            style={{
                              width: 24,
                              borderTop: `4px solid ${connectionColor(index + 1)}`,
                              flexShrink: 0,
                            }}
                          />
                          <span>
                            {index + 1}번 {member.nickname} →{' '}
                            {selectedRecommendation.name}
                            {typeof minutes === 'number'
                              ? ` · 예상 ${travelTime(minutes)}`
                              : ''}
                          </span>
                        </li>
                      ) : null
                    })}
                  </ul>
                  <p className={styles.hint}>
                    선이 겹치는 곳은 선 위의 멤버 번호로 확인하세요.
                  </p>
                </div>
              )}
            </section>
          </div>
        </div>
        <section className={`${layout.recommendations} ${recommendations.length ? layout.hasRecommendations : ''}`}>
          <div className={`${styles.heading} ${layout.sectionHead}`}>
            <div>
              <p className={layout.sectionKicker}>RECOMMENDATIONS</p>
              <h2>이동시간을 비교하고, 만날 곳을 골라요</h2>
            </div>
            <span className={styles.badge}>
              {group.members.filter((m) => m.ready).length}/
              {group.members.length}명 입력 완료
            </span>
          </div>
          <p className={styles.hint}>
            출발지를 입력한 멤버가 2명 이상이면 추천할 수 있어요. 입력하지 않은
            멤버는 계산에서 제외되며, 출발지를 추가·변경·삭제하면 기존 추천은
            초기화돼요.
          </p>
          <button
            type="button"
            className={`${styles.button} ${layout.primaryButton} ${layout.desktopRecommendButton}`}
            style={{ marginTop: 16 }}
            disabled={
              !connected || !plan.can_recommend || saving || recommending
            }
            onClick={() => void recommend()}
          >
            {recommending
              ? '이동시간 비교 중…'
              : plan.result
                ? '약속 장소 다시 추천받기'
                : '약속 장소 추천받기'}
          </button>
          <p className={styles.hint}>
            현재 계산 대상:{' '}
            {group.members
              .filter((m) => m.ready)
              .map((m) => m.nickname)
              .join(', ') || '없음'}{' '}
            · 미입력 {group.members.length - readyCount}명 제외
          </p>
          {recommending && (
            <p role="status">
              멤버별 이동시간을 조회하고 있어요. 잠시 기다려 주세요.
            </p>
          )}
          {plan.result && recommendations.length > 0 && (
            <p className={styles.hint}>
              {plan.result.ranking_rule} · 조회 실패로 제외된 후보{' '}
              {plan.result.excluded_count}곳<br />
              {new Date(plan.result.generated_at).toLocaleString('ko-KR')} 조회
              기준 예상 시간입니다. 같은 입력의 결과는 5분 동안 재사용해요.
            </p>
          )}
          <div className={`${css.stationGrid} ${layout.stationGrid}`}>
            {recommendations.map((place, index) => (
              <article
                key={place.id}
                className={`${css.stationCard} ${layout.stationCard} ${selectedId === `recommend-${place.id}` ? layout.selectedCard : ''}`}
              >
                <div className={css.stationHead}>
                  <span className={css.rank} aria-label={`${index + 1}위`}>
                    {index + 1}
                  </span>
                  <div>
                    <h3 className={css.stationName}>{place.name}</h3>
                    <p className={css.stationAddr}>{place.address}</p>
                  </div>
                </div>
                <div className={`${css.stats} ${layout.stats}`}>
                  <div>
                    <span>평균 이동시간</span>
                    <strong>{travelTime(place.average)}</strong>
                  </div>
                  <div>
                    <span>가장 오래 걸리는 멤버</span>
                    <strong>{travelTime(place.maximum)}</strong>
                  </div>
                </div>
                <ul className={`${css.memberTimes} ${layout.memberTimes}`}>
                  {plan.result?.member_ids.map((id, i) => (
                    <li key={id}>
                      <span>
                        {group.members.find((m) => m.user_id === id)
                          ?.nickname ?? '멤버'}
                      </span>
                      <span className={layout.timeTrack} aria-hidden="true">
                        <span
                          style={{
                            width: `${typeof place.member_minutes[i] === 'number' && Number.isFinite(place.member_minutes[i]) ? Math.min(100, Math.max(0, (place.member_minutes[i] / Math.max(1, ...recommendations.map((r) => (Number.isFinite(r.maximum) ? r.maximum : 0)))) * 100)) : 0}%`,
                          }}
                        />
                      </span>
                      <strong>{travelTime(place.member_minutes[i])}</strong>
                    </li>
                  ))}
                </ul>
                <button
                  type="button"
                  className={css.mapBtn}
                  aria-pressed={selectedId === `recommend-${place.id}`}
                  onClick={() => selectRecommendation(place.id)}
                >
                  지도에서 보기
                </button>
                <NearbyPlaces
                  groupId={groupId}
                  planId={planId}
                  stationId={place.id}
                  stationName={place.name}
                  onPlacesChange={setNearbyFor}
                  selectedId={selectedId}
                  onSelect={selectNearby}
                  picked={picks}
                  onToggle={togglePick}
                />
              </article>
            ))}
          </div>
          <p className={layout.voteGuide}>
            추천 결과까지 공유됩니다. 마음에 드는 장소를 투표 후보로 담아
            채팅에서 투표를 만들 수 있어요.
          </p>
          <p className={styles.hint}>
            막대는 모든 추천 후보에 같은 시간 기준을 적용해 비교해요. 주변
            장소를 2곳 이상 담으면 채팅에서 투표를 만들 수 있어요.
          </p>
          <PickTray
            picks={picks}
            max={MAX_PICKS}
            notice={pickNotice}
            onRemove={togglePick}
            onSend={sendPicksToChat}
          />
        </section>
      </div>
      <div className={layout.mobileBottomBar}>
        <p role="status">
          {recommending
            ? '멤버별 이동시간을 계산하고 있어요.'
            : plan.can_recommend
              ? `출발지를 입력한 ${readyCount}명으로 계산해요.`
              : `추천받으려면 출발지 ${Math.max(0, 2 - readyCount)}개가 더 필요해요.`}
        </p>
        <button
          type="button"
          className={`${styles.button} ${layout.primaryButton}`}
          disabled={!connected || !plan.can_recommend || saving || recommending}
          onClick={() => void recommend()}
        >
          ✧ {recommending ? '이동시간 비교 중…' : plan.result ? '약속 장소 다시 추천받기' : '약속 장소 추천받기'}
        </button>
      </div>
    </div>
  )
}
