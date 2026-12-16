import { useCallback, useEffect, useRef, useState } from 'react'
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
import GoodsDetailModal, { type GoodsEditPayload } from './GoodsDetailModal'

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

  const fetchCollectionRef = useRef(fetchCollection)
  fetchCollectionRef.current = fetchCollection

  // 장시간 탭 방치 후 복귀 시 단기 Presigned URL 만료를 자동 갱신 (10분 기준)
  useEffect(() => {
    const STALE_URL_MS = 10 * 60 * 1000
    const onVisibilityChange = () => {
      if (document.visibilityState !== 'visible') return
      if (Date.now() - lastFetchedAtRef.current >= STALE_URL_MS) {
        void fetchCollectionRef.current()
        if (selectedDetailIdRef.current) {
          void refreshDetailImageOnly(selectedDetailIdRef.current)
        }
      }
    }
    document.addEventListener('visibilitychange', onVisibilityChange)
    return () => document.removeEventListener('visibilitychange', onVisibilityChange)
  }, [refreshDetailImageOnly])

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
    try {
      await goodsApi.update(goodsId, { is_favorite: nextValue })
      if (favoriteOnly && !nextValue) {
        await fetchCollection()
      }
    } catch (err) {
      setItems((prev) => prev.map((it) => (it.id === goodsId ? { ...it, is_favorite: !nextValue } : it)))
      setSelectedDetail((prev) => (prev && prev.id === goodsId ? { ...prev, is_favorite: !nextValue } : prev))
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

  async function handleUpdate(goodsId: string, payload: GoodsEditPayload): Promise<boolean> {
    setMutating(true)
    try {
      const updated = await goodsApi.update(goodsId, payload)
      setSelectedDetail(updated)
      await fetchCollection()
      onToast('굿즈 정보가 수정되었습니다.')
      return true
    } catch (err) {
      setError(err instanceof Error ? err.message : '수정에 실패했습니다.')
      return false
    } finally {
      setMutating(false)
    }
  }

  async function handleReplaceImage(goodsId: string, blob: Blob, filename: string) {
    setMutating(true)
    setError(null)
    try {
      const updated = await goodsApi.replaceImage(goodsId, blob, filename)
      setSelectedDetail(updated)
      await fetchCollection()
      onToast('굿즈 사진이 교체되었습니다.')
    } catch (err) {
      setError(err instanceof Error ? err.message : '사진 교체에 실패했습니다.')
    } finally {
      setMutating(false)
    }
  }

  async function handleDelete(detail: GoodsDetail) {
    if (!window.confirm(`"${detail.name}" 굿즈를 컬렉션에서 삭제할까요?`)) return
    setMutating(true)
    try {
      await goodsApi.remove(detail.id)
      setSelectedDetail(null)
      await fetchCollection()
      onToast('굿즈가 삭제되었습니다.')
    } catch (err) {
      setError(err instanceof Error ? err.message : '삭제에 실패했습니다.')
    } finally {
      setMutating(false)
    }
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
        <GoodsDetailModal
          detail={selectedDetail}
          tags={tags}
          selectedTag={selectedTag}
          selectedIndex={selectedIndex}
          totalInPage={items.length}
          hasPrev={hasPrevItem}
          hasNext={hasNextItem}
          mutating={mutating}
          onClose={() => setSelectedDetail(null)}
          onNavigate={navigateDetail}
          onToggleFavorite={toggleFavorite}
          onSelectTagFilter={(tagName) => {
            setSelectedTag(tagName)
            setPage(1)
            setSelectedDetail(null)
          }}
          onUpdate={handleUpdate}
          onReplaceImage={handleReplaceImage}
          onDelete={handleDelete}
          onImageError={handleImageLoadError}
        />
      )}
    </div>
  )
}
