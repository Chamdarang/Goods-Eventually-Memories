# API 엔드포인트 명세 (MVP)

Base Path: `/api/v1`

---

## 1. 공통 규칙

### 인증 및 권한
- **JWT 이중 토큰 방식**:
  - **Access Token** (유효기간 30분): `Authorization: Bearer <access_token>` 헤더로 전달
  - **Refresh Token** (유효기간 7일): `HttpOnly`, `SameSite=Lax`, `Secure`는 환경변수(`COOKIE_SECURE`, 로컬 `false` / 운영 `true`)로 분기하는 쿠키로 전달 (`POST /auth/refresh`로 Access Token 재발급). 서버는 PostgreSQL(`refresh_tokens`, SHA-256 해시 저장)에 보관하며, 재발급 시 단일 트랜잭션에서 `UPDATE refresh_tokens SET revoked_at = NOW() WHERE id = :jti AND revoked_at IS NULL AND expires_at > NOW()`로 원자적 1회 소비 후 새 토큰을 발급(Rotation)한다.
- 회원가입·로그인·토큰 재발급을 제외한 `/analyses`, `/goods`, `/tags`, `/auth/me`는 모두 인증이 필요하다.
- **소유권 검증**: 모든 단건 조회·수정·삭제 및 S3 Presigned URL 발급 시 반드시 본인 소유(`user_id`)를 검증하며, 타인의 리소스는 존재 여부 노출을 막기 위해 `404 Not Found`를 반환한다.
- **로그인 브루트포스 방어**: `POST /auth/login`은 IP/아이디 기준 분당 10회 Rate Limit을 적용한다. (Redis 장애 시 로그인은 Fail-Open으로 동작해 인증·컬렉션 기능을 격리 유지)

### 이미지 접근 방식 (S3)
- S3 버킷은 비공개(Private)로 유지하고, API 응답의 `image_url`은 백엔드가 발급한 **단기 Presigned GET URL**(예: 1시간 유효)로 제공한다.

### 공통 에러 응답 포맷
```json
{
  "error": {
    "code": "RATE_LIMIT_EXCEEDED",
    "message": "분당 분석 요청 한도(20회)를 초과했습니다. 잠시 후 다시 시도해 주세요.",
    "details": {
      "retry_after_seconds": 42
    }
  }
}
```
- Rate Limit 초과 시 HTTP `429 Too Many Requests`와 `Retry-After` 헤더를 함께 반환한다.

---

## 2. 인증 (`/api/v1/auth`)

| Method | Path | 설명 | 상태 코드 |
|---|---|---|---|
| `POST` | `/auth/signup` | 아이디·비밀번호 회원가입 (이메일 미수집, 분실 시 복구 불가 안내) | `201 Created` |
| `POST` | `/auth/login` | 아이디·비밀번호 로그인 (Access Token 바디 + Refresh Token HttpOnly 쿠키 발급) | `200 OK` |
| `POST` | `/auth/refresh` | Refresh Token 쿠키로 새 Access Token 발급 | `200 OK` |
| `POST` | `/auth/logout` | 로그아웃 (Refresh Token 쿠키 만료·무효화) | `204 No Content` |
| `GET` | `/auth/me` | 내 정보 및 오늘 남은 분석 횟수 조회 | `200 OK` |
| `PATCH` | `/auth/me` | 프로필(닉네임) 변경 | `200 OK` |
| `POST` | `/auth/change-password` | 비밀번호 변경 (타 기기 Refresh Token 일괄 폐기 후 현재 세션 재발급) | `200 OK` |
| `DELETE` | `/auth/me` | 회원 탈퇴 (비밀번호 재확인 + `EXPIRING` 선점 후 S3/DB 일괄 정리) | `204 No Content` |

#### `POST /auth/signup` 요청 예시
```json
{
  "username": "collector01",
  "password": "securePassword123!",
  "nickname": "수집가"
}
```

#### `GET /auth/me` 응답 예시
```json
{
  "id": "550e8400-e29b-41d4-a716-446655440000",
  "username": "collector01",
  "nickname": "수집가",
  "quota": {
    "daily_limit": 50,
    "daily_used": 3,
    "daily_remaining": 47
  }
}
```
- Redis 장애 시에는 사용자 정보는 정상 반환하고 `quota: null`로 안전 폴백한다.

---

## 3. 이미지 분석 (`/api/v1/analyses`)

| Method | Path | 설명 | 상태 코드 |
|---|---|---|---|
| `POST` | `/analyses` | 리사이징 이미지 업로드 및 비동기 분석 요청 | `202 Accepted` |
| `POST` | `/analyses/check-duplicate` | 업로드 전 이미지 SHA-256 해시로 기존 컬렉션 중복 여부 사전 확인 | `200 OK` |
| `GET` | `/analyses/pending` | 미저장·만료 전인 내 최근 분석 작업 목록 조회 (재접속·타 기기 복구용) | `200 OK` |
| `GET` | `/analyses/stats` | 내 분석 작업 성공률·평균 지연·토큰·추정 비용·월간 검색 쿼터(`vision_monthly_quota`, `openai_web_search_monthly_quota`) 통계 조회 | `200 OK` |
| `GET` | `/analyses/{job_id}` | 분석 상태 및 AI 제안 결과 조회 (Short Polling) | `200 OK` |
| `POST` | `/analyses/{job_id}/retry` | `FAILED`(`retryable=true`) 상태 작업 재시도 | `202 Accepted` |
| `DELETE` | `/analyses/{job_id}` | 미저장 분석 작업 취소·폐기 (`EXPIRING` 선점·커밋 후 S3 삭제) | `204 No Content` |

