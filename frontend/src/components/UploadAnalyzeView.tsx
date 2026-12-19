import { useCallback, useEffect, useRef, useState, type ChangeEvent, type DragEvent, type FormEvent } from 'react'
import { ApiRequestError, analysesApi, goodsApi, tagsApi } from '../api/client'
import {
  CATEGORY_LABELS,
  GOODS_CATEGORIES,
  type AnalysisDetail,
  type AnalysisPendingItem,
  type GoodsCategory,
  type QuotaInfo,
  type TagItem,
} from '../types/api'
import {
  computeBlobSha256,
  cropImageBlob,
  resizeImageTo1024,
  transformImageBlob,
  type CropRectNormalized,
} from '../utils/imageResize'
import CameraModal from './CameraModal'
import ImageCropModal from './ImageCropModal'
import PendingJobsBanner from './PendingJobsBanner'
import UploadQueuePreview, { type QueuedImage } from './UploadQueuePreview'

const ACTIVE_JOB_STORAGE_KEY = 'gem_active_analysis_job_id'
const MAX_BATCH_FILES = 20

interface UploadAnalyzeViewProps {
  isActive: boolean
  quota: QuotaInfo | null
  onRefreshMe: () => Promise<void>
  onPendingCountChange: (count: number) => void
  onSavedToCollection: (goToCollection: boolean) => void
  onToast: (message: string) => void
}

