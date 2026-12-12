import { useEffect, useState, type FormEvent } from 'react'
import { authApi } from '../api/client'
import type { UserMe } from '../types/api'

interface AccountModalProps {
  user: UserMe
  onClose: () => void
  onUpdatedUser: (next: UserMe) => void
  onAccountDeleted: () => void
  onToast: (message: string) => void
}

export default function AccountModal({
  user,
  onClose,
  onUpdatedUser,
  onAccountDeleted,
  onToast,
}: AccountModalProps) {
  const [nickname, setNickname] = useState(user.nickname ?? '')
  const [savingProfile, setSavingProfile] = useState(false)

  const [currentPassword, setCurrentPassword] = useState('')
  const [newPassword, setNewPassword] = useState('')
  const [newPasswordConfirm, setNewPasswordConfirm] = useState('')
  const [changingPassword, setChangingPassword] = useState(false)

  const [deletePassword, setDeletePassword] = useState('')
  const [deleting, setDeleting] = useState(false)

  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault()
        onClose()
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [onClose])

  async function handleProfileSubmit(e: FormEvent) {
    e.preventDefault()
    setError(null)
    setSavingProfile(true)
    try {
      const updated = await authApi.updateProfile(nickname.trim() || null)
      onUpdatedUser(updated)
      onToast('닉네임이 변경되었습니다.')
    } catch (err) {
      setError(err instanceof Error ? err.message : '프로필 변경에 실패했습니다.')
    } finally {
      setSavingProfile(false)
    }
  }

  async function handlePasswordSubmit(e: FormEvent) {
    e.preventDefault()
    setError(null)
    if (newPassword !== newPasswordConfirm) {
      setError('새 비밀번호 확인이 일치하지 않습니다.')
      return
    }
    setChangingPassword(true)
    try {
      await authApi.changePassword(currentPassword, newPassword)
      setCurrentPassword('')
      setNewPassword('')
      setNewPasswordConfirm('')
      onToast('비밀번호가 변경되었습니다. 다른 기기의 세션은 로그아웃되었습니다.')
    } catch (err) {
      setError(err instanceof Error ? err.message : '비밀번호 변경에 실패했습니다.')
    } finally {
      setChangingPassword(false)
    }
  }

  async function handleDeleteAccount(e: FormEvent) {
    e.preventDefault()
    if (!deletePassword) return
    if (
      !window.confirm(
        '정말 탈퇴하시겠습니까? 저장된 모든 굿즈·사진·분석 기록이 영구 삭제되며 복구할 수 없습니다.',
      )
    ) {
      return
    }
    setError(null)
    setDeleting(true)
    try {
      await authApi.deleteAccount(deletePassword)
      onToast('계정과 모든 데이터가 정리되었습니다.')
      onAccountDeleted()
    } catch (err) {
      setError(err instanceof Error ? err.message : '회원 탈퇴에 실패했습니다.')
    } finally {
      setDeleting(false)
    }
  }

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-panel" style={{ maxWidth: 520 }} onClick={(e) => e.stopPropagation()}>
        <div className="row space-between" style={{ marginBottom: 14 }}>
          <h3 style={{ margin: 0 }}>계정 설정 ({user.username})</h3>
          <button type="button" className="btn btn-ghost" onClick={onClose}>
            닫기
          </button>
        </div>

        {error && <div className="alert alert-error">{error}</div>}

        <form onSubmit={handleProfileSubmit} style={{ marginBottom: 20 }}>
          <h4 style={{ margin: '0 0 10px', fontSize: '0.95rem' }}>프로필</h4>
          <div className="field">
            <label htmlFor="acct-nickname">닉네임 (비우면 아이디로 표시)</label>
            <div className="row">
              <input
                id="acct-nickname"
                className="input"
                style={{ flex: 1 }}
                value={nickname}
                onChange={(e) => setNickname(e.target.value)}
                maxLength={50}
                placeholder="닉네임 입력"
              />
              <button type="submit" className="btn btn-primary" disabled={savingProfile}>
                {savingProfile ? '저장 중...' : '저장'}
              </button>
            </div>
          </div>
        </form>

        <hr style={{ border: 'none', borderTop: '1px solid var(--border)', margin: '16px 0' }} />

        <form onSubmit={handlePasswordSubmit} style={{ marginBottom: 20 }}>
          <h4 style={{ margin: '0 0 10px', fontSize: '0.95rem' }}>비밀번호 변경</h4>
          <div className="field">
            <label htmlFor="acct-cur-pw">현재 비밀번호</label>
            <input
              id="acct-cur-pw"
              type="password"
              className="input"
              value={currentPassword}
              onChange={(e) => setCurrentPassword(e.target.value)}
              required
              autoComplete="current-password"
            />
          </div>
          <div className="form-two-col">
            <div className="field">
              <label htmlFor="acct-new-pw">새 비밀번호 (8자 이상)</label>
              <input
                id="acct-new-pw"
                type="password"
                className="input"
                value={newPassword}
                onChange={(e) => setNewPassword(e.target.value)}
                required
                minLength={8}
                maxLength={128}
                autoComplete="new-password"
              />
            </div>
            <div className="field">
              <label htmlFor="acct-new-pw2">새 비밀번호 확인</label>
              <input
                id="acct-new-pw2"
                type="password"
                className="input"
                value={newPasswordConfirm}
                onChange={(e) => setNewPasswordConfirm(e.target.value)}
                required
                minLength={8}
                maxLength={128}
                autoComplete="new-password"
              />
            </div>
          </div>
          <button type="submit" className="btn" disabled={changingPassword}>
            {changingPassword ? '변경 중...' : '비밀번호 변경'}
          </button>
        </form>

        <hr style={{ border: 'none', borderTop: '1px solid var(--border)', margin: '16px 0' }} />

        <form onSubmit={handleDeleteAccount}>
          <h4 style={{ margin: '0 0 6px', fontSize: '0.95rem', color: 'var(--danger)' }}>회원 탈퇴</h4>
          <p className="muted" style={{ margin: '0 0 10px', fontSize: '0.84rem' }}>
            탈퇴 시 저장된 모든 굿즈, 태그, 업로드 이미지가 영구 삭제됩니다.
          </p>
          <div className="row">
            <input
              type="password"
              className="input"
              style={{ flex: 1 }}
              value={deletePassword}
              onChange={(e) => setDeletePassword(e.target.value)}
              placeholder="현재 비밀번호 확인"
              required
              autoComplete="current-password"
            />
            <button type="submit" className="btn btn-danger" disabled={deleting}>
              {deleting ? '처리 중...' : '탈퇴하기'}
            </button>
          </div>
        </form>
      </div>
    </div>
  )
}