#### `POST /analyses`
- **Content-Type**: `multipart/form-data`
- **Headers**: `Idempotency-Key: <uuid>` (권장)
- **Form Fields**: `image` (프론트에서 긴 변 1024px로 리사이징된 WebP/JPEG/PNG 파일, 서버 검증: 최대 2MB, Pillow 디코딩 성공, 가로/세로 최대 2048px 이하)
- **응답 (`202 Accepted`)**:
```json
{
  "job_id": "a1b2c3d4-...",
  "status": "QUEUED",
  "image_url": "https://s3.../images/...",
  "created_at": "2026-12-09T02:20:00Z"
}
```
- **주요 에러**: `400`(잘못된 MIME/용량 초과), `429`(분당 20회 또는 일 50회 초과)

#### `GET /analyses/{job_id}`
- LLM 원본 응답(`analysis_jobs.result_json`)을 그대로 노출하지 않고, 프론트 수정 폼에 바로 바인딩할 정제 DTO(`suggestion`)로 변환해 반환한다.
- **응답 (`200 OK`, `SUCCEEDED` 예시)**:
```json
{
  "job_id": "a1b2c3d4-...",
  "status": "SUCCEEDED",
  "image_url": "https://s3.../images/...",
  "suggestion": {
    "name": "파란 모자를 쓴 고양이 아크릴 굿즈",
    "category": "NEEDS_REVIEW",
    "category_candidates": ["KEYRING", "MAGNET"],
    "features": ["파란색·흰색", "아크릴", "모자를 쓴 고양이", "문구: OSAKA"],
    "tags": ["고양이", "아크릴", "파란색", "OSAKA"],
    "acquired_place": "오사카",
    "suggested_crop": { "x": 0.1288, "y": 0.0824, "width": 0.7424, "height": 0.8352 },
    "needs_review": true,
    "review_reason": "고리나 뒷면 자석 부분이 사진에 보이지 않아 확인이 필요합니다."
  },
  "error": null,
  "completed_at": "2026-12-09T02:20:04Z"
}
```
- `QUEUED` / `PROCESSING` 상태에서는 `suggestion: null`, `error: null`.
- `SAVED` 상태에서는 연결된 `goods_item_id`를 함께 반환하고, `EXPIRED` 상태에서는 `image_url: null`을 반환한다.
- `FAILED` 상태에서는 `error: { "code": "...", "message": "...", "retryable": true | false }`를 반환한다.
  - `retryable: true`: 일시 오류 (`AI_TIMEOUT`, `AI_RATE_LIMIT`, `AI_UPSTREAM_ERROR`, `WORKER_TIMEOUT`, `QUEUE_UNAVAILABLE`)
  - `retryable: false`: 영구 오류 (`INVALID_IMAGE`, `CONTENT_POLICY_BLOCKED`)
- `GET /analyses/pending`: 본인 소유이며 `status IN ('QUEUED', 'PROCESSING', 'SUCCEEDED', 'FAILED') AND (expires_at IS NULL OR expires_at > NOW())`인 최근 작업(최대 30건, `created_at DESC`)을 반환해 새로고침·재접속 및 대량 배치 분석 후 미저장 분석을 이어서 진행할 수 있게 한다.

#### `POST /analyses/{job_id}/retry`
- 본인 소유이며 `status == "FAILED"`이고 `retryable == true`인 만료 전 작업만 허용.
- Rate Limit 검사 후 `status = "QUEUED"`, `enqueued_at = NULL`, `retry_count = 0`, `expires_at = NULL`, 이전 오류·완료 시각 초기화 후 Celery 재발행.

---

## 4. 굿즈 컬렉션 (`/api/v1/goods`)

| Method | Path | 설명 | 상태 코드 |
|---|---|---|---|
| `POST` | `/goods` | 분석 결과 확인·수정 후 컬렉션에 최종 저장 | `201 Created` |
| `GET` | `/goods` | 내 굿즈 목록 조회 (종류·태그 필터, 페이징) | `200 OK` |
| `GET` | `/goods/{goods_id}` | 굿즈 상세 조회 | `200 OK` |
| `PATCH` | `/goods/{goods_id}` | 굿즈 정보 수정 | `200 OK` |
| `POST` | `/goods/{goods_id}/image` | 저장된 굿즈 사진 교체 (신 이미지 업로드 + 구 이미지 `EXPIRING` 정리 레코드 커밋 후 S3 삭제) | `200 OK` |
| `DELETE` | `/goods/{goods_id}` | 굿즈 삭제 (DB 삭제 + 연결 작업을 `EXPIRING` 전환 후 S3 삭제) | `204 No Content` |

