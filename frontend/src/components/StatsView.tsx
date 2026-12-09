import { useEffect, useState } from 'react'
import { analysesApi } from '../api/client'
import type { AnalysisStats } from '../types/api'

export default function StatsView() {
  const [stats, setStats] = useState<AnalysisStats | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  async function loadStats() {
    setLoading(true)
    setError(null)
    try {
      const data = await analysesApi.stats()
      setStats(data)
    } catch (err) {
      setError(err instanceof Error ? err.message : '통계를 불러오지 못했습니다.')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    void loadStats()
  }, [])

  if (loading) return <p className="muted">통계 집계 중...</p>
  if (error) return <div className="alert alert-error">{error}</div>
  if (!stats) return null

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      <div className="row space-between">
        <h2 style={{ margin: 0, fontSize: '1.15rem' }}>AI 분석 비용·운영 통계</h2>
        <button type="button" className="btn" onClick={() => void loadStats()}>
          새로고침
        </button>
      </div>

      <div className="stats-grid">
        <div className="card">
          <div className="muted">전체 분석 요청</div>
          <div className="stat-value">{stats.total_jobs}건</div>
          <div className="muted">저장 완료 {stats.saved_count}건</div>
        </div>
        <div className="card">
          <div className="muted">분석 성공률</div>
          <div className="stat-value">{stats.success_rate != null ? `${stats.success_rate}%` : '-'}</div>
          <div className="muted">
            성공 {stats.succeeded_count} / 실패 {stats.failed_count}
          </div>
        </div>
        <div className="card">
          <div className="muted">평균 응답 시간</div>
          <div className="stat-value">{stats.avg_latency_ms != null ? `${stats.avg_latency_ms}ms` : '-'}</div>
          <div className="muted">AI 모델 호출 기준</div>
        </div>
        <div className="card">
          <div className="muted">누적 추정 비용</div>
          <div className="stat-value">${stats.total_estimated_cost_usd}</div>
          <div className="muted">
            토큰 {stats.total_input_tokens.toLocaleString()} / {stats.total_output_tokens.toLocaleString()}
          </div>
        </div>
      </div>

      <div className="card">
        <h3 style={{ marginTop: 0, fontSize: '1rem' }}>모델별 사용 내역</h3>
        {stats.by_model.length === 0 ? (
          <p className="muted" style={{ marginBottom: 0 }}>
            아직 완료된 분석 기록이 없습니다.
          </p>
        ) : (
          <table className="stats-table">
            <thead>
              <tr>
                <th>모델명</th>
                <th>호출 수</th>
                <th>평균 지연</th>
                <th>누적 비용 (USD)</th>
              </tr>
            </thead>
            <tbody>
              {stats.by_model.map((m) => (
                <tr key={m.model_name}>
                  <td>
                    <code>{m.model_name}</code>
                  </td>
                  <td>{m.count}건</td>
                  <td>{m.avg_latency_ms != null ? `${m.avg_latency_ms}ms` : '-'}</td>
                  <td>${m.total_estimated_cost_usd}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  )
}
