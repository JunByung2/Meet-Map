'use client'

import { useEffect, useMemo, useRef, useState } from 'react'
import Link from 'next/link'
import PhotoLightbox from '@/components/PhotoLightbox'
import PhotoMap, { type PhotoPin } from './PhotoMap'
import PhotoCollage from './PhotoCollage'
import { api, ApiError } from '@/lib/api'
import './maps.css'
import '@/components/photos.css'
import {
  formatDate,
  groupLabel,
  groupPhotos,
  type Photo,
  type PhotoGroup,
} from './photos'

/** 한 장소에 쌓인 추억들 (같은 장소에서 올린 사진 묶음이 여러 개일 수 있어요) */
type MemoryPlace = {
  key: string
  name: string
  address: string | null
  lat: number
  lng: number
  memories: PhotoGroup[] // 최신순
}

/** "서울 성동구 …" → "서울", "강원특별자치도 강릉시 …" → "강원" */
function regionOf(address: string | null) {
  const first = (address ?? '').trim().split(/\s+/)[0] ?? ''
  return (
    first.replace(/(특별자치도|특별자치시|특별시|광역시|도)$/, '') || '기타'
  )
}

function buildPlaces(photos: Photo[]): MemoryPlace[] {
  const withPlace = photos.filter(
    (p) => p.place_name && p.place_lat != null && p.place_lng != null,
  )
  const map = new Map<string, MemoryPlace>()
  for (const g of groupPhotos(withPlace)) {
    const pl = g.place
    if (!pl) continue
    const key = pl.id || `${pl.lat.toFixed(5)},${pl.lng.toFixed(5)}`
    const found = map.get(key)
    if (found) found.memories.push(g)
    else
      map.set(key, {
        key,
        name: pl.name,
        address: pl.address,
        lat: pl.lat,
        lng: pl.lng,
        memories: [g],
      })
  }
  return mergeNearbyPlaces(Array.from(map.values()))
}

/** 이 거리(m) 안에 있는 "직접 고르지 않은 장소"(사진 위치에서 자동으로 정해진 주소)는 같은 장소로 합쳐요.
 *  같은 방에서 여러 번 찍어도 폰 GPS 오차로 좌표가 조금씩 달라서, 그대로 두면 장소가 여러 곳으로 갈라져요. */
const SAME_PLACE_METERS = 60

function metersBetween(a: { lat: number; lng: number }, b: { lat: number; lng: number }) {
  const dy = (a.lat - b.lat) * 111_320
  const dx = (a.lng - b.lng) * 111_320 * Math.cos(((a.lat + b.lat) / 2) * (Math.PI / 180))
  return Math.hypot(dx, dy)
}

function mergeNearbyPlaces(places: MemoryPlace[]): MemoryPlace[] {
  // 카카오 장소 id 로 고른 장소(이름이 있는 장소)는 그대로 두고, 좌표로만 만들어진 장소끼리 합쳐요
  const auto = places.filter((p) => p.key.includes(','))
  const named = places.filter((p) => !p.key.includes(','))
  const latest = (p: MemoryPlace) => Date.parse(p.memories[0].created_at) || 0
  const sorted = [...auto].sort((a, b) => latest(b) - latest(a))
  const used = new Set<string>()
  const merged: MemoryPlace[] = []
  for (const anchor of sorted) {
    if (used.has(anchor.key)) continue
    used.add(anchor.key)
    const members = [anchor]
    for (const other of sorted) {
      if (used.has(other.key)) continue
      if (metersBetween(anchor, other) <= SAME_PLACE_METERS) {
        used.add(other.key)
        members.push(other)
      }
    }
    if (members.length === 1) {
      merged.push(anchor)
      continue
    }
    const memories = members
      .flatMap((m) => m.memories)
      .sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at))
    merged.push({ ...anchor, memories })
  }
  return [...named, ...merged]
}

