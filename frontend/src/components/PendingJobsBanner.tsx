import type { AnalysisPendingItem } from '../types/api'

interface PendingJobsBannerProps {
  items: AnalysisPendingItem[]
  onSelectJob: (jobId: string) => void
  onDiscardJob: (jobId: string) => void
}

export default function PendingJobsBanner({
  items,
  onSelectJob,
  onDiscardJob,
}: PendingJobsBannerProps) {
  if (items.length === 0) return null

  return (
    <div className="card">
      <div className="row space-between" style={{ marginBottom: 10 }}>
        <strong>저장하지 않은 분석 작업 ({items.length}건)</strong>
        <span className="muted">24시간 후 자동 정리됩니다</span>
      </div>
      <div className="row">
        {items.map((item) => (
          <div
            key={item.job_id}
            className="row"
            style={{
              border: '1px solid var(--border)',
              borderRadius: 10,
              padding: '4px 6px',
              background: '#fff',
              gap: 4,
            }}
          >
            <button
              type="button"
              className="btn btn-ghost"
              style={{ padding: '4px 6px', color: 'var(--text)' }}
              onClick={() => onSelectJob(item.job_id)}
            >
              <img
                src={item.image_url}
                alt=""
                style={{ width: 28, height: 28, borderRadius: 6, objectFit: 'cover' }}
              />
              <span>
                {item.status === 'SUCCEEDED'
                  ? '결과 확인하기'
                  : item.status === 'FAILED'
                    ? '실패 · 확인하기'
                    : '분석 진행 중'}
              </span>
            </button>
            <button
              type="button"
              className="btn btn-ghost"
              style={{ padding: '4px 8px', color: 'var(--muted)' }}
              title="이 분석 작업 취소"
              aria-label="이 분석 작업 취소"
              onClick={() => onDiscardJob(item.job_id)}
            >
              ×
            </button>
          </div>
        ))}
      </div>
    </div>
  )
}
