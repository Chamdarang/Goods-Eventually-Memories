# GEM 전체 시스템 구조 (System Architecture)

GEM(Goods, Eventually Memories)의 전체 아키텍처, 저장소 역할 분리, 핵심 처리 흐름과 코드 구성을 한눈에 파악할 수 있도록 정리한 문서입니다.

---

## 1. 전체 시스템 구성도

```mermaid
flowchart LR
    User["브라우저 (React + TypeScript)"]
    Vite["Vite Dev Server (:5173)\n/api 프록시"]
    API["FastAPI API 서버 (:8000)"]
    PG[("PostgreSQL 16\n(영속 데이터 + 인증 세션)")]
    Redis[("Redis 7 (AOF)\nDB0: Rate Limit\nDB1: Celery Broker\nDB2: Result Backend")]
    Worker["Celery Worker\n(비동기 AI 분석 실행)"]
    Beat["Celery Beat\n(주기적 복구·만료 스케줄러)"]
    Storage[("이미지 저장소\nLocalStorage / AWS S3")]
    AI["멀티모달 AI API\n(OpenAI gpt-6-luna / Gemini)"]

    User -->|"1024px 리사이징 이미지\n+ JWT / HttpOnly 쿠키"| Vite
    Vite --> API
    API <--> PG
    API <-->|"Rate Limit / 작업 발행"| Redis
    API <-->|"업로드 / 삭제 / Presigned URL"| Storage

    Beat -->|"1분·10분·1일 주기 태스크 예약"| Redis
    Redis -->|"작업 소비"| Worker
    Worker <--> PG
    Worker <-->|"이미지 다운로드 / 삭제"| Storage
    Worker <-->|"Structured Output 요청"| AI
```

---

## 2. 데이터 저장소 역할 분리 (장애 격리 관점)

GEM은 **PostgreSQL**과 **Redis**의 역할을 명확히 분리해, Redis가 장애가 나더라도 핵심 컬렉션·인증 서비스가 멈추지 않도록 설계했습니다.

| 저장소 | 담당 데이터 | 장애 시 영향 |
|---|---|---|
| **PostgreSQL** | 사용자(`users`), 리프레시 토큰(`refresh_tokens`), 분석 작업(`analysis_jobs`), 굿즈(`goods_items`), 태그(`tags`, `goods_item_tags`) | 핵심 영속 저장소 (전체 서비스 중단) |
| **Redis** | Rate Limit 카운터(로그인 분당 10회, 분석 분당 5/일 50회), Celery 작업 큐 브로커 | **AI 분석만 `503` 차단(Fail-Closed)**.<br>로그인(Fail-Open)·토큰 재발급·컬렉션 조회/수정/삭제는 **100% 정상 동작** |
| **Storage (Local / S3)** | 긴 변 1024px로 리사이징된 단일 이미지 (`images/{user_id}/{job_id}.<ext>`) | 저장·삭제는 DB 상태(`EXPIRING`)를 먼저 커밋해 정합성 보장 |

---

## 3. 핵심 흐름 3가지 요약

### ① 인증 & 세션 유지 (JWT 이중 토큰)
- **Access Token (30분)**: 메모리(JS 변수)에 보관하고 `Authorization: Bearer` 헤더로 전송. Stateless라 DB/Redis 조회 없이 검증.
- **Refresh Token (7일)**: `HttpOnly` 쿠키로 브라우저에 보관(JS 접근 불가 → XSS 방어), 서버 DB(`refresh_tokens`)에는 원문 대신 **SHA-256 해시**만 저장.
- **원자적 Rotation (`POST /api/v1/auth/refresh`)**: 단일 DB 트랜잭션에서 `WHERE token_hash = :hash AND revoked_at IS NULL AND expires_at > NOW()`로 1회만 소비하고 새 토큰 발급 → 동시 재발급·토큰 탈취 재사용 차단.

### ② 이미지 업로드 → 비동기 AI 분석 → 확인·수정·저장
1. **프론트엔드**(`imageResize.ts`): 카메라 촬영·파일 선택·드래그 앤 드롭·`Ctrl+V`로 받은 사진을 브라우저 Canvas에서 긴 변 1024px WebP로 축소.
2. **API 서버**(`analyses.py`): `Idempotency-Key` 중복 확인 → Pillow 실제 디코딩/2MB/2048px 검증 → Redis Rate Limit 차감 → 스토리지 업로드 → DB `QUEUED` 커밋 → Celery 발행 → 즉시 `202 Accepted` 반환.
3. **워커**(`tasks.py`): Redis에서 작업을 꺼내 `attempt_no` 선점 → AI API 호출 → 원본 JSON은 `analysis_jobs.result_json`에 저장 + 토큰/비용/지연시간 기록.
4. **프론트엔드**(`UploadAnalyzeView.tsx`): 1.5초 Short Polling으로 `SUCCEEDED` 확인 → 백엔드가 정제한 `suggestion` DTO를 폼에 채움 → 사용자가 검토·수정 후 `POST /api/v1/goods`로 최종 저장.

