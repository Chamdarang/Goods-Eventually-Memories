# 데이터베이스 스키마 설계 (PostgreSQL)

GEM 첫 버전(MVP)의 PostgreSQL 테이블 구조, 제약조건, 인덱스를 정의한다.

---

## 1. ERD

```mermaid
erDiagram
    users ||--o{ refresh_tokens : holds
    users ||--o{ analysis_jobs : requests
    users ||--o{ ai_call_logs : incurs
    users ||--o{ goods_items : owns
    users ||--o{ tags : defines
    analysis_jobs ||--o{ ai_call_logs : records
    analysis_jobs ||--o| goods_items : produces
    goods_items ||--o{ goods_item_tags : has
    tags ||--o{ goods_item_tags : attached_to
```

---

## 2. 테이블 상세

### ① `users` (사용자)
| 컬럼 | 타입 | 제약 | 설명 |
|---|---|---|---|
| `id` | `UUID` | PK | 사용자 식별자 |
| `username` | `VARCHAR(50)` | UNIQUE, NOT NULL | 로그인 아이디 (이메일 미수집) |
| `password_hash` | `VARCHAR(255)` | NOT NULL | 비밀번호 해시 (Argon2/bcrypt) |
| `nickname` | `VARCHAR(50)` | NULL | 표시 이름 (선택) |
| `deleting_at` | `TIMESTAMPTZ` | NULL | 회원 탈퇴 진행 시각 (기록 즉시 로그인·신규 요청 차단, S3 정리 완료 후 행 삭제) |
| `created_at` | `TIMESTAMPTZ` | NOT NULL | 가입 시각 |
| `updated_at` | `TIMESTAMPTZ` | NOT NULL | 수정 시각 |

### ①-2 `refresh_tokens` (리프레시 토큰 세션)
| 컬럼 | 타입 | 제약 | 설명 |
|---|---|---|---|
| `id` | `UUID` | PK | 토큰 식별자 (`jti`) |
| `user_id` | `UUID` | FK(`users.id`, `ON DELETE CASCADE`), NOT NULL | 소유 사용자 |
| `token_hash` | `VARCHAR(64)` | UNIQUE, NOT NULL | Refresh Token 원문의 SHA-256 해시 |
| `expires_at` | `TIMESTAMPTZ` | NOT NULL | 만료 시각 (발급 후 +7일) |
| `revoked_at` | `TIMESTAMPTZ` | NULL | 로그아웃·재발급(Rotation)으로 무효화된 시각 |
| `created_at` | `TIMESTAMPTZ` | NOT NULL | 발급 시각 |

**인덱스**:
- `INDEX (user_id, expires_at)`: 사용자별 유효 세션 조회 및 전체 로그아웃용
- `INDEX (expires_at)`: 만료된 토큰 주기적 정리 배치용