export default function MemoryMap({
  groupId,
  wantedBatch = null,
}: {
  groupId: string
  wantedBatch?: string | null
}) {
  const [warning, setWarning] = useState('')
  const [resetKey, setResetKey] = useState(0)
  const [viewerAt, setViewerAt] = useState<number | null>(null)
  const [photos, setPhotos] = useState<Photo[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [search, setSearch] = useState('')
  const [region, setRegion] = useState('전체')
  const [selectedKey, setSelectedKey] = useState('')
  // 장소를 눌러 확대할 때마다 이전 선택을 쌓아 두고, "← 이전"으로 한 단계씩 돌아가요
  const [depth, setDepth] = useState(0) // 지도 확대 기록 개수 (0이면 "← 이전" 숨김)
  const [backKey, setBackKey] = useState(0)
  const nearById = useRef<Record<string, string[]>>({})
  const [nearKeys, setNearKeys] = useState<string[]>([]) // 붙어 있는 여러 장소를 한 번에 눌렀을 때 함께 보여줄 장소들
  const [selectedMemory, setSelectedMemory] = useState('')

  useEffect(() => {
    let cancelled = false
    api<{ photos: Photo[]; limited: boolean; storage_state: string }>(
      `/memory/groups/${groupId}/photos`,
    )
      .then((payload) => {
        const list = payload.photos

        if (cancelled) return
        setPhotos(list)
        const notices = []
        if (payload.limited)
          notices.push('최근 장소 사진 500장만 표시하고 있어요.')
        if (payload.storage_state !== 'ready')
          notices.push(
            '일부 사진 원본을 불러오지 못했어요. 장소와 기록은 확인할 수 있어요.',
          )
        setWarning(notices.join(' '))

        // 사진 상세에서 "지도에서 보기"로 들어오면 그 추억의 장소를 바로 선택
        if (wantedBatch) {
          const target = buildPlaces(list).find((pl) =>
            pl.memories.some((m) => m.key === wantedBatch),
          )
          if (target) {
            setSelectedKey(target.key)
            setSelectedMemory(wantedBatch)
          }
        }
      })
      .catch(
        (e) =>
          !cancelled &&
          setError(
            e instanceof ApiError ? e.message : '추억을 불러오지 못했어요.',
          ),
      )
      .finally(() => !cancelled && setLoading(false))
    return () => {
      cancelled = true
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [groupId, wantedBatch])

  const allPlaces = useMemo(() => buildPlaces(photos), [photos])

  // 지역 칩 (주소 첫 단어 기준) : [이름, 추억 수]
  const regions = useMemo(() => {
    const count = new Map<string, number>()
    for (const pl of allPlaces) {
      const r = regionOf(pl.address)
      count.set(r, (count.get(r) ?? 0) + pl.memories.length)
    }
    return Array.from(count.entries()).sort((a, b) => b[1] - a[1])
  }, [allPlaces])

  const visible = useMemo(() => {
    const q = search.trim().toLocaleLowerCase()
    return allPlaces.filter((pl) => {
      if (region !== '전체' && regionOf(pl.address) !== region) return false
      if (!q) return true
      return [
        pl.name,
        pl.address,
        ...pl.memories.flatMap((m) => [
          m.title,
          m.memo,
          ...m.photos.map((p) => p.caption),
        ]),
      ].some((t) => (t || '').toLocaleLowerCase().includes(q))
    })
  }, [allPlaces, region, search])

  // 지도에 올릴 사진 말풍선: 장소마다 "가장 최근 추억의 첫 사진"을 대표 썸네일로, 그 장소의 사진 장수를 숫자로 보여줘요
  const mapPins: PhotoPin[] = useMemo(
    () =>
      visible.map((pl) => {
        const cover =
          pl.memories.flatMap((m) => m.photos).find((p) => p.signed_url) ?? null
        return {
          id: pl.key,
          name: pl.name,
          latitude: pl.lat,
          longitude: pl.lng,
          count: pl.memories.reduce((n, m) => n + m.photos.length, 0),
          time: Date.parse(pl.memories[0].created_at) || 0,
          thumb: cover?.signed_url ?? null,
        }
      }),
    [visible],
  )

  const place = useMemo(() => {
    const main = visible.find((pl) => pl.key === selectedKey) ?? null
    if (!main || nearKeys.length < 2) return main
    const group = visible.filter((pl) => nearKeys.includes(pl.key))
    if (group.length < 2) return main
    const memories = group
      .flatMap((pl) => pl.memories)
      .sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at))
    return { ...main, name: `${main.name} 외 ${group.length - 1}곳`, memories }
  }, [visible, selectedKey, nearKeys])
  const memory = place
    ? (place.memories.find((m) => m.key === selectedMemory) ??
      place.memories[0])
    : null
  const others =
    place && memory ? place.memories.filter((m) => m.key !== memory.key) : []
  const photoBase = `/groups/${groupId}/photos`
  const memoryCount = visible.reduce((n, pl) => n + pl.memories.length, 0)

  return (
    <>
      <div className="mm-filter">
        <input
          className="mm-search"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="장소 또는 추억 검색"
          aria-label="장소 또는 추억 검색"
        />
        <div className="mm-chips" role="group" aria-label="지역별로 보기">
          <button
            type="button"
            className={region === '전체' ? 'mm-chip active' : 'mm-chip'}
            onClick={() => setRegion('전체')}
          >
            전체 {allPlaces.reduce((n, pl) => n + pl.memories.length, 0)}
          </button>
          {regions.map(([name, n]) => (
            <button
              key={name}
              type="button"
              className={region === name ? 'mm-chip active' : 'mm-chip'}
              onClick={() => setRegion(name)}
            >
              {name} {n}
            </button>
          ))}
        </div>
      </div>

      {error && (
        <div className="error" role="alert">
          {error}
        </div>
      )}
      {warning && (
        <p className="muted" role="status" style={{ marginBottom: 16 }}>
          {warning}
        </p>
      )}

      <div className="mm-grid">
        <div>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, marginBottom: 10 }}>
            {depth > 0 && (
              <button
                type="button"
                className="btn secondary sm"
                onClick={() => setBackKey((k) => k + 1)}
              >
                ← 이전
              </button>
            )}
            <button
              type="button"
              className="btn secondary sm"
              onClick={() => {
                setDepth(0)
                setSelectedKey('')
                setNearKeys([])
                setSelectedMemory('')
                setResetKey((k) => k + 1)
              }}
            >
              ← 전체 지도로
            </button>
          </div>
          <div className="mm-mapbox">
            <PhotoMap
              pins={mapPins}
              selectedPinId={selectedKey}
              zoomOnSelect
              onPinClick={(p, near) => {
                nearById.current[p.id] = near.length > 1 ? near.map((n) => n.id) : []
                setSelectedKey(p.id)
                setNearKeys(nearById.current[p.id])
                setSelectedMemory('')
              }}
              backKey={backKey}
              onHistoryChange={setDepth}
              onRestoreSelection={(id) => {
                setSelectedKey(id)
                setNearKeys(id ? nearById.current[id] ?? [] : [])
                setSelectedMemory('')
              }}
              height="540px"
              resetKey={resetKey}
            />
            {!loading && allPlaces.length === 0 && !error && (
              <div className="mm-empty">
                <h3>아직 장소가 있는 추억이 없어요</h3>
                <p>
                  그룹 친구가 사진 기능에서 장소를 지정해 남긴 추억이 여기에
                  모여요.
                </p>
              </div>
            )}
          </div>
          <div className="mm-legend">
            <span>
              장소 {visible.length}곳 · 추억 {memoryCount}개
            </span>
            <span>
              사진을 누르면 그 장소의 추억이 열려요 · 숫자는 사진 장수예요
            </span>
          </div>
        </div>

        <aside className="mm-side">
          {place && memory ? (
            <>
              <section className="card" data-testid="memory-card">
                <span className="chip mm-place-chip">선택한 장소 · {place.name}</span>
                <button
                  type="button"
                  className="mm-photo mm-photo-link"
                  style={{ border: 0, background: 'none', padding: 0, width: '100%', cursor: 'zoom-in' }}
                  onClick={() => setViewerAt(0)}
                  aria-label={`${groupLabel(memory)} 사진 크게 보기`}
                >
                  <PhotoCollage group={memory} alt={groupLabel(memory)} />
                </button>
                <h2 className="mm-title">{groupLabel(memory)}</h2>
                <p className="meta">
                  {formatDate(memory.created_at)} · 사진 {memory.photos.length}
                  장
                </p>
                {memory.memo?.trim() && (
                  <p className="mm-memo">{memory.memo.trim()}</p>
                )}
                <div className="mm-by">
                  <span className="avatar sm">
                    {(memory.uploader ?? '?').slice(0, 1)}
                  </span>
                  <span>{memory.uploader ?? '알 수 없음'}이(가) 남긴 추억</span>
                </div>
                <details style={{ marginTop: 16 }}>
                  <summary>이 추억의 사진 모두 보기</summary>
                  {memory.photos.map((photo, i) =>
                    photo.signed_url ? (
                      <button
                        key={photo.id}
                        type="button"
                        className="mm-photo-link"
                        style={{ border: 0, background: 'none', padding: 0, width: '100%', cursor: 'zoom-in' }}
                        onClick={() => setViewerAt(i)}
                        aria-label="이 사진 크게 보기"
                      >
                        {/* eslint-disable-next-line @next/next/no-img-element */}
                        <img
                          src={photo.signed_url}
                          alt={photo.caption || groupLabel(memory)}
                          style={{
                            width: '100%',
                            borderRadius: 12,
                            marginTop: 12,
                          }}
                        />
                      </button>
                    ) : (
                      <p key={photo.id} className="muted">
                        이 사진의 임시 주소를 불러오지 못했어요.
                      </p>
                    ),
                  )}
                </details>
                <Link
                  className="btn"
                  style={{ marginTop: 14 }}
                  href={`${photoBase}/${memory.photos[0].id}`}
                >
                  사진 자세히 보기
                </Link>
              </section>

              {others.length > 0 && (
                <section className="card">
                  <h2 className="card-title">이 장소의 다른 추억</h2>
                  <div className="mm-others">
                    {others.map((m) => (
                      <div className="mm-other" key={m.key}>
                        <strong>{groupLabel(m)}</strong>
                        <span className="meta">
                          {formatDate(m.created_at)} · 사진 {m.photos.length}장
                        </span>
                        <button
                          type="button"
                          className="link-arrow"
                          style={{
                            border: 0,
                            background: 'none',
                            padding: 0,
                            cursor: 'pointer',
                          }}
                          onClick={() => setSelectedMemory(m.key)}
                        >
                          함께 모아보기 →
                        </button>
                        {' · '}
                        <Link
                          className="link-arrow"
                          href={`${photoBase}/${m.photos[0].id}`}
                        >
                          사진 자세히 보기
                        </Link>
                      </div>
                    ))}
                  </div>
                </section>
              )}
            </>
          ) : (
            <section className="card">
              <h2 className="card-title" style={{ marginBottom: 6 }}>
                장소를 눌러 보세요
              </h2>
              <p className="muted">
                지도에서 마커를 누르면 그곳에서 남긴 사진과 기록이 여기에
                나타나요.
              </p>
              {loading && (
                <p className="meta" style={{ marginTop: 10 }}>
                  추억을 불러오는 중이에요.
                </p>
              )}
            </section>
          )}
        </aside>
        {memory && viewerAt !== null && (
          <PhotoLightbox
            photos={memory.photos.map((ph) => ({ id: ph.id, url: ph.signed_url ?? null, href: `${photoBase}/${ph.id}` }))}
            index={viewerAt}
            onIndex={setViewerAt}
            onClose={() => setViewerAt(null)}
          />
        )}
      </div>

      <section className="card mint mm-notice">
        <svg
          width="22"
          height="22"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.8"
          strokeLinecap="round"
          strokeLinejoin="round"
          aria-hidden
        >
          <path d="M12 21s-7-6.2-7-11a7 7 0 0 1 14 0c0 4.8-7 11-7 11z" />
          <circle cx="12" cy="10" r="2.5" />
        </svg>
        <div>
          <strong>추억의 장소는 그룹 친구들만 볼 수 있어요.</strong>
          <span className="muted">
            장소 정보가 없는 기록은 지도에 표시되지 않아요. 사진 올리기나 사진
            상세에서 장소를 추가해 주세요.
          </span>
        </div>
      </section>
    </>
  )
}