### ③ 컬렉션 조회·필터링·삭제
- **저장 (`POST /api/v1/goods`)**: 단일 트랜잭션에서 `analysis_jobs`를 `FOR UPDATE` 잠금 → `goods_items` 생성 + 태그 정규화/upsert + `analysis_jobs.status = 'SAVED'`.
- **조회 (`GET /api/v1/goods`)**: 종류(`category`)·태그(`tag`)·검색어(`q`) 필터 + `(user_id, created_at DESC)` 인덱스로 고속 페이징.
- **삭제 (`DELETE /api/v1/goods/{id}`)**: `goods_items` 삭제와 동시에 연결된 `analysis_jobs.status = 'EXPIRING'`으로 커밋 → 스토리지 삭제 → `EXPIRED` 마감.

---

## 4. 코드 디렉터리 맵 (실제 구현 파일 기준)

### Backend (`backend/app/`)
| 경로 | 역할 |
|---|---|
| `main.py` | FastAPI 앱 진입점, CORS(`allow_credentials=True`), 예외 핸들러, 라우터 등록 |
| `core/config.py` | `.env` 환경변수 로딩 (`pydantic-settings`) |
| `core/security.py` | Argon2 비밀번호 해싱, JWT Access/Refresh 생성·검증 |
| `core/errors.py` | 공통 에러 포맷(`{"error": {"code", "message", "details"}}`) |
| `models/` | SQLAlchemy 2.0 6개 테이블 모델 + `CHECK` 제약 + Partial Index 정의 |
| `schemas/` | Pydantic 요청/응답 DTO + AI Structured Output 검증 및 `suggestion` 변환 |
| `api/v1/auth.py` | 회원가입, 로그인, Refresh Rotation, 로그아웃, `/auth/me` |
| `api/v1/analyses.py` | 분석 요청, 미저장 목록(`/pending`), 통계(`/stats`), 상세, 재시도, 취소(`DELETE`) |
| `api/v1/goods.py` & `tags.py` | 굿즈 컬렉션 CRUD, 필터링, 사용 중 태그 목록 |
| `services/image_validator.py` | 2MB·포맷·Pillow 실제 디코딩·2048px 서버 검증 |
| `services/storage.py` | `StorageClient` 인터페이스 (`LocalStorageClient` / `S3StorageClient` / `FakeStorageClient`) |
| `services/rate_limit.py` | Redis Lua 스크립트 기반 원자적 Rate Limit(로그인 Fail-Open / 분석 Fail-Closed) 및 환급 |
| `services/ai_analyzer.py` | `AIAnalyzer` 인터페이스 (`OpenAIAnalyzer` / `GeminiAnalyzer` / `MockAIAnalyzer`) + 프롬프트 `v1` |
| `worker/celery_app.py` | Celery 앱 설정 및 Beat 스케줄 4종 |
| `worker/tasks.py` | 비동기 분석 실행 워커 (`attempt_no` Fencing, 지수 백오프 자동 재시도, 실패 시 일일 쿼터 환급) |
| `worker/maintenance.py` | 24시간 만료 정리, 미발행 큐 재조정, 3분 고착 복구, 만료 Refresh Token 정리 배치 |

### Frontend (`frontend/src/`)
| 경로 | 역할 |
|---|---|
| `api/client.ts` | `credentials: 'include'`, Bearer 첨부, `401` 시 단일 Promise Refresh 자동 재발급 |
| `utils/imageResize.ts` | 브라우저 Canvas 기반 원본 비율 유지 긴 변 1024px WebP/JPEG 변환 |
| `components/AuthView.tsx` | 아이디 로그인·회원가입 화면 |
| `components/UploadAnalyzeView.tsx` | 드래그 앤 드롭·`Ctrl+V`·웹캠·파일 업로드, Polling, 미저장 복구/취소, 결과 수정·저장 |
| `components/CameraModal.tsx` | `getUserMedia` 실시간 웹캠 촬영 모달 |
| `components/CollectionView.tsx` | 컬렉션 그리드, 종류·태그·이름 필터, 상세·수정·삭제 모달 |
| `components/StatsView.tsx` | 분석 성공률·평균 응답시간·토큰·누적 비용 대시보드 |

---

## 관련 문서
- 비동기 큐 구조 및 Redis·Celery 인프라 상세: [async-queue-redis-celery.md](./async-queue-redis-celery.md)