### ② `analysis_jobs` (AI 분석 작업 + 운영/비용 관측)
| 컬럼 | 타입 | 제약 | 설명 |
|---|---|---|---|
| `id` | `UUID` | PK | 서버 발급 작업 ID (S3 파일명에도 사용) |
| `user_id` | `UUID` | FK(`users.id`), NOT NULL | 요청 사용자 |
| `idempotency_key` | `VARCHAR(100)` | NULL | 클라이언트 중복 요청 방지 키 |
| `status` | `VARCHAR(20)` | NOT NULL | `QUEUED`, `PROCESSING`, `SUCCEEDED`, `FAILED`, `SAVED`, `EXPIRING`, `EXPIRED` (`CHECK` 제약) |
| `image_key` | `VARCHAR(255)` | NOT NULL | S3 단일 경로 (`images/{user_id}/{job_id}.<ext>`) |
| `image_mime_type` | `VARCHAR(50)` | NOT NULL | 예: `image/webp`, `image/jpeg` |
| `image_size_bytes` | `INTEGER` | NOT NULL | 업로드된 리사이징 파일 크기 |
| `image_sha256` | `VARCHAR(64)` | NULL | 업로드 이미지 SHA-256 해시 (굿즈 저장 시 `goods_items.image_sha256`로 승계) |
| `result_json` | `JSONB` | NULL | AI 분석 원본 제안 JSON |
| `retry_count` | `SMALLINT` | NOT NULL, DEFAULT 0 | 자동 재시도 횟수 (최대 2회) |
| `attempt_no` | `INTEGER` | NOT NULL, DEFAULT 0 | 워커 실행 회차 번호 (Fencing Token, 늦은 결과 덮어쓰기 방지) |
| `error_code` | `VARCHAR(50)` | NULL | 실패 코드 (`AI_TIMEOUT`, `AI_RATE_LIMIT`, `WORKER_TIMEOUT`, `QUEUE_UNAVAILABLE` 등) |
| `error_message` | `TEXT` | NULL | 실패 사유 메시지 |
| `model_name` | `VARCHAR(100)` | NULL | 호출한 AI 모델명 |
| `prompt_version` | `VARCHAR(30)` | NULL | 프롬프트 버전 |
| `input_tokens` | `INTEGER` | NULL | 입력 토큰 수 (자동 재시도 포함 누적 합계) |
| `output_tokens` | `INTEGER` | NULL | 출력 토큰 수 (자동 재시도 포함 누적 합계) |
| `estimated_cost_usd` | `NUMERIC(10,6)` | NULL | 추정 호출 비용 USD (자동 재시도 포함 누적 합계) |
| `latency_ms` | `INTEGER` | NULL | AI 호출 소요 시간(ms) |
| `queued_at` | `TIMESTAMPTZ` | NOT NULL | 현재 `QUEUED` 상태 진입 시각 (생성·수동/자동 재시도 시 갱신, 10분 장기 대기 기준) |
| `quota_consumed_at` | `TIMESTAMPTZ` | NULL | 일일 할당량 최초 차감 시각 (자정을 넘긴 재시도·복구 실패 시 원래 차감일 쿼터 환급용) |
| `next_retry_at` | `TIMESTAMPTZ` | NULL | 자동 재시도 백오프 예정 시각 (`NULL`이거나 `<= NOW()`일 때만 재조정 배치 대상) |
| `enqueued_at` | `TIMESTAMPTZ` | NULL | Celery 큐 발행 확인 시각 (`NULL`이면 미발행 재조정 배치 대상) |
| `processing_started_at` | `TIMESTAMPTZ` | NULL | 워커 실행 시작 시각 (3분 초과 시 고착 복구 배치 대상) |
| `completed_at` | `TIMESTAMPTZ` | NULL | 분석 완료 또는 최종 실패 시각 |
| `expires_at` | `TIMESTAMPTZ` | NULL | 미저장 만료 예정 시각 (`SUCCEEDED`/`FAILED` 진입 시 `+24h` 설정, `SAVED`/재시도 시 `NULL`) |
| `created_at` | `TIMESTAMPTZ` | NOT NULL | 최초 생성 시각 |
| `updated_at` | `TIMESTAMPTZ` | NOT NULL | 마지막 상태 갱신 시각 |

**인덱스 / 제약**:
- `UNIQUE (user_id, idempotency_key) WHERE idempotency_key IS NOT NULL`: 사용자별 중복 요청 방지
- `INDEX (status, expires_at)`: 24시간 미저장 정리 배치(Celery Beat) 선점 조회용
- `INDEX (queued_at) WHERE status = 'QUEUED' AND enqueued_at IS NULL`: 1분 주기 미발행 큐 재조정 배치용 (Partial Index)
- `INDEX (processing_started_at) WHERE status = 'PROCESSING'`: 1분 주기 고착 작업 복구 배치용 (Partial Index)
- `INDEX (user_id, created_at DESC)`: 사용자별 분석 이력 최신순 조회용

### ②-2 `ai_call_logs` (과금 AI 호출 로그)
| 컬럼 | 타입 | 제약 | 설명 |
|---|---|---|---|
| `id` | `BIGSERIAL` | PK | 호출 로그 ID |
| `user_id` | `UUID` | FK(`users.id`, `ON DELETE CASCADE`), NOT NULL | 요청 사용자 |
| `analysis_job_id` | `UUID` | FK(`analysis_jobs.id`, `ON DELETE CASCADE`), NOT NULL | 대상 분석 작업 |
| `attempt_no` | `INTEGER` | NOT NULL | 워커 실행 회차 번호 |
| `model_name` | `VARCHAR(100)` | NOT NULL | 호출한 AI 모델명 |
| `status` | `VARCHAR(20)` | NOT NULL | `SUCCEEDED`, `PARSE_FAILED`, `FENCED_OUT` |
| `input_tokens` | `INTEGER` | NOT NULL, DEFAULT 0 | 입력 토큰 수 |
| `output_tokens` | `INTEGER` | NOT NULL, DEFAULT 0 | 출력 토큰 수 |
| `estimated_cost_usd` | `NUMERIC(10,6)` | NOT NULL, DEFAULT 0 | 추정 호출 비용 USD (토큰 + `web_search` 도구 비용 포함) |
| `latency_ms` | `INTEGER` | NULL | 호출 소요 시간(ms) |
| `created_at` | `TIMESTAMPTZ` | NOT NULL | 기록 시각 |

