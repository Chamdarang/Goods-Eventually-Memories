export type GoodsCategory =
  | 'KEYRING'
  | 'MAGNET'
  | 'BADGE'
  | 'PAPER_GOODS'
  | 'FIGURE'
  | 'PLUSH'
  | 'OMAMORI'
  | 'OTHER'

export type AICategory = GoodsCategory | 'NEEDS_REVIEW'

export const GOODS_CATEGORIES: GoodsCategory[] = [
  'KEYRING',
  'MAGNET',
  'BADGE',
  'PAPER_GOODS',
  'FIGURE',
  'PLUSH',
  'OMAMORI',
  'OTHER',
]

export const CATEGORY_LABELS: Record<AICategory, string> = {
  KEYRING: '키링',
  MAGNET: '마그넷',
  BADGE: '뱃지/핀',
  PAPER_GOODS: '스티커/엽서/포토카드',
  FIGURE: '피규어/가챠/스탠드',
  PLUSH: '인형/봉제',
  OMAMORI: '부적/오마모리',
  OTHER: '기타',
  NEEDS_REVIEW: '확인 필요',
}

export interface QuotaInfo {
  daily_limit: number
  daily_used: number
  daily_remaining: number
}

export interface UserMe {
  id: string
  username: string
  nickname: string | null
  quota: QuotaInfo | null
}

export interface TokenResponse {
  access_token: string
  token_type: string
  expires_in: number
}

export interface CropRect {
  x: number
  y: number
  width: number
  height: number
}

export interface AnalysisSuggestion {
  name: string
  category: AICategory
  category_candidates: AICategory[]
  features: string[]
  tags: string[]
  acquired_place?: string | null
  suggested_crop?: CropRect | null
  needs_review: boolean
  review_reason: string | null
}

export interface AnalysisErrorInfo {
  code: string
  message: string
  retryable: boolean
}

export type AnalysisStatus =
  | 'QUEUED'
  | 'PROCESSING'
  | 'SUCCEEDED'
  | 'FAILED'
  | 'SAVED'
  | 'EXPIRING'
  | 'EXPIRED'

export interface AnalysisCreateResponse {
  job_id: string
  status: AnalysisStatus
  image_url: string
  created_at: string
}

export interface AnalysisDetail {
  job_id: string
  status: AnalysisStatus
  image_url: string | null
  suggestion: AnalysisSuggestion | null
  error: AnalysisErrorInfo | null
  goods_item_id: string | null
  completed_at: string | null
  expires_at: string | null
  created_at: string
}

export interface AnalysisPendingItem {
  job_id: string
  status: AnalysisStatus
  image_url: string
  created_at: string
  expires_at: string | null
}

export interface DuplicateCheckResponse {
  exists: boolean
  goods: {
    id: string
    name: string
    image_url: string
  } | null
}

export type GoodsSort = 'latest' | 'oldest' | 'name'

export interface GoodsListItem {
  id: string
  name: string
  category: GoodsCategory
  image_url: string
  tags: string[]
  acquired_date: string | null
  acquired_place: string | null
  is_favorite: boolean
  created_at: string
}

export interface GoodsListResponse {
  items: GoodsListItem[]
  pagination: {
    page: number
    size: number
    total: number
    has_next: boolean
  }
}

export interface GoodsDetail {
  id: string
  analysis_job_id: string | null
  name: string
  category: GoodsCategory
  image_url: string
  features: string[]
  tags: string[]
  memo: string | null
  acquired_date: string | null
  acquired_place: string | null
  is_favorite: boolean
  created_at: string
  updated_at: string
}

export interface TagItem {
  id: number
  name: string
  count: number
}

export interface ModelStatsItem {
  model_name: string
  count: number
  avg_latency_ms: number | null
  total_estimated_cost_usd: string
}

export interface MonthlyQuotaInfo {
  enabled: boolean
  month: string
  monthly_limit: number
  monthly_used: number
  monthly_remaining: number
}

export interface AnalysisStats {
  total_jobs: number
  succeeded_count: number
  failed_count: number
  saved_count: number
  success_rate: number | null
  avg_latency_ms: number | null
  total_input_tokens: number
  total_output_tokens: number
  total_estimated_cost_usd: string
  by_model: ModelStatsItem[]
  vision_monthly_quota?: MonthlyQuotaInfo | null
  openai_web_search_monthly_quota?: MonthlyQuotaInfo | null
}
