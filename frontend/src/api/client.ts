import type {
  AnalysisCreateResponse,
  AnalysisDetail,
  AnalysisPendingItem,
  AnalysisStats,
  DuplicateCheckResponse,
  GoodsCategory,
  GoodsDetail,
  GoodsListResponse,
  TagItem,
  TokenResponse,
  UserMe,
} from '../types/api'

export class ApiRequestError extends Error {
  status: number
  code: string
  retryAfterSeconds?: number

  constructor(status: number, code: string, message: string, retryAfterSeconds?: number) {
    super(message)
    this.status = status
    this.code = code
    this.retryAfterSeconds = retryAfterSeconds
  }
}

interface RefreshResult {
  token: string | null
  unauthorized: boolean
}

let accessToken: string | null = null
let refreshInFlight: Promise<RefreshResult> | null = null

export const UNAUTHORIZED_EVENT = 'gem:unauthorized'

export function setAccessToken(token: string | null): void {
  accessToken = token
}

export function getAccessToken(): string | null {
  return accessToken
}

async function parseError(res: Response): Promise<ApiRequestError> {
  const retryHeader = res.headers.get('Retry-After')
  let code = `HTTP_${res.status}`
  let message = '요청을 처리하지 못했습니다.'
  let retryAfterSeconds = retryHeader ? Number(retryHeader) : undefined

  try {
    const body = (await res.json()) as {
      error?: { code?: string; message?: string; details?: { retry_after_seconds?: number } }
      detail?: string | Array<{ msg?: string }>
    }
    if (body.error) {
      code = body.error.code || code
      message = body.error.message || message
      if (body.error.details?.retry_after_seconds != null) {
        retryAfterSeconds = body.error.details.retry_after_seconds
      }
    } else if (typeof body.detail === 'string') {
      message = body.detail
    } else if (Array.isArray(body.detail) && body.detail[0]?.msg) {
      message = body.detail[0].msg
    }
  } catch {
    // non-JSON response
  }

  return new ApiRequestError(res.status, code, message, retryAfterSeconds)
}

async function refreshAccessTokenDetailed(): Promise<RefreshResult> {
  if (refreshInFlight) return refreshInFlight
  refreshInFlight = (async (): Promise<RefreshResult> => {
    try {
      const res = await fetch('/api/v1/auth/refresh', {
        method: 'POST',
        credentials: 'include',
      })
      if (res.status === 401 || res.status === 403) {
        accessToken = null
        return { token: null, unauthorized: true }
      }
      if (!res.ok) {
        // 5xx 등 일시적 서버 장애 시에는 강제 로그아웃하지 않음
        return { token: null, unauthorized: false }
      }
      const data = (await res.json()) as TokenResponse
      accessToken = data.access_token
      return { token: accessToken, unauthorized: false }
    } catch {
      // 네트워크 일시 끊김 시에는 강제 로그아웃하지 않음
      return { token: null, unauthorized: false }
    } finally {
      refreshInFlight = null
    }
  })()
  return refreshInFlight
}

export async function refreshAccessToken(): Promise<string | null> {
  const result = await refreshAccessTokenDetailed()
  return result.token
}

async function apiFetch<T>(
  path: string,
  options: RequestInit & { skipAuthRetry?: boolean } = {},
): Promise<T> {
  const { skipAuthRetry, headers: rawHeaders, ...rest } = options
  const headers = new Headers(rawHeaders)
  if (accessToken && !headers.has('Authorization')) {
    headers.set('Authorization', `Bearer ${accessToken}`)
  }

  let res = await fetch(path, {
    ...rest,
    headers,
    credentials: 'include',
  })

  if (res.status === 401 && !skipAuthRetry) {
    const refreshResult = await refreshAccessTokenDetailed()
    if (refreshResult.token) {
      const retryHeaders = new Headers(rawHeaders)
      retryHeaders.set('Authorization', `Bearer ${refreshResult.token}`)
      res = await fetch(path, {
        ...rest,
        headers: retryHeaders,
        credentials: 'include',
      })
    } else if (refreshResult.unauthorized) {
      window.dispatchEvent(new CustomEvent(UNAUTHORIZED_EVENT))
    }
  }

  if (!res.ok) {
    throw await parseError(res)
  }

  if (res.status === 204) {
    return undefined as T
  }
  return (await res.json()) as T
}