export default function UploadAnalyzeView({
  isActive,
  quota,
  onRefreshMe,
  onPendingCountChange,
  onSavedToCollection,
  onToast,
}: UploadAnalyzeViewProps) {
  const fileInputRef = useRef<HTMLInputElement>(null)

  const [resizedQueue, setResizedQueue] = useState<QueuedImage[]>([])
  const resizedQueueRef = useRef<QueuedImage[]>([])
  const inFlightResizeCountRef = useRef(0)
  const [resizing, setResizing] = useState(false)
  const [transforming, setTransforming] = useState(false)
  const transformingRef = useRef(false)
  const [cropTargetId, setCropTargetId] = useState<string | null>(null)
  const [dragging, setDragging] = useState(false)
  const [cameraOpen, setCameraOpen] = useState(false)
  const [uploading, setUploading] = useState(false)
  const [uploadProgress, setUploadProgress] = useState<{ done: number; total: number } | null>(null)

  const [pendingItems, setPendingItems] = useState<AnalysisPendingItem[]>([])
  const [existingTags, setExistingTags] = useState<TagItem[]>([])
  const [activeJobId, setActiveJobId] = useState<string | null>(() =>
    sessionStorage.getItem(ACTIVE_JOB_STORAGE_KEY),
  )
  const [pollNonce, setPollNonce] = useState(0)
  const [detail, setDetail] = useState<AnalysisDetail | null>(null)
  const [manualMode, setManualMode] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // 저장 폼 state
  const [name, setName] = useState('')
  const [category, setCategory] = useState<GoodsCategory | ''>('')
  const [tags, setTags] = useState<string[]>([])
  const [tagInput, setTagInput] = useState('')
  const [memo, setMemo] = useState('')
  const [acquiredDate, setAcquiredDate] = useState('')
  const [acquiredPlace, setAcquiredPlace] = useState('')
  const [isFavorite, setIsFavorite] = useState(false)
  const [reviewCropRect, setReviewCropRect] = useState<CropRectNormalized | null>(null)
  const [reviewCropModalOpen, setReviewCropModalOpen] = useState(false)
  const [reviewImageDims, setReviewImageDims] = useState<{ width: number; height: number } | null>(null)
  const [saving, setSaving] = useState(false)
  const [retrying, setRetrying] = useState(false)
  const formPopulatedForJob = useRef<string | null>(null)
  const mountedRef = useRef(true)
  const resizeSeqRef = useRef(0)

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
    }
  }, [])

  // 미저장 분석 작업 목록 로드 (재접속·타 기기 복구용)
  const loadPending = useCallback(async (): Promise<AnalysisPendingItem[]> => {
    try {
      const res = await analysesApi.pending()
      setPendingItems(res.items)
      onPendingCountChange(res.items.length)
      return res.items
    } catch {
      return []
    }
  }, [onPendingCountChange])

  useEffect(() => {
    if (!isActive) return
    void loadPending()
    tagsApi
      .list()
      .then((res) => setExistingTags(res.items))
      .catch(() => {})
  }, [isActive, loadPending])

  // 등록 화면(배너)에 분석 진행 중인 작업이 있으면 2초마다 자동 갱신 (일시 오류 시에도 재시도 유지)
  const hasRunningPending = pendingItems.some(
    (item) => item.status === 'QUEUED' || item.status === 'PROCESSING',
  )
  useEffect(() => {
    if (!isActive || activeJobId || !hasRunningPending) return
    let cancelled = false
    let timer: number | undefined

    const tick = async () => {
      await loadPending()
      if (!cancelled) {
        timer = window.setTimeout(() => void tick(), 2000)
      }
    }

    timer = window.setTimeout(() => void tick(), 2000)
    return () => {
      cancelled = true
      if (timer) window.clearTimeout(timer)
    }
  }, [isActive, activeJobId, hasRunningPending, loadPending])

  // activeJobId 저장
  useEffect(() => {
    if (activeJobId) {
      sessionStorage.setItem(ACTIVE_JOB_STORAGE_KEY, activeJobId)
    } else {
      sessionStorage.removeItem(ACTIVE_JOB_STORAGE_KEY)
    }
  }, [activeJobId])

  // Short Polling (1.5초 간격)
  useEffect(() => {
    if (!activeJobId) {
      setDetail(null)
      return
    }

    let cancelled = false
    let timer: number | undefined

    async function poll() {
      if (!activeJobId) return
      try {
        const res = await analysesApi.detail(activeJobId)
        if (cancelled) return
        setDetail(res)
        setError(null)

        if (res.status === 'SUCCEEDED' && res.suggestion && formPopulatedForJob.current !== res.job_id) {
          formPopulatedForJob.current = res.job_id
          setName(res.suggestion.name)
          setCategory(
            res.suggestion.category === 'NEEDS_REVIEW'
              ? ''
              : (res.suggestion.category as GoodsCategory),
          )
          setTags(res.suggestion.tags)
          setMemo('')
          setAcquiredDate('')
          setAcquiredPlace(res.suggestion.acquired_place ?? '')
          setIsFavorite(false)
          setReviewCropRect(res.suggestion.suggested_crop ?? null)
          setReviewCropModalOpen(false)
          setReviewImageDims(null)
          setManualMode(false)
          void loadPending()
        } else if (res.status === 'QUEUED' || res.status === 'PROCESSING') {
          timer = window.setTimeout(() => void poll(), 1500)
        } else if (res.status === 'FAILED') {
          void onRefreshMe()
          void loadPending()
        } else if (res.status === 'SAVED') {
          void loadPending()
        }
      } catch (err) {
        if (cancelled) return
        if (err instanceof ApiRequestError && err.status === 404) {
          setActiveJobId(null)
          setDetail(null)
        } else {
          setError(err instanceof Error ? err.message : '분석 상태를 불러오지 못했습니다. 자동으로 다시 확인합니다...')
          // 일시적 네트워크/5xx 오류 시 폴링을 영구 중단하지 않고 3초 백오프로 재시도
          timer = window.setTimeout(() => void poll(), 3000)
        }
      }
    }

    void poll()
    return () => {
      cancelled = true
      if (timer) window.clearTimeout(timer)
    }
  }, [activeJobId, pollNonce])

  useEffect(() => {
    resizedQueueRef.current = resizedQueue
  }, [resizedQueue])

  useEffect(() => {
    return () => {
      for (const item of resizedQueueRef.current) {
        URL.revokeObjectURL(item.previewUrl)
      }
    }
  }, [])

  const processSelectedFiles = useCallback(
    async (files: File[]) => {
      if (files.length === 0) return
      const currentCount = resizedQueueRef.current.length + inFlightResizeCountRef.current
      const available = MAX_BATCH_FILES - currentCount
      if (available <= 0) {
        onToast(`한 번에 최대 ${MAX_BATCH_FILES}장까지 대기열에 올릴 수 있습니다.`)
        return
      }
      const targets = files.slice(0, available)
      if (files.length > available) {
        onToast(`한 번에 최대 ${MAX_BATCH_FILES}장까지 선택할 수 있어요.`)
      }

      // 동시 드롭/붙여넣기 시 최대 5장 상한을 넘지 않도록 슬롯을 동기적으로 예약
      inFlightResizeCountRef.current += targets.length
      const seq = ++resizeSeqRef.current
      setError(null)
      setResizing(true)
      const added: QueuedImage[] = []
      try {
        for (const file of targets) {
          const next = await resizeImageTo1024(file)
          if (!mountedRef.current) {
            URL.revokeObjectURL(next.previewUrl)
            for (const a of added) URL.revokeObjectURL(a.previewUrl)
            return
          }
          let duplicateGoods: { id: string; name: string } | null = null
          const sha256 = await computeBlobSha256(next.blob)
          if (sha256) {
            try {
              const dupRes = await analysesApi.checkDuplicate(sha256)
              if (dupRes.exists && dupRes.goods) {
                duplicateGoods = { id: dupRes.goods.id, name: dupRes.goods.name }
              }
            } catch {
              // 사전 중복 체크 실패는 업로드를 막지 않음
            }
          }
          added.push({
            ...next,
            id: crypto.randomUUID(),
            idempotencyKey: crypto.randomUUID(),
            duplicateGoods,
          })
        }
        setResizedQueue((prev) => {
          const room = Math.max(0, MAX_BATCH_FILES - prev.length)
          const accepted = added.slice(0, room)
          for (const dropped of added.slice(room)) {
            URL.revokeObjectURL(dropped.previewUrl)
          }
          return [...prev, ...accepted]
        })
      } catch (err) {
        for (const a of added) URL.revokeObjectURL(a.previewUrl)
        if (mountedRef.current && seq === resizeSeqRef.current) {
          setError(err instanceof Error ? err.message : '이미지 처리에 실패했습니다.')
        }
      } finally {
        inFlightResizeCountRef.current = Math.max(0, inFlightResizeCountRef.current - targets.length)
        if (mountedRef.current && inFlightResizeCountRef.current === 0) {
          setResizing(false)
        }
      }
    },
    [onToast],
  )

  function removeQueuedImage(id: string) {
    setResizedQueue((prev) => {
      const target = prev.find((item) => item.id === id)
      if (target) URL.revokeObjectURL(target.previewUrl)
      return prev.filter((item) => item.id !== id)
    })
  }

  function clearQueuedImages() {
    setResizedQueue((prev) => {
      for (const item of prev) URL.revokeObjectURL(item.previewUrl)
      return []
    })
  }

  async function handleTransformQueuedImage(
    id: string,
    options: { rotateDeg?: 90 | -90; squareCrop?: boolean },
  ) {
    if (transformingRef.current || uploading) return
    const target = resizedQueueRef.current.find((item) => item.id === id)
    if (!target) return
    transformingRef.current = true
    setTransforming(true)
    setError(null)
    try {
      const updated = await transformImageBlob(
        target.blob,
        target.filename,
        target.originalSizeBytes,
        options,
      )
      if (!mountedRef.current) {
        URL.revokeObjectURL(updated.previewUrl)
        return
      }
      let duplicateGoods: { id: string; name: string } | null = null
      const sha256 = await computeBlobSha256(updated.blob)
      if (sha256) {
        try {
          const dupRes = await analysesApi.checkDuplicate(sha256)
          if (dupRes.exists && dupRes.goods) {
            duplicateGoods = { id: dupRes.goods.id, name: dupRes.goods.name }
          }
        } catch {
          // ignore
        }
      }
      setResizedQueue((prev) =>
        prev.map((item) => {
          if (item.id !== id) return item
          URL.revokeObjectURL(item.previewUrl)
          return {
            ...updated,
            id: item.id,
            idempotencyKey: crypto.randomUUID(),
            duplicateGoods,
          }
        }),
      )
    } catch (err) {
      setError(err instanceof Error ? err.message : '이미지 편집에 실패했습니다.')
    } finally {
      transformingRef.current = false
      if (mountedRef.current) {
        setTransforming(false)
      }
    }
  }

  async function handleCropQueuedImage(id: string, rect: CropRectNormalized) {
    setCropTargetId(null)
    if (transformingRef.current || uploading) return
    const target = resizedQueueRef.current.find((item) => item.id === id)
    if (!target) return
    transformingRef.current = true
    setTransforming(true)
    setError(null)
    try {
      const updated = await cropImageBlob(
        target.blob,
        target.filename,
        target.originalSizeBytes,
        rect,
      )
      if (!mountedRef.current) {
        URL.revokeObjectURL(updated.previewUrl)
        return
      }
      let duplicateGoods: { id: string; name: string } | null = null
      const sha256 = await computeBlobSha256(updated.blob)
      if (sha256) {
        try {
          const dupRes = await analysesApi.checkDuplicate(sha256)
          if (dupRes.exists && dupRes.goods) {
            duplicateGoods = { id: dupRes.goods.id, name: dupRes.goods.name }
          }
        } catch {
          // ignore
        }
      }
      setResizedQueue((prev) =>
        prev.map((item) => {
          if (item.id !== id) return item
          URL.revokeObjectURL(item.previewUrl)
          return {
            ...updated,
            id: item.id,
            idempotencyKey: crypto.randomUUID(),
            duplicateGoods,
          }
        }),
      )
    } catch (err) {
      setError(err instanceof Error ? err.message : '이미지 자르기에 실패했습니다.')
    } finally {
      transformingRef.current = false
      if (mountedRef.current) {
        setTransforming(false)
      }
    }
  }

  // 클립보드 붙여넣기(Ctrl+V) 업로드 지원 (등록 탭 활성 상태에서만 동작)
  useEffect(() => {
    if (!isActive || activeJobId) return
    function handlePaste(e: ClipboardEvent) {
      const items = e.clipboardData?.items
      if (!items) return
      const pastedFiles: File[] = []
      for (const item of items) {
        if (item.type.startsWith('image/')) {
          const file = item.getAsFile()
          if (file) pastedFiles.push(file)
        }
      }
      if (pastedFiles.length > 0) {
        e.preventDefault()
        void processSelectedFiles(pastedFiles)
        onToast('클립보드 이미지를 불러왔습니다.')
      }
    }
    window.addEventListener('paste', handlePaste)
    return () => window.removeEventListener('paste', handlePaste)
  }, [isActive, activeJobId, processSelectedFiles, onToast])

  function handleFileSelect(e: ChangeEvent<HTMLInputElement>) {
    const files = Array.from(e.target.files ?? [])
    e.target.value = ''
    if (files.length === 0) return
    void processSelectedFiles(files)
  }

  function handleDrop(e: DragEvent<HTMLDivElement>) {
    e.preventDefault()
    setDragging(false)
    const files = Array.from(e.dataTransfer.files ?? []).filter((f) => f.type.startsWith('image/'))
    if (files.length > 0) {
      void processSelectedFiles(files)
    }
  }

  async function handleRequestAnalysis() {
    if (resizedQueue.length === 0 || transformingRef.current || resizing) return
    setError(null)
    setUploading(true)
    const snapshot = [...resizedQueue]
    setUploadProgress({ done: 0, total: snapshot.length })

    let firstCreatedJobId: string | null = null
    const succeededIds = new Set<string>()
    let failedMessage: string | null = null

    try {
      for (let i = 0; i < snapshot.length; i++) {
        const item = snapshot[i]
        try {
          const created = await analysesApi.create(item.blob, item.filename, item.idempotencyKey)
          succeededIds.add(item.id)
          if (!firstCreatedJobId) firstCreatedJobId = created.job_id
          setUploadProgress({ done: i + 1, total: snapshot.length })
        } catch (err) {
          if (err instanceof ApiRequestError) {
            if (err.status === 429 && err.retryAfterSeconds) {
              failedMessage = `${err.message} (${err.retryAfterSeconds}초 후 재시도)`
            } else {
              failedMessage = err.message
            }
          } else {
            failedMessage = '분석 요청에 실패했습니다.'
          }
          break
        }
      }

      if (succeededIds.size > 0) {
        setResizedQueue((prev) => {
          for (const item of prev) {
            if (succeededIds.has(item.id)) URL.revokeObjectURL(item.previewUrl)
          }
          return prev.filter((item) => !succeededIds.has(item.id))
        })
        await Promise.all([onRefreshMe().catch(() => {}), loadPending()])
      }

      if (failedMessage) {
        setError(
          succeededIds.size > 0
            ? `${succeededIds.size}장은 요청되었으나, 나머지 요청 중 오류가 발생했습니다: ${failedMessage}`
            : failedMessage,
        )
      } else if (firstCreatedJobId) {
        // 진행 중 화면에 묶어두지 않고 굿즈 등록 화면 유지 (상단 배너에서 완료 시 바로 확인)
        onToast(
          succeededIds.size > 1
            ? `${succeededIds.size}장 분석을 시작했어요.`
            : '분석을 시작했어요. 완료되면 위 목록에서 확인할 수 있습니다.',
        )
      }
    } finally {
      setUploading(false)
      setUploadProgress(null)
    }
  }

  async function handleRetry() {
    if (!detail) return
    setError(null)
    setRetrying(true)
    try {
      await analysesApi.retry(detail.job_id)
      formPopulatedForJob.current = null
      setManualMode(false)
      setDetail({ ...detail, status: 'QUEUED', error: null })
      // 쿼터 갱신 실패와 무관하게 Polling은 반드시 재시작 (화면 깜빡임 없이 pollNonce 증가)
      void onRefreshMe().catch(() => {})
      setPollNonce((n) => n + 1)
    } catch (err) {
      setError(err instanceof Error ? err.message : '재시도에 실패했습니다.')
    } finally {
      setRetrying(false)
    }
  }

  function addTag() {
    const cleaned = tagInput.trim().replace(/\s+/g, ' ').toLowerCase()
    if (!cleaned || tags.includes(cleaned) || tags.length >= 10) return
    setTags([...tags, cleaned])
    setTagInput('')
  }

  async function saveGoods(stayInUpload: boolean) {
    if (!detail) return
    if (!name.trim()) {
      setError('굿즈 이름을 입력해 주세요.')
      return
    }
    if (!category) {
      setError('저장하기 전에 굿즈 종류를 선택해 주세요.')
      return
    }
    setError(null)
    setSaving(true)
    try {
      await goodsApi.create({
        analysis_job_id: detail.job_id,
        name: name.trim(),
        category,
        features: [],
        tags,
        memo: memo.trim() || null,
        acquired_date: acquiredDate || null,
        acquired_place: acquiredPlace.trim() || null,
        is_favorite: isFavorite,
        crop_rect: reviewCropRect,
      })
      formPopulatedForJob.current = null
      setManualMode(false)
      setReviewCropRect(null)
      setReviewCropModalOpen(false)
      setReviewImageDims(null)
      const remaining = await loadPending()
      onSavedToCollection(!stayInUpload)

      if (stayInUpload) {
        if (remaining.length > 0) {
          setActiveJobId(remaining[0].job_id)
          onToast(`컬렉션에 저장했습니다! 남은 분석 작업(${remaining.length}건)을 이어서 확인합니다.`)
        } else {
          setActiveJobId(null)
          setDetail(null)
          onToast('컬렉션에 저장했습니다! 다음 굿즈를 등록해 보세요.')
        }
      } else {
        setActiveJobId(null)
        setDetail(null)
        onToast('컬렉션에 저장되었습니다!')
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : '굿즈 저장에 실패했습니다.')
    } finally {
      setSaving(false)
    }
  }

  function handleSaveGoods(e: FormEvent) {
    e.preventDefault()
    void saveGoods(false)
  }

  function resetToUpload() {
    setActiveJobId(null)
    setDetail(null)
    setManualMode(false)
    setReviewCropRect(null)
    setReviewCropModalOpen(false)
    setReviewImageDims(null)
    setError(null)
    formPopulatedForJob.current = null
  }

  async function handleDiscardJob(jobId: string) {
    setError(null)
    try {
      await analysesApi.remove(jobId)
      if (activeJobId === jobId) {
        resetToUpload()
      }
      await loadPending()
      onToast('분석 작업이 취소되었습니다.')
    } catch (err) {
      setError(err instanceof Error ? err.message : '분석 작업 취소에 실패했습니다.')
    }
  }

  const showEditForm =
    detail && (detail.status === 'SUCCEEDED' || (detail.status === 'FAILED' && manualMode))

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      {error && <div className="alert alert-error">{error}</div>}

      {/* 재접속·타 기기 미저장 작업 복구 배너 */}
      {!activeJobId && (
        <PendingJobsBanner
          items={pendingItems}
          onSelectJob={(jobId) => {
            formPopulatedForJob.current = null
            setManualMode(false)
            setReviewCropRect(null)
            setReviewCropModalOpen(false)
            setReviewImageDims(null)
            setActiveJobId(jobId)
          }}
          onDiscardJob={(jobId) => void handleDiscardJob(jobId)}
        />
      )}

      {/* 1) 촬영 / 업로드 화면 */}
      {!activeJobId && (
        <div className="card">
          <div className="row space-between" style={{ marginBottom: 12 }}>
            <h2 style={{ margin: 0, fontSize: '1.15rem' }}>굿즈 사진 등록</h2>
            {quota && (
              <span className="muted">
                오늘 남은 분석 횟수: <strong>{quota.daily_remaining}</strong> / {quota.daily_limit}
              </span>
            )}
          </div>
          <p className="muted" style={{ marginTop: 0 }}>
            굿즈 사진을 올리면 AI가 이름·종류·태그를 자동으로 정리해 드립니다. 한 번에 최대 {MAX_BATCH_FILES}장까지 등록할 수 있어요.
          </p>

          <input
            ref={fileInputRef}
            type="file"
            accept="image/webp,image/jpeg,image/png"
            multiple
            hidden
            onChange={handleFileSelect}
          />

          <div
            className={`dropzone ${dragging ? 'dropzone-active' : ''}`}
            onDragOver={(e) => {
              e.preventDefault()
              setDragging(true)
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={handleDrop}
          >
            <p style={{ margin: '0 0 12px', fontWeight: 600 }}>
              사진을 끌어다 놓거나 붙여넣으세요
            </p>
            <div className="row" style={{ justifyContent: 'center' }}>
              <button
                type="button"
                className="btn btn-primary"
                disabled={resizing || uploading || resizedQueue.length >= MAX_BATCH_FILES}
                onClick={() => setCameraOpen(true)}
              >
                카메라 촬영
              </button>
              <button
                type="button"
                className="btn"
                disabled={resizing || uploading}
                onClick={() => fileInputRef.current?.click()}
              >
                앨범에서 선택
              </button>
            </div>
          </div>

          {resizing && <p className="muted">사진 준비 중...</p>}

          <UploadQueuePreview
            queue={resizedQueue}
            maxBatchFiles={MAX_BATCH_FILES}
            resizing={resizing}
            transforming={transforming}
            uploading={uploading}
            uploadProgress={uploadProgress}
            onAddMore={() => fileInputRef.current?.click()}
            onClearAll={clearQueuedImages}
            onRemoveItem={removeQueuedImage}
            onTransformItem={(id, opts) => void handleTransformQueuedImage(id, opts)}
            onOpenCrop={(id) => setCropTargetId(id)}
            onRequestAnalysis={() => void handleRequestAnalysis()}
          />
        </div>
      )}

      {/* 2) 분석 진행 중 (Short Polling) */}
      {detail && (detail.status === 'QUEUED' || detail.status === 'PROCESSING') && (
        <div className="card">
          <div className="two-col">
            {detail.image_url && (
              <img
                src={detail.image_url}
                alt="업로드된 굿즈"
                style={{ width: '100%', borderRadius: 12, border: '1px solid var(--border)' }}
              />
            )}
            <div>
              <h2 style={{ marginTop: 0 }}>
                {detail.status === 'QUEUED' ? '분석을 준비하고 있어요...' : 'AI가 굿즈를 살펴보고 있어요...'}
              </h2>
              <p className="muted">
                다른 화면을 둘러보셔도 분석은 계속 진행됩니다.
              </p>
              <div className="row">
                <button type="button" className="btn" onClick={resetToUpload}>
                  나중에 보기
                </button>
                <button
                  type="button"
                  className="btn btn-ghost"
                  style={{ color: 'var(--danger)' }}
                  onClick={() => void handleDiscardJob(detail.job_id)}
                >
                  분석 취소
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* 3) 분석 실패 안내 + 재시도 / 직접 입력 저장 */}
      {detail && detail.status === 'FAILED' && !manualMode && (
        <div className="card">
          <div className="two-col">
            {detail.image_url && (
              <img
                src={detail.image_url}
                alt="업로드된 굿즈"
                style={{ width: '100%', borderRadius: 12, border: '1px solid var(--border)' }}
              />
            )}
            <div>
              <div className="alert alert-error">
                <strong>분석에 실패했습니다.</strong>
                <div style={{ marginTop: 4 }}>{detail.error?.message || '잠시 후 다시 시도해 주세요.'}</div>
              </div>
              <div className="row">
                {detail.error?.retryable && (
                  <button
                    type="button"
                    className="btn btn-primary"
                    disabled={retrying}
                    onClick={handleRetry}
                  >
                    {retrying ? '재시도 요청 중...' : 'AI 분석 다시 시도'}
                  </button>
                )}
                <button
                  type="button"
                  className="btn"
                  onClick={() => {
                    setName('')
                    setCategory('')
                    setTags([])
                    setMemo('')
                    setAcquiredDate('')
                    setAcquiredPlace('')
                    setIsFavorite(false)
                    setManualMode(true)
                  }}
                >
                  직접 입력하기
                </button>
                <button type="button" className="btn btn-ghost" onClick={() => void handleDiscardJob(detail.job_id)}>
                  삭제
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* 4) 만료 또는 이미 저장된 작업 */}
      {detail && (detail.status === 'EXPIRING' || detail.status === 'EXPIRED' || detail.status === 'SAVED') && (
        <div className="card">
          <p style={{ marginTop: 0 }}>
            {detail.status === 'SAVED'
              ? '이미 컬렉션에 저장 완료된 분석 작업입니다.'
              : '만료되어 이미지가 정리된 분석 작업입니다. 사진을 다시 업로드해 주세요.'}
          </p>
          <button type="button" className="btn btn-primary" onClick={resetToUpload}>
            새 굿즈 등록하기
          </button>
        </div>
      )}

      {/* 5) AI 제안 확인·수정 및 최종 저장 폼 */}
      {showEditForm && detail && (
        <div className="card">
          <div className="row space-between" style={{ marginBottom: 14 }}>
            <h2 style={{ margin: 0, fontSize: '1.15rem' }}>
              {manualMode ? '직접 입력해서 저장' : '분석 결과 확인'}
            </h2>
            <div className="row">
              <button type="button" className="btn btn-ghost" onClick={resetToUpload}>
                나중에 보기
              </button>
              <button
                type="button"
                className="btn btn-ghost"
                style={{ color: 'var(--danger)' }}
                onClick={() => void handleDiscardJob(detail.job_id)}
              >
                삭제
              </button>
            </div>
          </div>

          <div className="two-col">
            {detail.image_url && (
              <div>
                {reviewCropRect && reviewImageDims ? (
                  <div
                    style={{
                      position: 'relative',
                      width: '100%',
                      aspectRatio: `${(reviewCropRect.width * reviewImageDims.width) / (reviewCropRect.height * reviewImageDims.height)}`,
                      overflow: 'hidden',
                      borderRadius: 12,
                      border: '1px solid var(--border)',
                    }}
                  >
                    <img
                      src={detail.image_url}
                      alt="분석 대상 굿즈 (크롭 미리보기)"
                      style={{
                        position: 'absolute',
                        width: `${(1 / reviewCropRect.width) * 100}%`,
                        height: `${(1 / reviewCropRect.height) * 100}%`,
                        left: `${-(reviewCropRect.x / reviewCropRect.width) * 100}%`,
                        top: `${-(reviewCropRect.y / reviewCropRect.height) * 100}%`,
                        maxWidth: 'none',
                        display: 'block',
                      }}
                    />
                  </div>
                ) : (
                  <img
                    src={detail.image_url}
                    alt="분석 대상 굿즈"
                    onLoad={(e) => {
                      const el = e.currentTarget
                      if (el.naturalWidth && el.naturalHeight) {
                        setReviewImageDims({ width: el.naturalWidth, height: el.naturalHeight })
                      }
                    }}
                    style={{ width: '100%', borderRadius: 12, border: '1px solid var(--border)', display: 'block' }}
                  />
                )}
                {reviewCropRect && (
                  <div className="alert alert-info" style={{ padding: '7px 10px', fontSize: '0.82rem', marginTop: 8, marginBottom: 8 }}>
                    ✨ AI가 굿즈 중심으로 크롭을 제안했어요.
                  </div>
                )}
                <div className="row" style={{ marginTop: 8 }}>
                  <button
                    type="button"
                    className="btn"
                    style={{ padding: '5px 10px', fontSize: '0.82rem' }}
                    disabled={saving || !reviewImageDims}
                    onClick={() => setReviewCropModalOpen(true)}
                  >
                    {reviewCropRect ? '✂️ 영역 조정' : '✂️ 영역 자르기'}
                  </button>
                  {reviewCropRect ? (
                    <button
                      type="button"
                      className="btn btn-ghost"
                      style={{ padding: '5px 10px', fontSize: '0.82rem' }}
                      disabled={saving}
                      onClick={() => setReviewCropRect(null)}
                    >
                      ↩ 원본으로
                    </button>
                  ) : (
                    detail.suggestion?.suggested_crop && (
                      <button
                        type="button"
                        className="btn btn-ghost"
                        style={{ padding: '5px 10px', fontSize: '0.82rem' }}
                        disabled={saving}
                        onClick={() => setReviewCropRect(detail.suggestion?.suggested_crop ?? null)}
                      >
                        ✨ AI 추천 크롭
                      </button>
                    )
                  )}
                </div>
              </div>
            )}

            <form onSubmit={handleSaveGoods}>
              {detail.suggestion?.needs_review && !manualMode && (
                <div className="alert alert-warn">
                  <strong>확인 필요</strong>
                  <div style={{ marginTop: 4 }}>{detail.suggestion.review_reason}</div>
                  {detail.suggestion.category_candidates.filter((c) => c !== 'NEEDS_REVIEW').length > 0 && (
                    <div className="row" style={{ marginTop: 10 }}>
                      <span style={{ fontSize: '0.82rem' }}>유력 후보:</span>
                      {detail.suggestion.category_candidates
                        .filter((c): c is GoodsCategory => c !== 'NEEDS_REVIEW')
                        .map((cand) => (
                          <button
                            key={cand}
                            type="button"
                            className={`btn ${category === cand ? 'btn-primary' : ''}`}
                            style={{ padding: '4px 10px', fontSize: '0.82rem' }}
                            onClick={() => setCategory(cand)}
                          >
                            {CATEGORY_LABELS[cand]}
                          </button>
                        ))}
                    </div>
                  )}
                </div>
              )}

              <div className="field">
                <label htmlFor="goods-name">굿즈 이름 *</label>
                <input
                  id="goods-name"
                  className="input"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  required
                  maxLength={100}
                  placeholder="예: 오사카 고양이 아크릴 키링"
                />
              </div>

              <div className="field">
                <label htmlFor="goods-category">종류 *</label>
                <select
                  id="goods-category"
                  className="select"
                  value={category}
                  onChange={(e) => setCategory(e.target.value as GoodsCategory | '')}
                  required
                >
                  <option value="">종류를 선택해 주세요</option>
                  {GOODS_CATEGORIES.map((cat) => (
                    <option key={cat} value={cat}>
                      {CATEGORY_LABELS[cat]}
                    </option>
                  ))}
                </select>
              </div>

              <div className="field">
                <label>태그 (최대 10개)</label>
                <div className="chip-list" style={{ marginBottom: 6 }}>
                  {tags.map((t) => (
                    <span key={t} className="chip">
                      #{t}
                      <button
                        type="button"
                        onClick={() => setTags(tags.filter((x) => x !== t))}
                        style={{ border: 'none', background: 'none', cursor: 'pointer', padding: 0 }}
                        aria-label={`${t} 삭제`}
                      >
                        ×
                      </button>
                    </span>
                  ))}
                </div>
                <div className="row">
                  <input
                    className="input"
                    list="gem-existing-tags"
                    style={{ flex: 1 }}
                    value={tagInput}
                    onChange={(e) => setTagInput(e.target.value)}
                    placeholder="태그 입력 후 Enter"
                    maxLength={40}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' && !e.nativeEvent.isComposing && tagInput.trim()) {
                        e.preventDefault()
                        addTag()
                      }
                    }}
                  />
                  <datalist id="gem-existing-tags">
                    {existingTags
                      .filter((t) => !tags.includes(t.name))
                      .map((t) => (
                        <option key={t.id} value={t.name} />
                      ))}
                  </datalist>
                  <button type="button" className="btn" onClick={addTag} disabled={tags.length >= 10}>
                    추가
                  </button>
                </div>
                {existingTags.filter((t) => !tags.includes(t.name)).length > 0 && (
                  <div className="chip-list" style={{ marginTop: 6 }}>
                    <span className="muted" style={{ fontSize: '0.78rem' }}>
                      내 태그:
                    </span>
                    {existingTags
                      .filter((t) => !tags.includes(t.name))
                      .slice(0, 8)
                      .map((t) => (
                        <button
                          key={t.id}
                          type="button"
                          className="chip chip-clickable"
                          style={{ fontSize: '0.76rem', padding: '2px 8px' }}
                          disabled={tags.length >= 10}
                          onClick={() => {
                            if (tags.length < 10 && !tags.includes(t.name)) {
                              setTags([...tags, t.name])
                            }
                          }}
                        >
                          + {t.name}
                        </button>
                      ))}
                  </div>
                )}
              </div>

              <div className="form-two-col">
                <div className="field">
                  <label htmlFor="goods-acquired-date">획득일 (선택)</label>
                  <input
                    id="goods-acquired-date"
                    type="date"
                    className="input"
                    value={acquiredDate}
                    onChange={(e) => setAcquiredDate(e.target.value)}
                  />
                </div>
                <div className="field">
                  <label htmlFor="goods-acquired-place">획득 장소 (선택)</label>
                  <input
                    id="goods-acquired-place"
                    className="input"
                    value={acquiredPlace}
                    onChange={(e) => setAcquiredPlace(e.target.value)}
                    placeholder="예: 교토 기요미즈데라"
                    maxLength={200}
                  />
                </div>
              </div>

              <div className="field">
                <label htmlFor="goods-memo">메모 (선택)</label>
                <textarea
                  id="goods-memo"
                  className="textarea"
                  rows={2}
                  value={memo}
                  onChange={(e) => setMemo(e.target.value)}
                  placeholder="구매 계기나 기억해 두고 싶은 내용"
                  maxLength={2000}
                />
              </div>

              <div className="field">
                <label className="favorite-toggle-label">
                  <input
                    type="checkbox"
                    checked={isFavorite}
                    onChange={(e) => setIsFavorite(e.target.checked)}
                  />
                  <span>♥ 즐겨찾기에 추가</span>
                </label>
              </div>

              <div className="save-actions">
                <button type="submit" className="btn btn-primary" style={{ flex: 1 }} disabled={saving}>
                  {saving ? '저장 중...' : '컬렉션에 저장하기'}
                </button>
                <button
                  type="button"
                  className="btn"
                  style={{ flex: 1 }}
                  disabled={saving}
                  onClick={() => void saveGoods(true)}
                >
                  {pendingItems.filter((p) => p.job_id !== detail.job_id).length > 0
                    ? `저장하고 다음 보기 (${pendingItems.filter((p) => p.job_id !== detail.job_id).length})`
                    : '저장하고 계속 등록'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {cameraOpen && (
        <CameraModal
          maxCaptures={Math.max(1, MAX_BATCH_FILES - resizedQueue.length)}
          onComplete={(files) => {
            setCameraOpen(false)
            void processSelectedFiles(files)
          }}
          onClose={() => setCameraOpen(false)}
        />
      )}

      {cropTargetId && (() => {
        const cropTarget = resizedQueue.find((item) => item.id === cropTargetId)
        if (!cropTarget) return null
        return (
          <ImageCropModal
            imageUrl={cropTarget.previewUrl}
            imageWidth={cropTarget.width}
            imageHeight={cropTarget.height}
            onApply={(rect) => void handleCropQueuedImage(cropTarget.id, rect)}
            onClose={() => setCropTargetId(null)}
          />
        )
      })()}

      {reviewCropModalOpen && detail?.image_url && reviewImageDims && (
        <ImageCropModal
          imageUrl={detail.image_url}
          imageWidth={reviewImageDims.width}
          imageHeight={reviewImageDims.height}
          initialRect={reviewCropRect}
          onApply={(rect) => {
            setReviewCropRect(rect)
            setReviewCropModalOpen(false)
          }}
          onClose={() => setReviewCropModalOpen(false)}
        />
      )}
    </div>
  )
}
