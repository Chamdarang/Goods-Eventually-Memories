import { useEffect, useRef, useState, type ChangeEvent, type FormEvent } from 'react'
import {
  CATEGORY_LABELS,
  GOODS_CATEGORIES,
  type GoodsCategory,
  type GoodsDetail,
  type TagItem,
} from '../types/api'
import { resizeImageTo1024 } from '../utils/imageResize'

function formatDateKo(iso: string): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return ''
  return d.toLocaleDateString('ko-KR', { year: 'numeric', month: 'long', day: 'numeric' })
}

export interface GoodsEditPayload {
  name: string
  category: GoodsCategory
  tags: string[]
  memo: string | null
  acquired_date: string | null
  acquired_place: string | null
  is_favorite: boolean
}

interface GoodsDetailModalProps {
  detail: GoodsDetail
  tags: TagItem[]
  selectedTag: string
  selectedIndex: number
  totalInPage: number
  hasPrev: boolean
  hasNext: boolean
  mutating: boolean
  onClose: () => void
  onNavigate: (delta: -1 | 1) => void
  onToggleFavorite: (goodsId: string, nextValue: boolean) => Promise<void>
  onSelectTagFilter: (tagName: string) => void
  onUpdate: (goodsId: string, payload: GoodsEditPayload) => Promise<boolean>
  onReplaceImage: (goodsId: string, blob: Blob, filename: string) => Promise<void>
  onDelete: (detail: GoodsDetail) => Promise<void>
  onImageError: () => void
}

