import { useCallback, useEffect, useRef, useState } from 'react'
import { authApi, refreshAccessToken } from './api/client'
import AuthView from './components/AuthView'
import CollectionView from './components/CollectionView'
import StatsView from './components/StatsView'
import UploadAnalyzeView from './components/UploadAnalyzeView'
import type { UserMe } from './types/api'

export default function App() {
  const [user, setUser] = useState<UserMe | null>(null)
  const [initializing, setInitializing] = useState(true)
  const [tab, setTab] = useState<'collection' | 'upload' | 'stats'>('collection')
  const [collectionRefreshSignal, setCollectionRefreshSignal] = useState(0)
  const [toast, setToast] = useState<string | null>(null)
  const toastTimerRef = useRef<number | null>(null)

  const showToast = useCallback((message: string) => {
    setToast(message)
    if (toastTimerRef.current) window.clearTimeout(toastTimerRef.current)
    toastTimerRef.current = window.setTimeout(() => {
      setToast(null)
      toastTimerRef.current = null
    }, 2800)
  }, [])

  const loadMe = useCallback(async () => {
    const me = await authApi.me()
    setUser(me)
  }, [])

  useEffect(() => {
    let active = true
    ;(async () => {
      try {
        const refreshed = await refreshAccessToken()
        if (refreshed && active) {
          const me = await authApi.me()
          if (active) setUser(me)
        }
      } catch {
        if (active) setUser(null)
      } finally {
        if (active) setInitializing(false)
      }
    })()
    return () => {
      active = false
    }
  }, [])

  async function handleLogout() {
    await authApi.logout()
    sessionStorage.removeItem('gem_active_analysis_job_id')
    setUser(null)
  }

  if (initializing) {
    return (
      <main className="container">
        <p className="muted" style={{ textAlign: 'center', marginTop: 80 }}>
          세션 확인 중...
        </p>
      </main>
    )
  }

  if (!user) {
    return (
      <main className="container">
        <AuthView onAuthenticated={loadMe} />
      </main>
    )
  }

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="topbar-inner">
          <div className="brand">GEM</div>
          <nav className="nav-tabs">
            <button
              type="button"
              className={`btn ${tab === 'collection' ? 'btn-active' : ''}`}
              onClick={() => setTab('collection')}
            >
              내 컬렉션
            </button>
            <button
              type="button"
              className={`btn ${tab === 'upload' ? 'btn-active' : ''}`}
              onClick={() => setTab('upload')}
            >
              + 굿즈 등록
            </button>
            <button
              type="button"
              className={`btn ${tab === 'stats' ? 'btn-active' : ''}`}
              onClick={() => setTab('stats')}
            >
              분석 통계
            </button>
          </nav>
          <div className="user-meta">
            <span>{user.nickname || user.username}</span>
            {user.quota && (
              <span>
                ({user.quota.daily_remaining}/{user.quota.daily_limit})
              </span>
            )}
            <button type="button" className="btn" onClick={() => void handleLogout()}>
              로그아웃
            </button>
          </div>
        </div>
      </header>

      <main className="container">
        {tab === 'upload' && (
          <UploadAnalyzeView
            quota={user.quota}
            onRefreshMe={loadMe}
            onToast={showToast}
            onSavedToCollection={() => {
              setCollectionRefreshSignal((n) => n + 1)
              setTab('collection')
            }}
          />
        )}
        {tab === 'collection' && (
          <CollectionView
            refreshSignal={collectionRefreshSignal}
            onGoUpload={() => setTab('upload')}
            onToast={showToast}
          />
        )}
        {tab === 'stats' && <StatsView />}
      </main>

      {toast && (
        <div className="toast" role="status" aria-live="polite">
          {toast}
        </div>
      )}
    </div>
  )
}