**인덱스**:
- `INDEX (user_id, created_at DESC)`: 사용자별 `/api/v1/analyses/stats` 비용·토큰·모델별 통계 집계용
- `INDEX (analysis_job_id)`: 작업별 AI 호출 이력 조회용

### ③ `goods_items` (컬렉션 굿즈)
| 컬럼 | 타입 | 제약 | 설명 |
|---|---|---|---|
| `id` | `UUID` | PK | 굿즈 ID |
| `user_id` | `UUID` | FK(`users.id`), NOT NULL | 소유 사용자 |
| `analysis_job_id` | `UUID` | FK(`analysis_jobs.id`), UNIQUE, NULL | 원본 분석 작업 (DB 레벨에서 1작업 = 최대 1굿즈 강제) |
| `name` | `VARCHAR(100)` | NOT NULL | 사용자가 확인·수정한 최종 굿즈 이름 |
| `category` | `VARCHAR(30)` | NOT NULL | 확정 8종 Enum (`KEYRING`, `MAGNET`, `BADGE`, `PAPER_GOODS`, `FIGURE`, `PLUSH`, `OMAMORI`, `OTHER`, `CHECK` 제약 — `NEEDS_REVIEW` 미허용) |
| `image_key` | `VARCHAR(255)` | NOT NULL | S3 객체 키 (분석 작업 경로 그대로 참조) |
| `image_sha256` | `VARCHAR(64)` | NULL | 업로드 이미지 SHA-256 해시 (중복 업로드 사전 감지용) |
| `features` | `JSONB` | NOT NULL, DEFAULT `'[]'` | 확정된 외형 특징 목록 (`list[str]`) |
| `memo` | `TEXT` | NULL | 간단한 메모 (선택) |
| `acquired_date` | `DATE` | NULL | 획득/구매일 (선택, YUME `SpotPurchase.acquiredDate` 호환) |
| `acquired_place` | `VARCHAR(200)` | NULL | 획득 장소 (선택, YUME `SpotPurchase.receivedPlaceName` 호환) |
| `is_favorite` | `BOOLEAN` | NOT NULL, DEFAULT `false` | 즐겨찾기 여부 |
| `created_at` | `TIMESTAMPTZ` | NOT NULL | 저장 시각 |
| `updated_at` | `TIMESTAMPTZ` | NOT NULL | 수정 시각 |

**인덱스**:
- `INDEX (user_id, created_at DESC)`: 내 컬렉션 최신순 페이징 조회 (정렬 비용 제거)
- `INDEX (user_id, category, created_at DESC)`: 종류 필터 + 최신순 페이징 조회
- `INDEX (user_id, created_at DESC) WHERE is_favorite = true`: 즐겨찾기 필터 고속 조회 (Partial Index)
- `INDEX (user_id, image_sha256) WHERE image_sha256 IS NOT NULL`: 사용자별 동일 이미지 중복 사전 감지용 (Partial Index)

### ④ `tags` (사용자별 태그 사전)
| 컬럼 | 타입 | 제약 | 설명 |
|---|---|---|---|
| `id` | `BIGSERIAL` | PK | 태그 ID |
| `user_id` | `UUID` | FK(`users.id`), NOT NULL | 소유 사용자 |
| `name` | `VARCHAR(40)` | NOT NULL | 태그명 (공백 trim·정규화 저장) |
| `created_at` | `TIMESTAMPTZ` | NOT NULL | 생성 시각 |

**인덱스 / 제약**:
- `UNIQUE (user_id, name)`: 사용자별 태그 중복 방지 및 내 태그 목록 조회

### ⑤ `goods_item_tags` (굿즈 ↔ 태그 M:N 매핑)
| 컬럼 | 타입 | 제약 | 설명 |
|---|---|---|---|
| `goods_item_id` | `UUID` | PK, FK(`goods_items.id`, `ON DELETE CASCADE`) | 굿즈 ID |
| `tag_id` | `BIGINT` | PK, FK(`tags.id`, `ON DELETE CASCADE`) | 태그 ID |

**인덱스**:
- `PRIMARY KEY (goods_item_id, tag_id)`: 굿즈별 태그 조회 및 중복 매핑 방지
- `INDEX (tag_id, goods_item_id)`: 특정 태그가 붙은 굿즈 필터링 고속 조회
