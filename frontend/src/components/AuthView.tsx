import { useState, type FormEvent } from 'react'
import { ApiRequestError, authApi } from '../api/client'

interface AuthViewProps {
  onAuthenticated: () => Promise<void>
}

export default function AuthView({ onAuthenticated }: AuthViewProps) {
  const [mode, setMode] = useState<'login' | 'signup'>('login')
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [nickname, setNickname] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  async function handleSubmit(e: FormEvent) {
    e.preventDefault()
    setError(null)
    setNotice(null)
    setSubmitting(true)
    try {
      if (mode === 'signup') {
        await authApi.signup(username.trim(), password, nickname.trim() || undefined)
        await authApi.login(username.trim(), password)
      } else {
        await authApi.login(username.trim(), password)
      }
      await onAuthenticated()
    } catch (err) {
      if (err instanceof ApiRequestError) {
        if (err.status === 429 && err.retryAfterSeconds) {
          setError(`${err.message} (${err.retryAfterSeconds}초 후 재시도)`)
        } else {
          setError(err.message)
        }
      } else {
        setError('요청 중 오류가 발생했습니다.')
      }
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="card auth-card">
      <h1 style={{ marginTop: 0, marginBottom: 4 }}>GEM</h1>
      <p className="muted" style={{ marginTop: 0, marginBottom: 20 }}>
        Goods, Eventually Memories — 굿즈 AI 인식·컬렉션
      </p>

      <div className="row" style={{ marginBottom: 18 }}>
        <button
          type="button"
          className={`btn ${mode === 'login' ? 'btn-active' : ''}`}
          style={{ flex: 1 }}
          onClick={() => {
            setMode('login')
            setError(null)
          }}
        >
          로그인
        </button>
        <button
          type="button"
          className={`btn ${mode === 'signup' ? 'btn-active' : ''}`}
          style={{ flex: 1 }}
          onClick={() => {
            setMode('signup')
            setError(null)
          }}
        >
          회원가입
        </button>
      </div>

      {error && <div className="alert alert-error">{error}</div>}
      {notice && <div className="alert alert-info">{notice}</div>}

      {mode === 'signup' && (
        <div className="alert alert-warn">
          이메일을 수집하지 않는 아이디 가입 방식입니다. 비밀번호 분실 시 복구가 어려우니 안전하게 기억해 주세요.
        </div>
      )}

      <form onSubmit={handleSubmit}>
        <div className="field">
          <label htmlFor="auth-username">아이디</label>
          <input
            id="auth-username"
            className="input"
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            placeholder="영문·숫자·_·- (3~50자)"
            required
            minLength={3}
            maxLength={50}
            autoComplete="username"
          />
        </div>

        <div className="field">
          <label htmlFor="auth-password">비밀번호</label>
          <input
            id="auth-password"
            type="password"
            className="input"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            placeholder="8자 이상 입력"
            required
            minLength={8}
            maxLength={128}
            autoComplete={mode === 'signup' ? 'new-password' : 'current-password'}
          />
        </div>

        {mode === 'signup' && (
          <div className="field">
            <label htmlFor="auth-nickname">닉네임 (선택)</label>
            <input
              id="auth-nickname"
              className="input"
              value={nickname}
              onChange={(e) => setNickname(e.target.value)}
              placeholder="표시할 이름"
              maxLength={50}
            />
          </div>
        )}

        <button type="submit" className="btn btn-primary" style={{ width: '100%' }} disabled={submitting}>
          {submitting ? '처리 중...' : mode === 'signup' ? '가입하고 시작하기' : '로그인'}
        </button>
      </form>
    </div>
  )
}
