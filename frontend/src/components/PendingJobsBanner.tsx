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

  const succeededItems = items.filter((item) => item.status === 'SUCCEEDED')
  const runningCount = items.filter((item) => item.status === 'QUEUED' || item.status === 'PROCESSING').length

  return (
    <div className="card">
      <div className="row space-between" style={{ marginBottom: 10, gap: 8 }}>
        <div>
          <strong>확인 대기 중인 분석 ({items.length}건)</strong>
          {runningCount > 0 && (
            <span className="muted" style={{ marginLeft: 8, fontSize: '0.84rem' }}>
              분석 중 {runningCount}건
            </span>
          )}
        </div>
        <div className="row">
          {succeededItems.length > 0 && (
            <button
              type="button"
              className="btn btn-primary"
              style={{ padding: '5px 12px', fontSize: '0.84rem' }}
              onClick={() => onSelectJob(succeededItems[0].job_id)}
            >
              결과 확인 시작 ({succeededItems.length}건)
            </button>
          )}
          <span className="muted" style={{ fontSize: '0.82rem' }}>
            24시간 보관
          </span>
        </div>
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
                  ? '확인하기'
                  : item.status === 'FAILED'
                    ? '실패'
                    : '분석 중'}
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
