import type { ResizedImageResult } from '../utils/imageResize'

export interface QueuedImage extends ResizedImageResult {
  id: string
  idempotencyKey: string
  duplicateGoods?: { id: string; name: string } | null
}

function formatKb(bytes: number): string {
  return `${Math.round(bytes / 1024)} KB`
}

interface UploadQueuePreviewProps {
  queue: QueuedImage[]
  maxBatchFiles: number
  resizing: boolean
  transforming: boolean
  uploading: boolean
  uploadProgress: { done: number; total: number } | null
  onAddMore: () => void
  onClearAll: () => void
  onRemoveItem: (id: string) => void
  onTransformItem: (id: string, options: { rotateDeg?: 90 | -90; squareCrop?: boolean }) => void
  onOpenCrop: (id: string) => void
  onRequestAnalysis: () => void
}

export default function UploadQueuePreview({
  queue,
  maxBatchFiles,
  resizing,
  transforming,
  uploading,
  uploadProgress,
  onAddMore,
  onClearAll,
  onRemoveItem,
  onTransformItem,
  onOpenCrop,
  onRequestAnalysis,
}: UploadQueuePreviewProps) {
  if (queue.length === 0) return null

  if (queue.length === 1) {
    const item = queue[0]
    return (
      <div className="two-col" style={{ marginTop: 12 }}>
        <img
          src={item.previewUrl}
          alt="미리보기"
          style={{ width: '100%', borderRadius: 12, border: '1px solid var(--border)' }}
        />
        <div>
          <p style={{ marginTop: 0 }}>
            <strong>최적화 완료</strong>
          </p>
          {item.duplicateGoods && (
            <div className="alert alert-warn" style={{ padding: '8px 12px', fontSize: '0.85rem' }}>
              이미 컬렉션에 동일한 사진이 등록되어 있습니다: <strong>{item.duplicateGoods.name}</strong>
            </div>
          )}
          <p className="muted">
            해상도: {item.width} × {item.height}px
            <br />
            용량: {formatKb(item.originalSizeBytes)} → <strong>{formatKb(item.resizedSizeBytes)}</strong>
          </p>
          <div className="row" style={{ marginBottom: 12 }}>
            <button
              type="button"
              className="btn"
              style={{ padding: '5px 10px', fontSize: '0.84rem' }}
              disabled={uploading || transforming}
              onClick={() => onTransformItem(item.id, { rotateDeg: 90 })}
            >
              ↻ 90° 회전
            </button>
            <button
              type="button"
              className="btn"
              style={{ padding: '5px 10px', fontSize: '0.84rem' }}
              disabled={uploading || transforming}
              onClick={() => onOpenCrop(item.id)}
            >
              ✂️ 영역 자르기
            </button>
          </div>
          <div className="row" style={{ marginTop: 12 }}>
            <button
              type="button"
              className="btn btn-primary"
              disabled={uploading || transforming || resizing}
              onClick={onRequestAnalysis}
            >
              {uploading ? '업로드 및 분석 요청 중...' : transforming ? '이미지 편집 중...' : 'AI 분석 요청하기'}
            </button>
            <button
              type="button"
              className="btn"
              disabled={uploading || transforming || queue.length >= maxBatchFiles}
              onClick={onAddMore}
            >
              + 사진 추가
            </button>
            <button
              type="button"
              className="btn btn-ghost"
              disabled={uploading || transforming}
              onClick={onClearAll}
            >
              초기화
            </button>
          </div>
        </div>
      </div>
    )
  }

  return (
    <div style={{ marginTop: 14 }}>
      <div className="row space-between" style={{ marginBottom: 10 }}>
        <strong>
          업로드 대기 ({queue.length} / {maxBatchFiles}장)
        </strong>
        <div className="row">
          <button
            type="button"
            className="btn"
            disabled={uploading || transforming || queue.length >= maxBatchFiles}
            onClick={onAddMore}
          >
            + 사진 추가
          </button>
          <button
            type="button"
            className="btn btn-ghost"
            disabled={uploading || transforming}
            onClick={onClearAll}
          >
            전체 지우기
          </button>
        </div>
      </div>

      <div className="batch-grid">
        {queue.map((item) => (
          <div key={item.id} className="batch-thumb-card">
            <img src={item.previewUrl} alt={item.filename} className="batch-thumb-img" />
            <button
              type="button"
              className="batch-rotate-btn"
              disabled={uploading || transforming}
              aria-label="90도 회전"
              title="90도 회전"
              onClick={() => onTransformItem(item.id, { rotateDeg: 90 })}
            >
              ↻
            </button>
            <button
              type="button"
              className="batch-crop-btn"
              disabled={uploading || transforming}
              aria-label="영역 자르기"
              title="영역 자르기"
              onClick={() => onOpenCrop(item.id)}
            >
              ✂
            </button>
            <button
              type="button"
              className="batch-remove-btn"
              disabled={uploading || transforming}
              aria-label="사진 제거"
              onClick={() => onRemoveItem(item.id)}
            >
              ×
            </button>
            <div className="batch-thumb-meta">
              {item.duplicateGoods ? (
                <span style={{ color: 'var(--warn-text)', fontWeight: 700 }} title={`중복: ${item.duplicateGoods.name}`}>
                  중복 사진
                </span>
              ) : (
                formatKb(item.resizedSizeBytes)
              )}
            </div>
          </div>
        ))}
      </div>

      <div className="row" style={{ marginTop: 14 }}>
        <button
          type="button"
          className="btn btn-primary"
          disabled={uploading || transforming || resizing}
          onClick={onRequestAnalysis}
        >
          {uploading && uploadProgress
            ? `업로드 중 (${uploadProgress.done}/${uploadProgress.total})...`
            : transforming
              ? '이미지 편집 중...'
              : `${queue.length}장 한꺼번에 AI 분석 요청`}
        </button>
      </div>
    </div>
  )
}
