import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { goodsApi, tagsApi } from '../api/client'
import {
  CATEGORY_LABELS,
  GOODS_CATEGORIES,
  type GoodsCategory,
  type GoodsDetail,
  type GoodsListItem,
  type GoodsSort,
  type TagItem,
} from '../types/api'

const TAG_COLLAPSE_LIMIT = 12

function readCollectionQuery(): {
  category: GoodsCategory | ''
  tag: string
  q: string
  favorite: boolean
  sort: GoodsSort
  page: number
} {
  const params = new URLSearchParams(window.location.search)
  const rawCategory = params.get('category') ?? ''
  const category: GoodsCategory | '' = (GOODS_CATEGORIES as readonly string[]).includes(rawCategory)
    ? (rawCategory as GoodsCategory)
    : ''
  const tag = params.get('tag') ?? ''
  const q = params.get('q') ?? ''
  const favorite = params.get('favorite') === 'true'
  const rawSort = params.get('sort')
  const sort: GoodsSort = rawSort === 'oldest' || rawSort === 'name' ? rawSort : 'latest'
  const rawPage = Number(params.get('page') ?? '1')
  const page = Number.isInteger(rawPage) && rawPage >= 1 ? rawPage : 1
  return { category, tag, q, favorite, sort, page }
}

function formatDateKo(iso: string): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return ''
  return d.toLocaleDateString('ko-KR', { year: 'numeric', month: 'long', day: 'numeric' })
}

interface CollectionViewProps {
  refreshSignal: number
  onGoUpload: () => void
  onToast: (message: string) => void
}

