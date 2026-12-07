'use client'

import { useEffect, useRef, useState } from 'react'
import { loadKakao } from './kakao'

import './maps.css'
import { Cluster, clusterPins, PinLike } from './cluster'

// =========================================
// 사진 추억지도 (아이폰 사진 앱의 지도처럼)
//  - 장소마다 "대표 사진 썸네일 + 사진 장수" 말풍선을 지도에 올려요.
//  - 가까운 장소는 하나로 묶이고(장수는 합계), 확대하면 풀려요.
//  - 말풍선을 누르면 그 장소(묶음이면 그 지역으로 확대)로 이동해요.
// 기존 BaseKakaoMap(핀 마커)은 그대로 두고, 추억지도에서만 이 컴포넌트를 써요.
// =========================================

export interface PhotoPin extends PinLike {
  name: string
  /** 대표 사진 주소 (없으면 사진 아이콘 자리표시) */
  thumb: string | null
  /** 그룹 색 (전체 추억 화면에서 어느 그룹 사진인지 구분할 때만 써요) */
  color?: string
  /** 같은 장소에 여러 그룹 사진이 있을 때: 그룹 색 여러 개 (테두리를 나눠 칠해요) */
  colors?: string[]
}

/** 이 거리(px)보다 가까우면 한 묶음으로 보여줘요 (썸네일 크기 68px 기준) */
const CLUSTER_PX = 76
/** 두 장소가 이만큼(도) 이내로 붙어 있으면 더 확대해도 안 풀리니, 확대 대신 바로 선택해요 */
const SAME_SPOT_DEG = 0.0004

/** 남한 전체(제주 포함)가 한 화면에 꽉 차게 맞춘다 */
// eslint-disable-next-line @typescript-eslint/no-explicit-any
function fitSouthKorea(map: any) {
  const kakao = window.kakao
  const bounds = new kakao.maps.LatLngBounds(
    new kakao.maps.LatLng(33.0, 126.0),
    new kakao.maps.LatLng(38.7, 129.8),
  )
  map.setBounds(bounds, 0, 0, 0, 0)
}

interface PhotoMapProps {
  pins: PhotoPin[]
  selectedPinId?: string
  /** 두 번째 인자: 붙어 있어서 한 말풍선으로 묶인 장소들 (한 곳뿐이면 자기 자신 하나) */
  onPinClick?: (pin: PhotoPin, near: PhotoPin[]) => void
  height?: string
  /** 이 숫자가 바뀌면 모든 장소가 보이는 처음 화면으로 되돌려요 ("전체 지도로" 버튼용) */
  resetKey?: number
  /** true 면 장소 위치와 상관없이 처음 화면을 남한 전체로 고정해요 (추억 화면 미리보기용) */
  koreaOnly?: boolean
  /** true 면 장소를 선택할 때 그 장소로 바짝 확대해요 (추억 화면 미리보기용) */
  zoomOnSelect?: boolean
  /** 확대/이동 기록 개수가 바뀔 때 알려줘요 (0 이면 "← 이전" 버튼을 숨기면 돼요) */
  onHistoryChange?: (depth: number) => void
  /** 이 숫자가 바뀔 때마다 지도를 한 단계 전 화면으로 되돌려요 ("← 이전" 버튼용) */
  backKey?: number
  /** 한 단계 되돌리면서 선택된 장소도 달라져야 할 때 (빈 문자열 = 선택 없음) */
  onRestoreSelection?: (id: string) => void
}