#### `POST /goods` 요청 예시
```json
{
  "analysis_job_id": "a1b2c3d4-...",
  "name": "오사카 고양이 아크릴 키링",
  "category": "KEYRING",
  "features": [],
  "tags": ["고양이", "아크릴", "오사카"],
  "memo": "도톤보리 기념품 가게에서 구매",
  "acquired_date": "2026-10-15",
  "acquired_place": "오사카 도톤보리",
  "is_favorite": true,
  "crop_rect": { "x": 0.13, "y": 0.08, "width": 0.74, "height": 0.84 }
}
```
- **선택 크롭(`crop_rect`)**: AI 추천 크롭(`suggested_crop`) 또는 사용자가 조정한 정규화 좌표(`0..1`)를 전달하면, 백엔드가 DB 잠금 밖에서 Pillow로 크롭·업로드한 뒤 저장 트랜잭션에서 구 원본에 대한 `EXPIRING` 정리 레코드(`error_code="IMAGE_CLEANUP"`, 통계 집계 제외)를 함께 커밋하고 삭제한다.
- **검증**: `analysis_job_id`가 본인 소유이며 `status IN ('SUCCEEDED', 'FAILED')`이고 만료 전(`expires_at IS NULL OR expires_at > NOW()`)이어야 함 (분석 실패 시에도 만료 전이면 업로드된 사진으로 사용자가 직접 입력해 저장 허용. 이미 `SAVED`면 `409 Conflict`, `EXPIRING`/`EXPIRED` 또는 `expires_at <= NOW()`면 `410 Gone`). `category`는 확정 8종(`KEYRING`~`OTHER`) 중 하나여야 하며 `NEEDS_REVIEW`는 저장 불가(`400 Bad Request`).
- **태그 제한**: 굿즈당 최대 10개, 개별 태그 최대 40자, 앞뒤 공백 trim 및 영문 소문자 정규화.

#### `GET /goods` 쿼리 파라미터
- `category`: 종류 필터 (예: `KEYRING`, `MAGNET`, `PAPER_GOODS` 등)
- `tag`: 태그명 필터 (예: `고양이`)
- `favorite`: 즐겨찾기 필터 (`true` / `false`, 선택)
- `q`: 이름·메모·획득 장소·태그 통합 키워드 검색 (선택, `ILIKE` 와일드카드 이스케이프 적용)
- `sort`: 정렬 기준 (`latest` 기본, `oldest`, `name`)
- `page`: 페이지 번호 (기본 `1`)
- `size`: 페이지당 개수 (기본 `20`, 최대 `50`)
- **정렬 기준**: `latest`=`created_at DESC, id DESC` / `oldest`=`created_at ASC, id ASC` / `name`=`name ASC, id ASC`

#### `GET /goods` 응답 예시
```json
{
  "items": [
    {
      "id": "99887766-...",
      "name": "오사카 고양이 아크릴 키링",
      "category": "KEYRING",
      "image_url": "https://s3.../images/...",
      "tags": ["고양이", "아크릴", "오사카"],
      "acquired_date": "2026-10-15",
      "acquired_place": "오사카 도톤보리",
      "is_favorite": true,
      "created_at": "2026-12-09T02:21:00Z"
    }
  ],
  "pagination": {
    "page": 1,
    "size": 20,
    "total": 1,
    "has_next": false
  }
}
```

---

## 5. 태그 (`/api/v1/tags`)

| Method | Path | 설명 | 상태 코드 |
|---|---|---|---|
| `GET` | `/tags` | 내 컬렉션 태그 목록 및 태그별 굿즈 개수 조회 (`count > 0`인 사용 중 태그만 노출) | `200 OK` |

#### `GET /tags` 응답 예시
```json
{
  "items": [
    { "id": 1, "name": "고양이", "count": 4 },
    { "id": 2, "name": "오사카", "count": 2 }
  ]
}
```

---

## 6. 헬스체크 및 내부 연동 (`/api/v1/health`, `/api/v1/internal`)

| Method | Path | 설명 | 상태 코드 |
|---|---|---|---|
| `GET` | `/health` | 서비스 상태 및 DB·Redis 연결 여부, 큐 적체 지표(`unqueued_jobs`, `stuck_processing_jobs`, `expiring_jobs`) 조회 | `200 OK` / `503 Service Unavailable` |
| `POST` | `/internal/analyses` | YUME(Spring Boot) 서버 간 비동기 굿즈 분석 요청 (`X-Internal-Api-Key` + `X-External-User-Id` 헤더 인증) | `202 Accepted` |
| `GET` | `/internal/analyses/{job_id}` | YUME 내부 분석 결과 및 `yume_suggestion` 매핑 조회 | `200 OK` |

> 내부 연동 API 상세 규격은 [yume-integration.md](./yume-integration.md)를 참고한다.
