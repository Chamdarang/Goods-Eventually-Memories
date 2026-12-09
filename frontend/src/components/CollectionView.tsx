import { useEffect, useRef, useState, type FormEvent } from 'react'
import { goodsApi, tagsApi } from '../api/client'
import {
  CATEGORY_LABELS,
  GOODS_CATEGORIES,
  type GoodsCategory,
  type GoodsDetail,
  type GoodsListItem,
  type TagItem,
} from '../types/api'

interface CollectionViewProps {
  refreshSignal: number
  onGoUpload: () => void
  onToast: (message: string) => void
}

export default function CollectionView({ refreshSignal, onGoUpload, onToast }: CollectionViewProps) {
  const [items, setItems] = useState<GoodsListItem[]>([])
  const [tags, setTags] = useState<TagItem[]>([])
  const [selectedCategory, setSelectedCategory] = useState<GoodsCategory | ''>('')
  const [selectedTag, setSelectedTag] = useState<string>('')
  const [searchText, setSearchText] = useState('')
  const [committedQuery, setCommittedQuery] = useState('')
  const [page, setPage] = useState(1)
  const [total, setTotal] = useState(0)
  const [hasNext, setHasNext] = useState(false)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const fetchSeqRef = useRef(0)

  // 상세 / 수정 모달 state
  const [selectedDetail, setSelectedDetail] = useState<GoodsDetail | null>(null)
  const [editing, setEditing] = useState(false)
  const [editName, setEditName] = useState('')
  const [editCategory, setEditCategory] = useState<GoodsCategory>('KEYRING')
  const [editMemo, setEditMemo] = useState('')
  const [editTags, setEditTags] = useState<string[]>([])
  const [editTagInput, setEditTagInput] = useState('')
  const [mutating, setMutating] = useState(false)

  async function fetchCollection() {
    const seq = ++fetchSeqRef.current
    setLoading(true)
    setError(null)
    try {
      const [goodsRes, tagsRes] = await Promise.all([
        goodsApi.list({
          category: selectedCategory,
          tag: selectedTag,
          q: committedQuery,
          page,
          size: 20,
        }),
        tagsApi.list(),
      ])
      if (seq !== fetchSeqRef.current) return
      setItems(goodsRes.items)
      setTotal(goodsRes.pagination.total)
      setHasNext(goodsRes.pagination.has_next)
      setTags(tagsRes.items)
    } catch (err) {
      if (seq !== fetchSeqRef.current) return
      setError(err instanceof Error ? err.message : '컬렉션을 불러오지 못했습니다.')
    } finally {
      if (seq === fetchSeqRef.current) setLoading(false)
    }
  }

  useEffect(() => {
    void fetchCollection()
  }, [selectedCategory, selectedTag, committedQuery, page, refreshSignal])

  async function openDetail(goodsId: string) {
    try {
      const detail = await goodsApi.detail(goodsId)
      setSelectedDetail(detail)
      setEditing(false)
      setEditName(detail.name)
      setEditCategory(detail.category)
      setEditMemo(detail.memo ?? '')
      setEditTags(detail.tags)
    } catch (err) {
      setError(err instanceof Error ? err.message : '상세 정보를 불러오지 못했습니다.')
    }
  }

  async function handleUpdate(e: FormEvent) {
    e.preventDefault()
    if (!selectedDetail) return
    setMutating(true)
    try {
      const updated = await goodsApi.update(selectedDetail.id, {
        name: editName.trim(),
        category: editCategory,
        tags: editTags,
        memo: editMemo.trim() || null,
      })
      setSelectedDetail(updated)
      setEditing(false)
      await fetchCollection()
      onToast('굿즈 정보가 수정되었습니다.')
    } catch (err) {
      setError(err instanceof Error ? err.message : '수정에 실패했습니다.')
    } finally {
      setMutating(false)
    }
  }

  async function handleDelete() {
    if (!selectedDetail) return
    if (!window.confirm(`"${selectedDetail.name}" 굿즈를 컬렉션에서 삭제할까요?`)) return
    setMutating(true)
    try {
      await goodsApi.remove(selectedDetail.id)
      setSelectedDetail(null)
      await fetchCollection()
      onToast('굿즈가 삭제되었습니다.')
    } catch (err) {
      setError(err instanceof Error ? err.message : '삭제에 실패했습니다.')
    } finally {
      setMutating(false)
    }
  }

  function addEditTag() {
    const cleaned = editTagInput.trim().replace(/\s+/g, ' ').toLowerCase()
    if (!cleaned || editTags.includes(cleaned) || editTags.length >= 10) return
    setEditTags([...editTags, cleaned])
    setEditTagInput('')
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      {error && <div className="alert alert-error">{error}</div>}

      {/* 필터 바 */}
      <div className="card" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
        <div className="row space-between">
          <strong>내 컬렉션 ({total}개)</strong>
          <form
            className="row"
            onSubmit={(e) => {
              e.preventDefault()
              setPage(1)
              setCommittedQuery(searchText.trim())
            }}
          >
            <input
              className="input"
              style={{ width: 200, padding: '6px 10px' }}
              value={searchText}
              onChange={(e) => setSearchText(e.target.value)}
              placeholder="이름 검색"
            />
            <button type="submit" className="btn">
              검색
            </button>
          </form>
        </div>

        {/* 종류 필터 */}
        <div className="chip-list">
          <button
            type="button"
            className={`chip chip-clickable ${selectedCategory === '' ? 'chip-active' : ''}`}
            onClick={() => {
              setSelectedCategory('')
              setPage(1)
            }}
          >
            전체
          </button>
          {GOODS_CATEGORIES.map((cat) => (
            <button
              key={cat}
              type="button"
              className={`chip chip-clickable ${selectedCategory === cat ? 'chip-active' : ''}`}
              onClick={() => {
                setSelectedCategory(cat)
                setPage(1)
              }}
            >
              {CATEGORY_LABELS[cat]}
            </button>
          ))}
        </div>

        {/* 태그 필터 */}
        {tags.length > 0 && (
          <div className="chip-list">
            {tags.map((t) => (
              <button
                key={t.id}
                type="button"
                className={`chip chip-clickable ${selectedTag === t.name ? 'chip-active' : ''}`}
                onClick={() => {
                  setSelectedTag(selectedTag === t.name ? '' : t.name)
                  setPage(1)
                }}
              >
                #{t.name} ({t.count})
              </button>
            ))}
          </div>
        )}
      </div>

      {/* 목록 그리드 */}
      {loading ? (
        <p className="muted">컬렉션 불러오는 중...</p>
      ) : items.length === 0 ? (
        <div className="card" style={{ textAlign: 'center', padding: 40 }}>
          <p className="muted" style={{ marginTop: 0 }}>
            저장된 굿즈가 없습니다.
          </p>
          <button type="button" className="btn btn-primary" onClick={onGoUpload}>
            첫 굿즈 등록하기
          </button>
        </div>
      ) : (
        <>
          <div className="grid">
            {items.map((item) => (
              <article key={item.id} className="goods-card" onClick={() => void openDetail(item.id)}>
                <img src={item.image_url} alt={item.name} className="goods-thumb" loading="lazy" />
                <div className="goods-card-body">
                  <div className="muted" style={{ fontSize: '0.78rem' }}>
                    {CATEGORY_LABELS[item.category]}
                  </div>
                  <div style={{ fontWeight: 700, margin: '4px 0 8px' }}>{item.name}</div>
                  <div className="chip-list">
                    {item.tags.slice(0, 3).map((t) => (
                      <span key={t} className="chip" style={{ fontSize: '0.75rem', padding: '2px 8px' }}>
                        #{t}
                      </span>
                    ))}
                  </div>
                </div>
              </article>
            ))}
          </div>

          <div className="row" style={{ justifyContent: 'center', marginTop: 8 }}>
            <button type="button" className="btn" disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>
              이전
            </button>
            <span className="muted">페이지 {page}</span>
            <button type="button" className="btn" disabled={!hasNext} onClick={() => setPage((p) => p + 1)}>
              다음
            </button>
          </div>
        </>
      )}

      {/* 상세 / 수정 모달 */}
      {selectedDetail && (
        <div className="modal-backdrop" onClick={() => setSelectedDetail(null)}>
          <div className="modal-panel" onClick={(e) => e.stopPropagation()}>
            <div className="row space-between" style={{ marginBottom: 14 }}>
              <h3 style={{ margin: 0 }}>{editing ? '굿즈 정보 수정' : selectedDetail.name}</h3>
              <button type="button" className="btn btn-ghost" onClick={() => setSelectedDetail(null)}>
                닫기
              </button>
            </div>

            <div className="two-col">
              <img
                src={selectedDetail.image_url}
                alt={selectedDetail.name}
                style={{ width: '100%', borderRadius: 12, border: '1px solid var(--border)' }}
              />

              {!editing ? (
                <div>
                  <p style={{ marginTop: 0 }}>
                    <span className="chip">{CATEGORY_LABELS[selectedDetail.category]}</span>
                  </p>
                  {selectedDetail.tags.length > 0 && (
                    <div style={{ marginBottom: 12 }}>
                      <div className="muted" style={{ marginBottom: 4 }}>
                        태그
                      </div>
                      <div className="chip-list">
                        {selectedDetail.tags.map((t) => (
                          <span key={t} className="chip">
                            #{t}
                          </span>
                        ))}
                      </div>
                    </div>
                  )}
                  {selectedDetail.memo && (
                    <div style={{ marginBottom: 14 }}>
                      <div className="muted" style={{ marginBottom: 4 }}>
                        메모
                      </div>
                      <p style={{ margin: 0, whiteSpace: 'pre-wrap' }}>{selectedDetail.memo}</p>
                    </div>
                  )}
                  <div className="row" style={{ marginTop: 18 }}>
                    <button type="button" className="btn btn-primary" onClick={() => setEditing(true)}>
                      수정
                    </button>
                    <button type="button" className="btn btn-danger" disabled={mutating} onClick={handleDelete}>
                      삭제
                    </button>
                  </div>
                </div>
              ) : (
                <form onSubmit={handleUpdate}>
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
                  <div className="row">
                    <button type="submit" className="btn btn-primary" disabled={mutating}>
                      {mutating ? '저장 중...' : '저장'}
                    </button>
                    <button type="button" className="btn" onClick={() => setEditing(false)}>
                      취소
                    </button>
                  </div>
                </form>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