export default function PhotoMap({
  pins,
  selectedPinId,
  onPinClick,
  height = '540px',
  resetKey = 0,
  koreaOnly = false,
  zoomOnSelect = false,
  onHistoryChange,
  backKey = 0,
  onRestoreSelection,
}: PhotoMapProps) {
  const mapContainer = useRef<HTMLDivElement>(null)
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const mapInstance = useRef<any>(null)
  // 화면에 올라가 있는 말풍선들 (묶음 key + 상태 → overlay). 바뀌지 않은 건 그대로 둬서 깜빡이지 않아요
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const overlays = useRef<Map<string, any>>(new Map())
  const pinsRef = useRef<PhotoPin[]>(pins)
  const selectedRef = useRef<string | undefined>(selectedPinId)
  const onPinClickRef = useRef(onPinClick)
  const lastFitKey = useRef('')
  const renderRef = useRef<() => void>(() => {})
  const [mapReady, setMapReady] = useState(false)
  const [error, setError] = useState('')
  // 확대하기 직전 화면을 쌓아 두고 "← 이전" 때 한 단계씩 꺼내요
  const viewsRef = useRef<{ lat: number; lng: number; level: number; sel: string }[]>([])
  const restoringRef = useRef(false)
  const onHistoryRef = useRef(onHistoryChange)
  const onRestoreRef = useRef(onRestoreSelection)

  useEffect(() => {
    onPinClickRef.current = onPinClick
    onHistoryRef.current = onHistoryChange
    onRestoreRef.current = onRestoreSelection
  }, [onPinClick, onHistoryChange, onRestoreSelection])

  /** 지금 화면(과 선택)을 기록에 저장 */
  const pushView = () => {
    const map = mapInstance.current
    if (!map) return
    const c = map.getCenter()
    viewsRef.current.push({
      lat: c.getLat(),
      lng: c.getLng(),
      level: map.getLevel(),
      sel: selectedRef.current ?? '',
    })
    onHistoryRef.current?.(viewsRef.current.length)
  }
  const pushViewRef = useRef(pushView)
  useEffect(() => {
    pushViewRef.current = pushView
  })

  // 1) 지도 만들기 + 확대/이동이 끝날 때마다 묶음 다시 계산
  useEffect(() => {
    let cancelled = false
    let cleanup: (() => void) | undefined
    loadKakao()
      .then((kakao) => {
        if (cancelled || !mapContainer.current) return
        const map = new kakao.maps.Map(mapContainer.current, {
          center: new kakao.maps.LatLng(37.5665, 126.978), // 기본: 서울시청 (종은 기본값)
          level: 7,
        })
        mapInstance.current = map
        const onIdle = () => renderRef.current()
        kakao.maps.event.addListener(map, 'idle', onIdle)
        cleanup = () => {
          kakao.maps.event.removeListener(map, 'idle', onIdle)
          overlays.current.forEach((o) => o.setMap(null))
          overlays.current = new Map()
        }
        setMapReady(true)
        setError('')
      })
      .catch((e: Error) => {
        if (!cancelled) setError(e.message)
      })
    return () => {
      cancelled = true
      cleanup?.()
    }
  }, [])

  // 2) 지금 화면(확대 단계)에서 묶음을 계산해 말풍선을 올리기
  useEffect(() => {
    renderRef.current = () => {
      const map = mapInstance.current
      if (!map) return
      const kakao = window.kakao
      const projection = map.getProjection()
      const project = (lat: number, lng: number) => {
        const p = projection.containerPointFromCoords(
          new kakao.maps.LatLng(lat, lng),
        )
        return { x: p.x as number, y: p.y as number }
      }
      const selectedId = selectedRef.current
      const clusters = clusterPins(pinsRef.current, project, CLUSTER_PX)

      const next = new Map<string, unknown>()
      for (const c of clusters) {
        const selected =
          selectedId != null && c.members.some((m) => m.id === selectedId)
        const sig = `${c.key}#${selected ? 1 : 0}#${c.count}#${c.cover.thumb ?? ''}`
        const kept = overlays.current.get(sig)
        if (kept) {
          next.set(sig, kept)
          overlays.current.delete(sig)
          continue
        }
        const overlay = new kakao.maps.CustomOverlay({
          map,
          position: new kakao.maps.LatLng(c.latitude, c.longitude),
          content: buildPin(c, selected, () => handleClick(c)),
          xAnchor: 0.5,
          yAnchor: 1, // 말풍선 꼬리 끝이 실제 좌표에 오도록
          zIndex: selected ? 30 : 10,
          clickable: true,
        })
        next.set(sig, overlay)
      }
      // 이번에 쓰이지 않은 이전 말풍선은 지도에서 내려요
      overlays.current.forEach((o) => o.setMap(null))
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      overlays.current = next as Map<string, any>
    }

    function handleClick(c: Cluster<PhotoPin>) {
      const map = mapInstance.current
      if (!map) return
      if (c.members.length === 1) {
        onPinClickRef.current?.(c.members[0], c.members)
        return
      }
      // 여러 장소 묶음: 그 장소들이 모두 보이게 확대. 더 확대해도 안 풀릴 만큼 붙어 있으면 대표 장소를 바로 선택
      const lats = c.members.map((m) => m.latitude)
      const lngs = c.members.map((m) => m.longitude)
      const tiny =
        Math.max(...lats) - Math.min(...lats) < SAME_SPOT_DEG &&
        Math.max(...lngs) - Math.min(...lngs) < SAME_SPOT_DEG
      if (tiny || map.getLevel() <= 2) {
        onPinClickRef.current?.(c.cover, c.members)
        return
      }
      const kakao = window.kakao
      const bounds = new kakao.maps.LatLngBounds()
      c.members.forEach((m) =>
        bounds.extend(new kakao.maps.LatLng(m.latitude, m.longitude)),
      )
      pushViewRef.current()
      map.setBounds(bounds, 110, 110, 110, 110)
    }
  }, [])

  // 3) 장소 목록이 바뀌면: 전체가 보이게 맞추고 다시 그리기
  useEffect(() => {
    pinsRef.current = pins
    const map = mapInstance.current
    if (!mapReady || !map) return
    const kakao = window.kakao

    const fitKey = pins
      .map((p) => `${p.id}:${p.latitude}:${p.longitude}`)
      .join('|')
    if (fitKey !== lastFitKey.current) {
      lastFitKey.current = fitKey
      if (koreaOnly) {
        fitSouthKorea(map)
      } else if (pins.length > 0) {
        const bounds = new kakao.maps.LatLngBounds()
        pins.forEach((p) =>
          bounds.extend(new kakao.maps.LatLng(p.latitude, p.longitude)),
        )
        map.setBounds(bounds, 110, 90, 70, 90)
        if (pins.length === 1) map.setLevel(4)
      }
    }
    renderRef.current()
  }, [pins, mapReady, koreaOnly])

  // 4) 선택이 바뀌면: 강조 표시 + 부드럽게 이동
  useEffect(() => {
    const prevSel = selectedRef.current
    selectedRef.current = selectedPinId
    const map = mapInstance.current
    if (!mapReady || !map) return
    renderRef.current()
    // "← 이전" 으로 되돌린 거라면 화면은 이미 맞춰져 있으니 다시 확대하지 않아요
    if (restoringRef.current) {
      restoringRef.current = false
      return
    }
    const target = pinsRef.current.find((p) => p.id === selectedPinId)
    if (!target) return
    const at = new window.kakao.maps.LatLng(target.latitude, target.longitude)
    if (zoomOnSelect) {
      // 이미 같은 확대 단계에서 사진만 바꿔 누른 거면 기록에 남기지 않아요 (큰 단계 기준으로만 "이전")
      if (map.getLevel() !== 3) {
        selectedRef.current = prevSel
        pushViewRef.current()
        selectedRef.current = selectedPinId
      }
      map.setLevel(3)
      map.setCenter(at)
      renderRef.current()
    } else {
      map.panTo(at)
    }
  }, [selectedPinId, mapReady, zoomOnSelect])

  // 5) "전체 지도로" 요청: 모든 장소가 보이게 다시 맞춘다
  useEffect(() => {
    const map = mapInstance.current
    if (!resetKey || !mapReady || !map || pinsRef.current.length === 0) return
    viewsRef.current = []
    onHistoryRef.current?.(0)
    if (koreaOnly) {
      fitSouthKorea(map)
      return
    }
    const kakao = window.kakao
    const bounds = new kakao.maps.LatLngBounds()
    pinsRef.current.forEach((p) =>
      bounds.extend(new kakao.maps.LatLng(p.latitude, p.longitude)),
    )
    map.setBounds(bounds, 110, 90, 70, 90)
    if (pinsRef.current.length === 1) map.setLevel(4)
  }, [resetKey, mapReady, koreaOnly])

  // 6) "← 이전": 한 단계 전 화면(과 선택)으로
  useEffect(() => {
    const map = mapInstance.current
    if (!backKey || !mapReady || !map) return
    const v = viewsRef.current.pop()
    if (!v) return
    onHistoryRef.current?.(viewsRef.current.length)
    map.setLevel(v.level)
    map.setCenter(new window.kakao.maps.LatLng(v.lat, v.lng))
    if (v.sel !== (selectedRef.current ?? '')) {
      restoringRef.current = true
      onRestoreRef.current?.(v.sel)
    }
    renderRef.current()
  }, [backKey, mapReady])

  return (
    <div className="km-wrap">
      {error && <p className="km-error">{error}</p>}
      <div ref={mapContainer} style={{ height }} className="km-map" />
    </div>
  )
}