export default function CollectionView({ refreshSignal, onGoUpload, onToast }: CollectionViewProps) {
  const initialQuery = readCollectionQuery()
  const [items, setItems] = useState<GoodsListItem[]>([])
  const [tags, setTags] = useState<TagItem[]>([])
  const [selectedCategory, setSelectedCategory] = useState<GoodsCategory | ''>(initialQuery.category)
  const [selectedTag, setSelectedTag] = useState<string>(initialQuery.tag)
  const [searchText, setSearchText] = useState(initialQuery.q)
  const [committedQuery, setCommittedQuery] = useState(initialQuery.q)
  const [favoriteOnly, setFavoriteOnly] = useState(initialQuery.favorite)
  const [sort, setSort] = useState<GoodsSort>(initialQuery.sort)
  const [page, setPage] = useState(initialQuery.page)
  const [tagsExpanded, setTagsExpanded] = useState(false)
  const [total, setTotal] = useState(0)
  const [hasNext, setHasNext] = useState(false)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const fetchSeqRef = useRef(0)
  const lastFetchedAtRef = useRef<number>(Date.now())
  const lastImageErrorRefreshAtRef = useRef<number>(0)
  const inFlightFavoriteIdsRef = useRef<Set<string>>(new Set())
  const selectedDetailIdRef = useRef<string | null>(null)

  // 상세 / 수정 모달 state
  const [selectedDetail, setSelectedDetail] = useState<GoodsDetail | null>(null)
  const [editing, setEditing] = useState(false)
  const [editName, setEditName] = useState('')
  const [editCategory, setEditCategory] = useState<GoodsCategory>('KEYRING')
  const [editMemo, setEditMemo] = useState('')
  const [editAcquiredDate, setEditAcquiredDate] = useState('')
  const [editAcquiredPlace, setEditAcquiredPlace] = useState('')
  const [editFavorite, setEditFavorite] = useState(false)
  const [editTags, setEditTags] = useState<string[]>([])
  const [editTagInput, setEditTagInput] = useState('')
  const [mutating, setMutating] = useState(false)

  // 필터/페이지 상태를 URL 쿼리와 동기화
  useEffect(() => {
    const params = new URLSearchParams(window.location.search)
    if (selectedCategory) params.set('category', selectedCategory)
    else params.delete('category')
    if (selectedTag) params.set('tag', selectedTag)
    else params.delete('tag')
    if (committedQuery) params.set('q', committedQuery)
    else params.delete('q')
    if (favoriteOnly) params.set('favorite', 'true')
    else params.delete('favorite')
    if (sort !== 'latest') params.set('sort', sort)
    else params.delete('sort')
    if (page > 1) params.set('page', String(page))
    else params.delete('page')

    const qs = params.toString()
    const nextUrl = `${window.location.pathname}${qs ? `?${qs}` : ''}`
    if (nextUrl !== `${window.location.pathname}${window.location.search}`) {
      window.history.replaceState(null, '', nextUrl)
    }
  }, [selectedCategory, selectedTag, committedQuery, favoriteOnly, sort, page])

  useEffect(() => {
    const onPopState = () => {
      const next = readCollectionQuery()
      setSelectedCategory(next.category)
      setSelectedTag(next.tag)
      setSearchText(next.q)
      setCommittedQuery(next.q)
      setFavoriteOnly(next.favorite)
      setSort(next.sort)
      setPage(next.page)
    }
    window.addEventListener('popstate', onPopState)
    return () => window.removeEventListener('popstate', onPopState)
  }, [])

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
          favorite: favoriteOnly || undefined,
          sort,
          page,
          size: 20,
        }),
        tagsApi.list(),
      ])
      if (seq !== fetchSeqRef.current) return
      // 마지막 페이지의 마지막 항목이 삭제/필터 제외된 경우 이전 페이지로 자동 이동
      if (goodsRes.items.length === 0 && page > 1 && goodsRes.pagination.total > 0) {
        setPage((p) => Math.max(1, p - 1))
        return
      }
      setItems(goodsRes.items)
      setTotal(goodsRes.pagination.total)
      setHasNext(goodsRes.pagination.has_next)
      setTags(tagsRes.items)
      lastFetchedAtRef.current = Date.now()
    } catch (err) {
      if (seq !== fetchSeqRef.current) return
      setError(err instanceof Error ? err.message : '컬렉션을 불러오지 못했습니다.')
    } finally {
      if (seq === fetchSeqRef.current) setLoading(false)
    }
  }

  useEffect(() => {
    void fetchCollection()
  }, [selectedCategory, selectedTag, committedQuery, favoriteOnly, sort, page, refreshSignal])

  const detailSeqRef = useRef(0)

  const openDetail = useCallback(async (goodsId: string) => {
    const seq = ++detailSeqRef.current
    try {
      const detail = await goodsApi.detail(goodsId)
      if (seq !== detailSeqRef.current) return
      setSelectedDetail(detail)
      setEditing(false)
      setEditName(detail.name)
      setEditCategory(detail.category)
      setEditMemo(detail.memo ?? '')
      setEditAcquiredDate(detail.acquired_date ?? '')
      setEditAcquiredPlace(detail.acquired_place ?? '')
      setEditFavorite(detail.is_favorite)
      setEditTags(detail.tags)
    } catch (err) {
      if (seq !== detailSeqRef.current) return
      setError(err instanceof Error ? err.message : '상세 정보를 불러오지 못했습니다.')
    }
  }, [])

  const selectedIndex = selectedDetail ? items.findIndex((it) => it.id === selectedDetail.id) : -1
  const hasPrevItem = selectedIndex > 0
  const hasNextItem = selectedIndex >= 0 && selectedIndex < items.length - 1

  const navigateDetail = useCallback(
    (delta: -1 | 1) => {
      if (selectedIndex < 0) return
      const nextItem = items[selectedIndex + delta]
      if (nextItem) {
        void openDetail(nextItem.id)
      }
    },
    [items, selectedIndex, openDetail],
  )

  // 상세 모달 키보드 UX: ESC 닫기, 좌/우 화살표로 이전·다음 굿즈 탐색
  useEffect(() => {
    if (!selectedDetail) return
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault()
        if (editing) {
          setEditing(false)
        } else {
          setSelectedDetail(null)
        }
        return
      }
      if (editing) return
      const target = e.target as HTMLElement | null
      if (target && ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName)) return
      if (e.key === 'ArrowLeft' && hasPrevItem) {
        e.preventDefault()
        navigateDetail(-1)
      } else if (e.key === 'ArrowRight' && hasNextItem) {
        e.preventDefault()
        navigateDetail(1)
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [selectedDetail, editing, hasPrevItem, hasNextItem, navigateDetail])

  const hasActiveFilter = Boolean(selectedCategory || selectedTag || committedQuery || favoriteOnly)

  function resetFilters() {
    setSelectedCategory('')
    setSelectedTag('')
    setSearchText('')
    setCommittedQuery('')
    setFavoriteOnly(false)
    setSort('latest')
    setPage(1)
  }

  useEffect(() => {
    selectedDetailIdRef.current = selectedDetail?.id ?? null
  }, [selectedDetail])

  const refreshDetailImageOnly = useCallback(async (goodsId: string) => {
    try {
      const fresh = await goodsApi.detail(goodsId)
      setSelectedDetail((prev) => (prev && prev.id === goodsId ? { ...prev, image_url: fresh.image_url } : prev))
    } catch {
      // 이미지 URL 갱신 실패는 편집 중인 폼 상태를 건드리지 않음
    }
  }, [])

  // 장시간 탭 방치 후 복귀 시 단기 Presigned URL 만료를 자동 갱신 (10분 기준)
  useEffect(() => {
    const STALE_URL_MS = 10 * 60 * 1000
    const onVisibilityChange = () => {
      if (document.visibilityState !== 'visible') return
      if (Date.now() - lastFetchedAtRef.current >= STALE_URL_MS) {
        void fetchCollection()
        if (selectedDetailIdRef.current) {
          void refreshDetailImageOnly(selectedDetailIdRef.current)
        }
      }
    }
    document.addEventListener('visibilitychange', onVisibilityChange)
    return () => document.removeEventListener('visibilitychange', onVisibilityChange)
  })

  function handleImageLoadError() {
    const now = Date.now()
    // 15초 쿨다운으로 무한 재조회 루프 방지
    if (now - lastImageErrorRefreshAtRef.current < 15_000) return
    lastImageErrorRefreshAtRef.current = now
    void fetchCollection()
    if (selectedDetailIdRef.current) {
      void refreshDetailImageOnly(selectedDetailIdRef.current)
    }
  }

  async function toggleFavorite(goodsId: string, nextValue: boolean) {
    if (inFlightFavoriteIdsRef.current.has(goodsId)) return
    inFlightFavoriteIdsRef.current.add(goodsId)
    setItems((prev) => prev.map((it) => (it.id === goodsId ? { ...it, is_favorite: nextValue } : it)))
    setSelectedDetail((prev) => (prev && prev.id === goodsId ? { ...prev, is_favorite: nextValue } : prev))
    if (selectedDetailIdRef.current === goodsId) {
      setEditFavorite(nextValue)
    }
    try {
      await goodsApi.update(goodsId, { is_favorite: nextValue })
      if (favoriteOnly && !nextValue) {
        await fetchCollection()
      }
    } catch (err) {
      // 실패 시 목록·상세 모달·현재 열린 모달의 편집 체크박스 상태를 모두 이전 값으로 롤백
      setItems((prev) => prev.map((it) => (it.id === goodsId ? { ...it, is_favorite: !nextValue } : it)))
      setSelectedDetail((prev) => (prev && prev.id === goodsId ? { ...prev, is_favorite: !nextValue } : prev))
      if (selectedDetailIdRef.current === goodsId) {
        setEditFavorite(!nextValue)
      }
      setError(err instanceof Error ? err.message : '즐겨찾기 변경에 실패했습니다.')
      await fetchCollection()
    } finally {
      inFlightFavoriteIdsRef.current.delete(goodsId)
    }
  }

  const visibleTags = (() => {
    if (tagsExpanded || tags.length <= TAG_COLLAPSE_LIMIT) return tags
    const sliced = tags.slice(0, TAG_COLLAPSE_LIMIT)
    if (selectedTag && !sliced.some((t) => t.name === selectedTag)) {
      const picked = tags.find((t) => t.name === selectedTag)
      if (picked) return [...sliced, picked]
    }
    return sliced
  })()
  const hiddenTagCount = Math.max(0, tags.length - visibleTags.length)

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
        acquired_date: editAcquiredDate || null,
        acquired_place: editAcquiredPlace.trim() || null,
        is_favorite: editFavorite,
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
          <div className="row">
            <strong>내 컬렉션 ({total}개)</strong>
            {hasActiveFilter && (
              <button type="button" className="btn btn-ghost" style={{ padding: '4px 8px', fontSize: '0.82rem' }} onClick={resetFilters}>
                필터 초기화
              </button>
            )}
          </div>
          <form
            className="row"
            onSubmit={(e) => {
              e.preventDefault()
              setPage(1)
              setCommittedQuery(searchText.trim())
            }}
          >
            <div className="search-input-wrap">
              <input
                className="input search-input"
                value={searchText}
                onChange={(e) => setSearchText(e.target.value)}
                placeholder="이름·메모·태그 검색"
              />
              {(searchText || committedQuery) && (
                <button
                  type="button"
                  className="search-clear-btn"
                  aria-label="검색어 지우기"
                  onClick={() => {
                    setSearchText('')
                    setCommittedQuery('')
                    setPage(1)
                  }}
                >
                  ×
                </button>
              )}
            </div>
            <select
              className="select sort-select"
              aria-label="정렬 기준"
              value={sort}
              onChange={(e) => {
                setSort(e.target.value as GoodsSort)
                setPage(1)
              }}
            >
              <option value="latest">최신순</option>
              <option value="oldest">오래된순</option>
              <option value="name">이름순</option>
            </select>
            <button type="submit" className="btn">
              검색
            </button>
          </form>
        </div>

        {/* 종류 필터 */}
        <div className="chip-list">
          <button
            type="button"
            className={`chip chip-clickable ${favoriteOnly ? 'chip-favorite-active' : ''}`}
            onClick={() => {
              setFavoriteOnly((prev) => !prev)
              setPage(1)
            }}
          >
            ♥ 즐겨찾기
          </button>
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
            {visibleTags.map((t) => (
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
            {tags.length > TAG_COLLAPSE_LIMIT && (
              <button
                type="button"
                className="chip chip-clickable"
                style={{ background: 'transparent', borderStyle: 'dashed' }}
                onClick={() => setTagsExpanded((prev) => !prev)}
              >
                {tagsExpanded ? '접기' : `더보기 (+${hiddenTagCount})`}
              </button>
            )}
          </div>
        )}
      </div>

      {/* 목록 그리드 */}
      {loading ? (
        <div className="grid" aria-label="컬렉션 불러오는 중">
          {Array.from({ length: 8 }).map((_, idx) => (
            <div key={idx} className="skeleton-card">
              <div className="skeleton-box skeleton-thumb" />
              <div className="goods-card-body">
                <div className="skeleton-box" style={{ width: '40%', height: 12, marginBottom: 8 }} />
                <div className="skeleton-box" style={{ width: '80%', height: 16, marginBottom: 10 }} />
                <div className="skeleton-box" style={{ width: '55%', height: 20, borderRadius: 999 }} />
              </div>
            </div>
          ))}
        </div>
      ) : items.length === 0 ? (
        <div className="card" style={{ textAlign: 'center', padding: 40 }}>
          {hasActiveFilter ? (
            <>
              <p className="muted" style={{ marginTop: 0 }}>
                조건에 맞는 굿즈가 없습니다.
              </p>
              <button type="button" className="btn btn-primary" onClick={resetFilters}>
                필터 초기화
              </button>
            </>
          ) : (
            <>
              <p className="muted" style={{ marginTop: 0 }}>
                저장된 굿즈가 없습니다.
              </p>
              <button type="button" className="btn btn-primary" onClick={onGoUpload}>
                첫 굿즈 등록하기
              </button>
            </>
          )}
        </div>
      ) : (
        <>
          <div className="grid">
            {items.map((item) => (
              <article key={item.id} className="goods-card" onClick={() => void openDetail(item.id)}>
                <div className="goods-thumb-wrap">
                  <img
                    src={item.image_url}
                    alt={item.name}
                    className="goods-thumb"
                    loading="lazy"
                    onError={handleImageLoadError}
                  />
                  <button
                    type="button"
                    className={`favorite-fab ${item.is_favorite ? 'is-favorite' : ''}`}
                    aria-label={item.is_favorite ? '즐겨찾기 해제' : '즐겨찾기 추가'}
                    onClick={(e) => {
                      e.stopPropagation()
                      void toggleFavorite(item.id, !item.is_favorite)
                    }}
                  >
                    {item.is_favorite ? '♥' : '♡'}
                  </button>
                </div>
                <div className="goods-card-body">
                  <div className="muted" style={{ fontSize: '0.78rem' }}>
                    {CATEGORY_LABELS[item.category]}
                  </div>
                  <div style={{ fontWeight: 700, margin: '4px 0 6px' }}>{item.name}</div>
                  {(item.acquired_place || item.acquired_date) && (
                    <div className="muted" style={{ fontSize: '0.76rem', marginBottom: 6 }}>
                      {[item.acquired_place, item.acquired_date].filter(Boolean).join(' · ')}
                    </div>
                  )}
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
              <div className="row">
                {!editing && selectedIndex >= 0 && items.length > 1 && (
                  <div className="row" style={{ gap: 4 }}>
                    <button
                      type="button"
                      className="btn"
                      style={{ padding: '4px 10px' }}
                      disabled={!hasPrevItem}
                      onClick={() => navigateDetail(-1)}
                      title="이전 굿즈 (←)"
                    >
                      ‹
                    </button>
                    <span className="muted" style={{ fontSize: '0.8rem', minWidth: 42, textAlign: 'center' }}>
                      {selectedIndex + 1} / {items.length}
                    </span>
                    <button
                      type="button"
                      className="btn"
                      style={{ padding: '4px 10px' }}
                      disabled={!hasNextItem}
                      onClick={() => navigateDetail(1)}
                      title="다음 굿즈 (→)"
                    >
                      ›
                    </button>
                  </div>
                )}
                <button type="button" className="btn btn-ghost" onClick={() => setSelectedDetail(null)}>
                  닫기
                </button>
              </div>
            </div>

            <div className="two-col">
              <img
                src={selectedDetail.image_url}
                alt={selectedDetail.name}
                style={{ width: '100%', borderRadius: 12, border: '1px solid var(--border)' }}
                onError={handleImageLoadError}
              />

              {!editing ? (
                <div>
                  <div className="row space-between" style={{ marginBottom: 12 }}>
                    <div className="row">
                      <span className="chip">{CATEGORY_LABELS[selectedDetail.category]}</span>
                      <button
                        type="button"
                        className={`chip chip-clickable ${selectedDetail.is_favorite ? 'chip-favorite-active' : ''}`}
                        onClick={() => void toggleFavorite(selectedDetail.id, !selectedDetail.is_favorite)}
                      >
                        {selectedDetail.is_favorite ? '♥ 즐겨찾기' : '♡ 즐겨찾기'}
                      </button>
                    </div>
                    <span className="muted" style={{ fontSize: '0.82rem' }}>
                      등록일 {formatDateKo(selectedDetail.created_at)}
                    </span>
                  </div>
                  {(selectedDetail.acquired_date || selectedDetail.acquired_place) && (
                    <div className="memory-meta-box" style={{ marginBottom: 12 }}>
                      {selectedDetail.acquired_date && (
                        <div>
                          <span className="muted">획득일</span> <strong>{selectedDetail.acquired_date}</strong>
                        </div>
                      )}
                      {selectedDetail.acquired_place && (
                        <div>
                          <span className="muted">획득 장소</span> <strong>{selectedDetail.acquired_place}</strong>
                        </div>
                      )}
                    </div>
                  )}
                  {selectedDetail.tags.length > 0 && (
                    <div style={{ marginBottom: 12 }}>
                      <div className="muted" style={{ marginBottom: 4 }}>
                        태그 (클릭하여 필터링)
                      </div>
                      <div className="chip-list">
                        {selectedDetail.tags.map((t) => (
                          <button
                            key={t}
                            type="button"
                            className={`chip chip-clickable ${selectedTag === t ? 'chip-active' : ''}`}
                            onClick={() => {
                              setSelectedTag(t)
                              setPage(1)
                              setSelectedDetail(null)
                            }}
                          >
                            #{t}
                          </button>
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