export const authApi = {
  signup(username: string, password: string, nickname?: string) {
    return apiFetch<{ id: string; username: string; nickname: string | null }>('/api/v1/auth/signup', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username, password, nickname: nickname || null }),
      skipAuthRetry: true,
    })
  },
  async login(username: string, password: string) {
    const data = await apiFetch<TokenResponse>('/api/v1/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username, password }),
      skipAuthRetry: true,
    })
    setAccessToken(data.access_token)
    return data
  },
  async logout() {
    await apiFetch<void>('/api/v1/auth/logout', {
      method: 'POST',
      skipAuthRetry: true,
    })
    setAccessToken(null)
  },
  me() {
    return apiFetch<UserMe>('/api/v1/auth/me')
  },
  updateProfile(nickname: string | null) {
    return apiFetch<UserMe>('/api/v1/auth/me', {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ nickname }),
    })
  },
  async changePassword(currentPassword: string, newPassword: string) {
    const data = await apiFetch<TokenResponse>('/api/v1/auth/change-password', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
    })
    setAccessToken(data.access_token)
    return data
  },
  async deleteAccount(password: string) {
    await apiFetch<void>('/api/v1/auth/me', {
      method: 'DELETE',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ password }),
    })
    setAccessToken(null)
  },
}

export const analysesApi = {
  checkDuplicate(sha256: string) {
    return apiFetch<DuplicateCheckResponse>('/api/v1/analyses/check-duplicate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ sha256 }),
    })
  },
  create(file: Blob, filename: string, idempotencyKey: string) {
    const form = new FormData()
    form.append('image', file, filename)
    return apiFetch<AnalysisCreateResponse>('/api/v1/analyses', {
      method: 'POST',
      headers: { 'Idempotency-Key': idempotencyKey },
      body: form,
    })
  },
  pending() {
    return apiFetch<{ items: AnalysisPendingItem[] }>('/api/v1/analyses/pending')
  },
  detail(jobId: string) {
    return apiFetch<AnalysisDetail>(`/api/v1/analyses/${jobId}`)
  },
  retry(jobId: string) {
    return apiFetch<AnalysisCreateResponse>(`/api/v1/analyses/${jobId}/retry`, {
      method: 'POST',
    })
  },
  remove(jobId: string) {
    return apiFetch<void>(`/api/v1/analyses/${jobId}`, {
      method: 'DELETE',
    })
  },
  stats() {
    return apiFetch<AnalysisStats>('/api/v1/analyses/stats')
  },
}

export const goodsApi = {
  create(payload: {
    analysis_job_id: string
    name: string
    category: GoodsCategory
    features: string[]
    tags: string[]
    memo: string | null
    acquired_date?: string | null
    acquired_place?: string | null
    is_favorite?: boolean
    crop_rect?: { x: number; y: number; width: number; height: number } | null
  }) {
    return apiFetch<GoodsDetail>('/api/v1/goods', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
  },
  list(params: {
    category?: GoodsCategory | ''
    tag?: string
    q?: string
    favorite?: boolean
    sort?: 'latest' | 'oldest' | 'name'
    page?: number
    size?: number
  }) {
    const qs = new URLSearchParams()
    if (params.category) qs.set('category', params.category)
    if (params.tag) qs.set('tag', params.tag)
    if (params.q?.trim()) qs.set('q', params.q.trim())
    if (params.favorite) qs.set('favorite', 'true')
    if (params.sort && params.sort !== 'latest') qs.set('sort', params.sort)
    qs.set('page', String(params.page ?? 1))
    qs.set('size', String(params.size ?? 20))
    return apiFetch<GoodsListResponse>(`/api/v1/goods?${qs.toString()}`)
  },
  detail(goodsId: string) {
    return apiFetch<GoodsDetail>(`/api/v1/goods/${goodsId}`)
  },
  update(
    goodsId: string,
    payload: {
      name?: string
      category?: GoodsCategory
      features?: string[]
      tags?: string[]
      memo?: string | null
      acquired_date?: string | null
      acquired_place?: string | null
      is_favorite?: boolean
    },
  ) {
    return apiFetch<GoodsDetail>(`/api/v1/goods/${goodsId}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
  },
  replaceImage(goodsId: string, file: Blob, filename: string) {
    const form = new FormData()
    form.append('image', file, filename)
    return apiFetch<GoodsDetail>(`/api/v1/goods/${goodsId}/image`, {
      method: 'POST',
      body: form,
    })
  },
  remove(goodsId: string) {
    return apiFetch<void>(`/api/v1/goods/${goodsId}`, {
      method: 'DELETE',
    })
  },
}

export const tagsApi = {
  list() {
    return apiFetch<{ items: TagItem[] }>('/api/v1/tags')
  },
}