/**
 * 추억 화면에 작게 보여 주는 추억지도.
 * 누르면 큰 추억지도(/map?view=memory)로 가서 그 장소의 추억을 보여 준다.
 */
export function MemoryMapPreview({
  groupId,
  height = '320px',
  withList = false,
}: {
  groupId: string
  height?: string
  /** true 면 지도 옆에 다녀온 장소 목록을 붙여 보여 준다 (PC 추억 화면용) */
  withList?: boolean
}) {
  const [selectedId, setSelectedId] = useState('')
  const [depth, setDepth] = useState(0) // 지도 확대 기록 개수
  const [backKey, setBackKey] = useState(0)
  const [resetKey, setResetKey] = useState(0)
  const [photos, setPhotos] = useState<Photo[] | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    let cancelled = false
    api<{ photos: Photo[] }>(`/memory/groups/${groupId}/photos`)
      .then((payload) => !cancelled && setPhotos(payload.photos))
      .catch((e) => {
        if (cancelled) return
        setError(e instanceof ApiError ? e.message : '추억지도를 불러오지 못했어요.')
        setPhotos([])
      })
    return () => {
      cancelled = true
    }
  }, [groupId])

  const places = useMemo(() => buildPlaces(photos ?? []), [photos])
  const pins: PhotoPin[] = useMemo(
    () =>
      places.map((pl) => {
        const cover = pl.memories.flatMap((m) => m.photos).find((p) => p.signed_url) ?? null
        return {
          id: pl.key,
          name: pl.name,
          latitude: pl.lat,
          longitude: pl.lng,
          count: pl.memories.reduce((n, m) => n + m.photos.length, 0),
          time: Date.parse(pl.memories[0].created_at) || 0,
          thumb: cover?.signed_url ?? null,
        }
      }),
    [places],
  )

  if (photos === null) return <div className="mh-skel" style={{ height }} aria-busy="true" />
  if (error) return <p className="muted">{error}</p>
  if (places.length === 0)
    return (
      <div className="mh-empty" style={{ minHeight: height }}>
        <strong>아직 장소가 있는 추억이 없어요</strong>
        <span>사진을 올릴 때 장소를 정하면 여기 지도에 모여요.</span>
      </div>
    )
  const selectedPlace = places.find((pl) => pl.key === selectedId) ?? null
  const bigMapHref = (key: string) => {
    const batch = places.find((pl) => pl.key === key)?.memories[0]?.key
    return `/groups/${groupId}/map?view=memory${batch ? `&batch=${encodeURIComponent(batch)}` : ''}`
  }
  const choose = (key: string) => {
    if (key === selectedId) return
    setSelectedId(key)
  }
  const goBack = () => setBackKey((k) => k + 1)
  const showAll = () => {
    setDepth(0)
    setSelectedId('')
    setResetKey((k) => k + 1)
  }
  return (
    <div
      className={withList ? 'mm-mapbox mm-split' : 'mm-mapbox'}
      style={{ ['--mm-h' as string]: height }}
    >
      <div className="mm-mapcol">
        <PhotoMap
          pins={pins}
          height={height}
          koreaOnly
          zoomOnSelect
          selectedPinId={selectedId || undefined}
          resetKey={resetKey}
          onPinClick={(pin) => choose(String(pin.id))}
          backKey={backKey}
          onHistoryChange={setDepth}
          onRestoreSelection={(id) => setSelectedId(id)}
        />
        {(depth > 0 || selectedPlace) && (
          <div className="mm-zoombar">
            {depth > 0 && <button type="button" onClick={goBack}>← 이전</button>}
            <button type="button" onClick={showAll}>전체</button>
            {selectedPlace && (
              <Link href={bigMapHref(selectedPlace.key)}>이 장소 추억 보기 →</Link>
            )}
          </div>
        )}
      </div>
      {withList && (
        <aside className="mm-plist" aria-label="다녀온 곳 목록">
          <h3>
            다녀온 곳 <span>{places.length}곳</span>
          </h3>
          <ul>
            {pins.map((pin) => {
              const place = places.find((pl) => pl.key === pin.id)
              return (
                <li key={pin.id}>
                  <button
                    type="button"
                    className={pin.id === selectedId ? 'on' : undefined}
                    onClick={() => choose(String(pin.id))}
                  >
                    <span
                      className="mm-plist-thumb"
                      style={pin.thumb ? { backgroundImage: `url("${pin.thumb}")` } : undefined}
                    />
                    <span className="mm-plist-text">
                      <strong>{pin.name}</strong>
                      <small>
                        {regionOf(place?.address ?? null)} · 사진 {pin.count}장
                      </small>
                    </span>
                  </button>
                </li>
              )
            })}
          </ul>
        </aside>
      )}
    </div>
  )
}