/** 말풍선 한 개 만들기 (사용자 글자는 textContent 로만 넣어서 안전해요) */
function buildPin(
  c: Cluster<PhotoPin>,
  selected: boolean,
  onClick: () => void,
) {
  const multi = c.members.length > 1
  const el = document.createElement('button')
  el.type = 'button'
  el.className = ['pm-pin', selected ? 'selected' : '', multi ? 'multi' : '']
    .filter(Boolean)
    .join(' ')
  const label = multi
    ? `장소 ${c.members.length}곳 · 사진 ${c.count}장`
    : `${c.cover.name} · 사진 ${c.count}장`
  el.setAttribute('aria-label', label)
  el.title = label

  if (selected && !multi) {
    const name = document.createElement('span')
    name.className = 'pm-name'
    name.textContent = c.cover.name
    el.appendChild(name)
  }

  const frame = document.createElement('span')
  frame.className = 'pm-frame'
  const cols = c.cover.colors
  if (!multi && cols && cols.length > 1) {
    const step = 360 / cols.length
    frame.style.borderColor = 'transparent'
    frame.style.backgroundOrigin = 'border-box'
    frame.style.backgroundImage = `conic-gradient(${cols.map((k, i) => `${k} ${i * step}deg ${(i + 1) * step}deg`).join(', ')})`
  } else if (!multi && c.cover.color) {
    frame.style.borderColor = c.cover.color
    frame.style.boxShadow = `0 0 0 2px ${c.cover.color}55, 0 3px 12px rgba(33, 60, 64, 0.3)`
  }
  if (c.cover.thumb) {
    const img = document.createElement('img')
    img.className = 'pm-img'
    img.alt = ''
    img.draggable = false
    img.src = c.cover.thumb
    img.onerror = () => {
      img.remove()
      frame.classList.add('noimg')
    }
    frame.appendChild(img)
  } else {
    frame.classList.add('noimg')
  }
  if (c.count > 1) {
    const badge = document.createElement('span')
    badge.className = 'pm-count'
    badge.textContent = String(c.count)
    frame.appendChild(badge)
  }
  el.appendChild(frame)

  const tail = document.createElement('span')
  tail.className = 'pm-tail'
  if (!multi && c.cover.color) tail.style.borderTopColor = c.cover.color
  if (!multi && cols && cols.length > 1) tail.style.borderTopColor = cols[0]
  el.appendChild(tail)

  el.addEventListener('click', (e) => {
    e.stopPropagation()
    onClick()
  })
  return el
}
