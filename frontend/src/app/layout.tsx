import type { Metadata, Viewport } from 'next'
import { Noto_Sans_KR, Do_Hyeon } from 'next/font/google'
import './globals.css'
import ScrollTopOnRoute from '@/components/ScrollTopOnRoute'
import RegisterServiceWorker from '@/components/RegisterServiceWorker'

const notoSansKr = Noto_Sans_KR({
  subsets: ['latin'],
  weight: ['400', '500', '700'],
  display: 'swap',
  variable: '--font-noto',
})

// 제목에 쓰는 글꼴
const doHyeon = Do_Hyeon({
  subsets: ['latin'],
  weight: '400',
  display: 'swap',
  variable: '--font-dohyeon',
})

export const metadata: Metadata = {
  title: '모여락',
  description: '친구들과 함께하는 약속과 기록',
  applicationName: '모여락',
  // 아이폰 홈 화면에 추가했을 때의 아이콘과 앱 모양
  icons: { apple: '/apple-touch-icon.png' },
  appleWebApp: { capable: true, title: '모여락', statusBarStyle: 'black-translucent' },
}

// 폰 상단 바 색 (앱처럼 보이게)
export const viewport: Viewport = {
  themeColor: '#46302b',
  viewportFit: 'cover',
}

export default function RootLayout({
  children,
}: {
  children: React.ReactNode
}) {
  return (
    <html lang="ko" className={`${notoSansKr.variable} ${doHyeon.variable}`} suppressHydrationWarning>
      <head>
        {/* 앱(홈 화면)으로 열었거나 로그인했던 기기면, 로그인 확인이 끝날 때까지 안내 첫 화면을 숨겨서 그룹홈으로 바로 가게 해요 */}
        <script
          dangerouslySetInnerHTML={{
            __html:
              "try{if(location.pathname==='/'&&(matchMedia('(display-mode: standalone)').matches||navigator.standalone===true||localStorage.getItem('moyeorak-authed')==='1'))document.documentElement.setAttribute('data-hold','1')}catch(e){}",
          }}
        />
      </head>
      <body>
        <RegisterServiceWorker />
        <ScrollTopOnRoute />
        {children}
      </body>
    </html>
  )
}
