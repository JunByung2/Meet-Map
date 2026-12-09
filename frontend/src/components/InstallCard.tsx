'use client'

import { useEffect, useState } from 'react'
import { QRCodeSVG } from 'qrcode.react'
import css from './installCard.module.css'

// 앱처럼 설치하기 안내 카드
// - PC: 폰 카메라로 찍는 QR 카드 (QR은 "사이트를 폰에서 여는" 역할만 해요)
// - 안드로이드: "설치하기" 버튼 → 브라우저 설치 창
// - 아이폰: "설치하기" 버튼 → 홈 화면에 추가 3단계 안내
// - 카카오톡/인스타 같은 앱 안 브라우저: 기본 브라우저로 열기 안내
// - 이미 앱으로 열었으면(설치됨) 아무것도 안 보여요

type Mode = 'hidden' | 'desktop' | 'android' | 'ios'

type InstallEvent = Event & {
  prompt: () => Promise<void>
  userChoice: Promise<{ outcome: 'accepted' | 'dismissed' }>
}

const DISMISS_KEY = 'moyeorak-install-dismissed'

function detect(): { mode: Mode; inApp: boolean } {
  const ua = navigator.userAgent
  const iPadOS = /Macintosh/.test(ua) && navigator.maxTouchPoints > 1
  const ios = /iPhone|iPad|iPod/.test(ua) || iPadOS
  const android = /Android/.test(ua)
  const inApp = /KAKAOTALK|Instagram|FBAN|FBAV|Line\/|NAVER\(inapp|DaumApps|; wv\)/i.test(ua)
  const standalone =
    window.matchMedia('(display-mode: standalone)').matches ||
    (navigator as Navigator & { standalone?: boolean }).standalone === true
  if (standalone) return { mode: 'hidden', inApp }
  if (ios) return { mode: 'ios', inApp }
  if (android) return { mode: 'android', inApp }
  return { mode: 'desktop', inApp }
}

// place: 'top' = 모바일 카드 자리(버튼 위), 'bottom' = PC QR 카드 자리(버튼 아래)
export default function InstallCard({ place }: { place: 'top' | 'bottom' }) {
  const [mode, setMode] = useState<Mode>('hidden')
  const [inApp, setInApp] = useState(false)
  const [url, setUrl] = useState('')
  const [event, setEvent] = useState<InstallEvent | null>(null)
  const [sheet, setSheet] = useState(false)
  const [closed, setClosed] = useState(false)

  /* eslint-disable react-hooks/set-state-in-effect -- 브라우저 정보는 마운트 후에만 알 수 있어요 */
  useEffect(() => {
    const d = detect()
    setMode(d.mode)
    setInApp(d.inApp)
    setUrl(window.location.origin)
    try {
      if (d.mode !== 'desktop' && localStorage.getItem(DISMISS_KEY) === '1') setClosed(true)
    } catch {}

    const onPrompt = (e: Event) => {
      e.preventDefault()
      setEvent(e as InstallEvent)
    }
    const onInstalled = () => setMode('hidden')
    /* eslint-enable react-hooks/set-state-in-effect */
    window.addEventListener('beforeinstallprompt', onPrompt)
    window.addEventListener('appinstalled', onInstalled)
    return () => {
      window.removeEventListener('beforeinstallprompt', onPrompt)
      window.removeEventListener('appinstalled', onInstalled)
    }
  }, [])

  if (mode === 'hidden' || closed) return null
  if ((mode === 'desktop') !== (place === 'bottom')) return null

  if (mode === 'desktop') {
    return (
      <aside className={css.qrCard} aria-label="폰에서 앱처럼 쓰기">
        <div className={css.qrBox}>
          {url && <QRCodeSVG value={url} size={104} level="M" marginSize={0} fgColor="#46302b" bgColor="#ffffff" title="모여락 접속 QR" />}
        </div>
        <div className={css.qrText}>
          <strong>폰에서 앱처럼 쓰기</strong>
          <p>폰 카메라로 QR을 찍으면 폰에서 바로 열려요.</p>
          <p className={css.small}>아이폰은 Safari로 열고, 공유 → 홈 화면에 추가를 눌러 주세요.</p>
        </div>
      </aside>
    )
  }

  const close = () => {
    setClosed(true)
    try {
      localStorage.setItem(DISMISS_KEY, '1')
    } catch {}
  }

  const install = async () => {
    if (mode === 'android' && event && !inApp) {
      try {
        await event.prompt()
        await event.userChoice
      } catch {}
      setEvent(null)
      return
    }
    setSheet(true)
  }

  return (
    <>
      <aside className={css.card} aria-label="앱 설치">
        <div className={css.row}>
          <span className={css.appIcon} aria-hidden="true">
            <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <path d="M12 21s-7-6.2-7-11a7 7 0 0 1 14 0c0 4.8-7 11-7 11z" />
              <circle cx="12" cy="10" r="2.5" />
            </svg>
          </span>
          <p>
            홈 화면에
            <br />
            앱처럼 설치해요
          </p>
          <button type="button" className={css.close} onClick={close} aria-label="닫기">
            ×
          </button>
        </div>
        <button type="button" className="btn block" onClick={install}>
          설치하기
        </button>
      </aside>

      {sheet && (
        <div className={css.scrim} role="presentation" onClick={() => setSheet(false)}>
          <div className={css.sheet} role="dialog" aria-modal="true" aria-label="홈 화면에 추가하는 방법" onClick={(e) => e.stopPropagation()}>
            <h3>홈 화면에 추가하는 방법</h3>
            {inApp ? (
              <ol>
                <li>
                  <b>1</b>
                  <span>지금은 앱 안 브라우저예요. 오른쪽 아래나 위 메뉴(⋯)를 눌러 주세요.</span>
                </li>
                <li>
                  <b>2</b>
                  <span>{mode === 'ios' ? '“Safari로 열기”를 선택해요.' : '“다른 브라우저로 열기”(Chrome)를 선택해요.'}</span>
                </li>
                <li>
                  <b>3</b>
                  <span>열린 뒤 이 화면에서 다시 “설치하기”를 눌러요.</span>
                </li>
              </ol>
            ) : mode === 'ios' ? (
              <ol>
                <li>
                  <b>1</b>
                  <span>
                    Safari 아래의 <span aria-label="공유">공유(□↑)</span> 버튼을 눌러요.
                  </span>
                </li>
                <li>
                  <b>2</b>
                  <span>“홈 화면에 추가”를 골라요. 안 보이면 목록을 위로 올려 보세요.</span>
                </li>
                <li>
                  <b>3</b>
                  <span>오른쪽 위 “추가”를 누르면 끝!</span>
                </li>
              </ol>
            ) : (
              <ol>
                <li>
                  <b>1</b>
                  <span>브라우저 오른쪽 위 메뉴(⋮)를 눌러요.</span>
                </li>
                <li>
                  <b>2</b>
                  <span>“앱 설치” 또는 “홈 화면에 추가”를 골라요.</span>
                </li>
                <li>
                  <b>3</b>
                  <span>“설치”를 누르면 끝!</span>
                </li>
              </ol>
            )}
            {mode === 'ios' && !inApp && <p className={css.note}>아이폰은 Safari에서만 설치할 수 있어요.</p>}
            <button type="button" className="btn block" onClick={() => setSheet(false)}>
              확인
            </button>
          </div>
        </div>
      )}
    </>
  )
}
