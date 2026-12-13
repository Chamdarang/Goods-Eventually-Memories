import { useCallback, useEffect, useRef, useState } from 'react'
import { UNAUTHORIZED_EVENT, analysesApi, authApi, refreshAccessToken } from './api/client'
import AccountModal from './components/AccountModal'
import AuthView from './components/AuthView'
import CollectionView from './components/CollectionView'
import StatsView from './components/StatsView'
import UploadAnalyzeView from './components/UploadAnalyzeView'
import type { UserMe } from './types/api'

type AppTab = 'collection' | 'upload' | 'stats'

function readTabFromUrl(): AppTab {
  const param = new URLSearchParams(window.location.search).get('tab')
  if (param === 'upload' || param === 'stats' || param === 'collection') {
    return param
  }
  return 'collection'
}

export default function App() {
  const [user, setUser] = useState<UserMe | null>(null)
  const [initializing, setInitializing] = useState(true)
  const [tab, setTabState] = useState<AppTab>(() => readTabFromUrl())
  const [collectionRefreshSignal, setCollectionRefreshSignal] = useState(0)
  const [pendingCount, setPendingCount] = useState(0)
  const [accountOpen, setAccountOpen] = useState(false)
  const [toast, setToast] = useState<string | null>(null)
  const toastTimerRef = useRef<number | null>(null)

  const setTab = useCallback((nextTab: AppTab) => {
    setTabState(nextTab)
    const params = new URLSearchParams(window.location.search)
    if (nextTab === 'collection') {
      params.delete('tab')
    } else {
      params.set('tab', nextTab)
      params.delete('category')
      params.delete('tag')
      params.delete('q')
      params.delete('favorite')
      params.delete('sort')
      params.delete('page')
    }
    const qs = params.toString()
    const nextUrl = `${window.location.pathname}${qs ? `?${qs}` : ''}`
    if (nextUrl !== `${window.location.pathname}${window.location.search}`) {
      window.history.pushState(null, '', nextUrl)
    }
  }, [])

  useEffect(() => {
    const onPopState = () => {
      setTabState(readTabFromUrl())
    }
    window.addEventListener('popstate', onPopState)
    return () => window.removeEventListener('popstate', onPopState)
  }, [])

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
    analysesApi
      .pending()
      .then((res) => setPendingCount(res.items.length))
      .catch(() => {})
  }, [])

  useEffect(() => {
    let active = true
    ;(async () => {
      try {
        const refreshed = await refreshAccessToken()
        if (refreshed && active) {
          const me = await authApi.me()
          if (active) {
            setUser(me)
            analysesApi
              .pending()
              .then((res) => {
                if (active) setPendingCount(res.items.length)
              })
              .catch(() => {})
          }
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

  useEffect(() => {
    const onUnauthorized = () => {
      sessionStorage.removeItem('gem_active_analysis_job_id')
      setAccountOpen(false)
      setPendingCount(0)
      setUser((prev) => {
        if (prev) {
          showToast('세션이 만료되었습니다. 다시 로그인해 주세요.')
        }
        return null
      })
    }
    window.addEventListener(UNAUTHORIZED_EVENT, onUnauthorized)
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, onUnauthorized)
  }, [showToast])

  async function handleLogout() {
    await authApi.logout()
    sessionStorage.removeItem('gem_active_analysis_job_id')
    setPendingCount(0)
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
              {pendingCount > 0 && <span className="nav-badge">{pendingCount}</span>}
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
            <button
              type="button"
              className="btn btn-ghost"
              style={{ padding: '4px 8px', color: 'var(--text)' }}
              onClick={() => setAccountOpen(true)}
              title="계정 설정"
            >
              {user.nickname || user.username}
            </button>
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
        <div style={{ display: tab === 'upload' ? 'block' : 'none' }}>
          <UploadAnalyzeView
            isActive={tab === 'upload'}
            quota={user.quota}
            onRefreshMe={loadMe}
            onPendingCountChange={setPendingCount}
            onToast={showToast}
            onSavedToCollection={(goToCollection) => {
              setCollectionRefreshSignal((n) => n + 1)
              if (goToCollection) setTab('collection')
            }}
          />
        </div>
        {tab === 'collection' && (
          <CollectionView
            refreshSignal={collectionRefreshSignal}
            onGoUpload={() => setTab('upload')}
            onToast={showToast}
          />
        )}
        {tab === 'stats' && <StatsView />}
      </main>

      {accountOpen && (
        <AccountModal
          user={user}
          onClose={() => setAccountOpen(false)}
          onUpdatedUser={(next) => setUser(next)}
          onAccountDeleted={() => {
            sessionStorage.removeItem('gem_active_analysis_job_id')
            setAccountOpen(false)
            setPendingCount(0)
            setUser(null)
          }}
          onToast={showToast}
        />
      )}

      {toast && (
        <div className="toast" role="status" aria-live="polite">
          {toast}
        </div>
      )}
    </div>
  )
}