export default function GoodsDetailModal({
  detail,
  tags,
  selectedTag,
  selectedIndex,
  totalInPage,
  hasPrev,
  hasNext,
  mutating,
  onClose,
  onNavigate,
  onToggleFavorite,
  onSelectTagFilter,
  onUpdate,
  onReplaceImage,
  onDelete,
  onImageError,
}: GoodsDetailModalProps) {
  const imageInputRef = useRef<HTMLInputElement>(null)
  const [replacingImage, setReplacingImage] = useState(false)
  const [editing, setEditing] = useState(false)
  const [editName, setEditName] = useState(detail.name)
  const [editCategory, setEditCategory] = useState<GoodsCategory>(detail.category)
  const [editMemo, setEditMemo] = useState(detail.memo ?? '')
  const [editAcquiredDate, setEditAcquiredDate] = useState(detail.acquired_date ?? '')
  const [editAcquiredPlace, setEditAcquiredPlace] = useState(detail.acquired_place ?? '')
  const [editFavorite, setEditFavorite] = useState(detail.is_favorite)
  const [editTags, setEditTags] = useState<string[]>(detail.tags)
  const [editTagInput, setEditTagInput] = useState('')

  function resetEditDraft() {
    setEditName(detail.name)
    setEditCategory(detail.category)
    setEditMemo(detail.memo ?? '')
    setEditAcquiredDate(detail.acquired_date ?? '')
    setEditAcquiredPlace(detail.acquired_place ?? '')
    setEditFavorite(detail.is_favorite)
    setEditTags(detail.tags)
    setEditTagInput('')
  }

  // 다른 굿즈로 이동했을 때만 편집 폼 상태를 초기화 (이미지 URL 갱신 시에는 작성 중인 내용 보존)
  useEffect(() => {
    setEditing(false)
    resetEditDraft()
  }, [detail.id])

  // 보기 모드에서 즐겨찾기 토글 시 편집 체크박스도 동기화
  useEffect(() => {
    setEditFavorite(detail.is_favorite)
  }, [detail.is_favorite])

  // ESC 닫기 및 ← / → 이전·다음 굿즈 탐색
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault()
        if (editing) {
          resetEditDraft()
          setEditing(false)
        } else {
          onClose()
        }
        return
      }
      if (editing) return
      const target = e.target as HTMLElement | null
      if (target && ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName)) return
      if (e.key === 'ArrowLeft' && hasPrev) {
        e.preventDefault()
        onNavigate(-1)
      } else if (e.key === 'ArrowRight' && hasNext) {
        e.preventDefault()
        onNavigate(1)
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [editing, hasPrev, hasNext, onClose, onNavigate])

  function addEditTag() {
    const cleaned = editTagInput.trim().replace(/\s+/g, ' ').toLowerCase()
    if (!cleaned || editTags.includes(cleaned) || editTags.length >= 10) return
    setEditTags([...editTags, cleaned])
    setEditTagInput('')
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault()
    const ok = await onUpdate(detail.id, {
      name: editName.trim(),
      category: editCategory,
      tags: editTags,
      memo: editMemo.trim() || null,
      acquired_date: editAcquiredDate || null,
      acquired_place: editAcquiredPlace.trim() || null,
      is_favorite: editFavorite,
    })
    if (ok) setEditing(false)
  }

  async function handleImageFileChange(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (!file) return
    setReplacingImage(true)
    try {
      const resized = await resizeImageTo1024(file)
      URL.revokeObjectURL(resized.previewUrl)
      await onReplaceImage(detail.id, resized.blob, resized.filename)
    } finally {
      setReplacingImage(false)
    }
  }

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-panel" onClick={(e) => e.stopPropagation()}>
        <div className="row space-between" style={{ marginBottom: 14 }}>
          <h3 style={{ margin: 0 }}>{editing ? '굿즈 정보 수정' : detail.name}</h3>
          <div className="row">
            {!editing && selectedIndex >= 0 && totalInPage > 1 && (
              <div className="row" style={{ gap: 4 }}>
                <button
                  type="button"
                  className="btn"
                  style={{ padding: '4px 10px' }}
                  disabled={!hasPrev}
                  onClick={() => onNavigate(-1)}
                  title="이전 굿즈 (←)"
                >
                  ‹
                </button>
                <span className="muted" style={{ fontSize: '0.8rem', minWidth: 42, textAlign: 'center' }}>
                  {selectedIndex + 1} / {totalInPage}
                </span>
                <button
                  type="button"
                  className="btn"
                  style={{ padding: '4px 10px' }}
                  disabled={!hasNext}
                  onClick={() => onNavigate(1)}
                  title="다음 굿즈 (→)"
                >
                  ›
                </button>
              </div>
            )}
            <button type="button" className="btn btn-ghost" onClick={onClose}>
              닫기
            </button>
          </div>
        </div>

        <div className="two-col">
          <div>
            <img
              src={detail.image_url}
              alt={detail.name}
              style={{ width: '100%', borderRadius: 12, border: '1px solid var(--border)', display: 'block' }}
              onError={onImageError}
            />
            <input
              ref={imageInputRef}
              type="file"
              accept="image/webp,image/jpeg,image/png"
              hidden
              onChange={(e) => void handleImageFileChange(e)}
            />
            <button
              type="button"
              className="btn"
              style={{ width: '100%', marginTop: 8, fontSize: '0.84rem' }}
              disabled={mutating || replacingImage}
              onClick={() => imageInputRef.current?.click()}
            >
              {replacingImage ? '사진 교체 중...' : '사진 교체'}
            </button>
          </div>

          {!editing ? (
            <div>
              <div className="row space-between" style={{ marginBottom: 12 }}>
                <div className="row">
                  <span className="chip">{CATEGORY_LABELS[detail.category]}</span>
                  <button
                    type="button"
                    className={`chip chip-clickable ${detail.is_favorite ? 'chip-favorite-active' : ''}`}
                    onClick={() => void onToggleFavorite(detail.id, !detail.is_favorite)}
                  >
                    {detail.is_favorite ? '♥ 즐겨찾기' : '♡ 즐겨찾기'}
                  </button>
                </div>
                <span className="muted" style={{ fontSize: '0.82rem' }}>
                  등록일 {formatDateKo(detail.created_at)}
                </span>
              </div>
              {(detail.acquired_date || detail.acquired_place) && (
                <div className="memory-meta-box" style={{ marginBottom: 12 }}>
                  {detail.acquired_date && (
                    <div>
                      <span className="muted">획득일</span> <strong>{detail.acquired_date}</strong>
                    </div>
                  )}
                  {detail.acquired_place && (
                    <div>
                      <span className="muted">획득 장소</span> <strong>{detail.acquired_place}</strong>
                    </div>
                  )}
                </div>
              )}
              {detail.tags.length > 0 && (
                <div style={{ marginBottom: 12 }}>
                  <div className="muted" style={{ marginBottom: 4 }}>
                    태그 (클릭하여 필터링)
                  </div>
                  <div className="chip-list">
                    {detail.tags.map((t) => (
                      <button
                        key={t}
                        type="button"
                        className={`chip chip-clickable ${selectedTag === t ? 'chip-active' : ''}`}
                        onClick={() => onSelectTagFilter(t)}
                      >
                        #{t}
                      </button>
                    ))}
                  </div>
                </div>
              )}
              {detail.memo && (
                <div style={{ marginBottom: 14 }}>
                  <div className="muted" style={{ marginBottom: 4 }}>
                    메모
                  </div>
                  <p style={{ margin: 0, whiteSpace: 'pre-wrap' }}>{detail.memo}</p>
                </div>
              )}
              <div className="row" style={{ marginTop: 18 }}>
                <button
                  type="button"
                  className="btn btn-primary"
                  onClick={() => {
                    resetEditDraft()
                    setEditing(true)
                  }}
                >
                  수정
                </button>
                <button
                  type="button"
                  className="btn btn-danger"
                  disabled={mutating}
                  onClick={() => void onDelete(detail)}
                >
                  삭제
                </button>
              </div>
            </div>
          ) : (
            <form onSubmit={handleSubmit}>
              <div className="field">
                <label>이름</label>
                <input
                  className="input"
                  value={editName}
                  onChange={(e) => setEditName(e.target.value)}
                  required
                  maxLength={100}
                />
              </div>
              <div className="field">
                <label>종류</label>
                <select
                  className="select"
                  value={editCategory}
                  onChange={(e) => setEditCategory(e.target.value as GoodsCategory)}
                >
                  {GOODS_CATEGORIES.map((cat) => (
                    <option key={cat} value={cat}>
                      {CATEGORY_LABELS[cat]}
                    </option>
                  ))}
                </select>
              </div>
              <div className="field">
                <label>태그</label>
                <div className="chip-list" style={{ marginBottom: 6 }}>
                  {editTags.map((t) => (
                    <span key={t} className="chip">
                      #{t}
                      <button
                        type="button"
                        onClick={() => setEditTags(editTags.filter((x) => x !== t))}
                        style={{ border: 'none', background: 'none', cursor: 'pointer', padding: 0 }}
                      >
                        ×
                      </button>
                    </span>
                  ))}
                </div>
                <div className="row">
                  <input
                    className="input"
                    list="gem-edit-existing-tags"
                    style={{ flex: 1 }}
                    value={editTagInput}
                    onChange={(e) => setEditTagInput(e.target.value)}
                    placeholder="태그 입력 후 Enter"
                    maxLength={40}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' && !e.nativeEvent.isComposing && editTagInput.trim()) {
                        e.preventDefault()
                        addEditTag()
                      }
                    }}
                  />
                  <datalist id="gem-edit-existing-tags">
                    {tags
                      .filter((t) => !editTags.includes(t.name))
                      .map((t) => (
                        <option key={t.id} value={t.name} />
                      ))}
                  </datalist>
                  <button type="button" className="btn" onClick={addEditTag}>
                    추가
                  </button>
                </div>
              </div>
              <div className="form-two-col">
                <div className="field">
                  <label>획득일</label>
                  <input
                    type="date"
                    className="input"
                    value={editAcquiredDate}
                    onChange={(e) => setEditAcquiredDate(e.target.value)}
                  />
                </div>
                <div className="field">
                  <label>획득 장소</label>
                  <input
                    className="input"
                    value={editAcquiredPlace}
                    onChange={(e) => setEditAcquiredPlace(e.target.value)}
                    placeholder="예: 교토 기요미즈데라"
                    maxLength={200}
                  />
                </div>
              </div>
              <div className="field">
                <label>메모</label>
                <textarea
                  className="textarea"
                  rows={2}
                  value={editMemo}
                  onChange={(e) => setEditMemo(e.target.value)}
                  maxLength={2000}
                />
              </div>
              <div className="field">
                <label className="favorite-toggle-label">
                  <input
                    type="checkbox"
                    checked={editFavorite}
                    onChange={(e) => setEditFavorite(e.target.checked)}
                  />
                  <span>♥ 즐겨찾기</span>
                </label>
              </div>
              <div className="row">
                <button type="submit" className="btn btn-primary" disabled={mutating}>
                  {mutating ? '저장 중...' : '저장'}
                </button>
                <button
                  type="button"
                  className="btn"
                  onClick={() => {
                    resetEditDraft()
                    setEditing(false)
                  }}
                >
                  취소
                </button>
              </div>
            </form>
          )}
        </div>
      </div>
    </div>
  )
}
