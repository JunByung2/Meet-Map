import { Suspense } from 'react'
import RecommendationPage, { RecommendationEntryState } from '@/features/recommendation/RecommendationPage'
import layout from '@/features/recommendation/recommendation.module.css'

export default function Page() {
  return (
    <main className={layout.routeMain}>
      <Suspense fallback={<RecommendationEntryState />}><RecommendationPage /></Suspense>
    </main>
  )
}
