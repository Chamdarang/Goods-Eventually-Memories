# GEM (Goods, Eventually Memories)

여행지에서 사 온 기념품들은 나중에 꺼내 볼 때마다 그 여행의 추억을 떠올리게 하지만,  
어딘가에 쌓아두면 무엇을 샀는지도 잊어버리고 정리하거나 꺼내 보기가 쉽지 않습니다.  
그래서 휴대폰으로 찍어 바로 정리하고, 앨범처럼 언제든 꺼내 볼 수 있도록 만든 서비스입니다.

> 이하의 내용은 AI가 작성했습니다.

---

키링·마그넷·뱃지·오마모리 같은 실물 굿즈를 촬영하거나 업로드하면 멀티모달 AI가 **종류·이름·태그·획득 장소**를 제안하고, 사용자가 검토·수정한 뒤 자신만의 추억 컬렉션으로 정리·검색할 수 있는 웹서비스입니다.

---

## 주요 기능

- **촬영 · 다중 업로드 · 이미지 편집**
  - 모바일 **연속 촬영 카메라 모달**(셔터 플래시 · 썸네일 즉시 삭제) / 다중 파일 업로드(최대 20장) / 드래그 앤 드롭 지원
  - 업로드 전 클라이언트 리사이징(긴 변 1024px) 및 **영역 자르기 크롭 모달**(자유·1:1·4:3·3:4 비율)
  - SHA-256 해시 기반 중복 업로드 사전 경고(AI 호출·할당량 차감 전 확인)
  - 분석 요청 후에도 등록 화면에 머무르며 연속 업로드 가능(상단 배너에서 진행 중·완료 작업 실시간 폴링 및 원클릭 연속 검토)
- **비동기 멀티모달 AI 분석 파이프라인**
  - **OpenAI / Gemini Structured Output** 기반 굿즈 분류(확정 8종 + `NEEDS_REVIEW`), 이름, 태그, 획득 장소(`suggested_place`), **굿즈 영역 좌표(`subject_bbox`) 자동 크롭 제안**
  - 검토 화면에서 AI 추천 크롭 미리보기를 기본 제안하며, 그대로 저장 시 백엔드 Pillow 크롭 + 구 원본 `EXPIRING` 정리 적용(원본 복원·미세 조정 가능)
  - **Google Cloud Vision `WEB_DETECTION`**(역이미지 검색) + **OpenAI Responses API `web_search`** 선택적 보강으로 현장 한정·전시 굿즈 식별률 및 획득 장소 자동 채움 강화
  - **월간 한도 하드 캡**: Redis Lua 원자적 선차감·Fail-Closed로 Google Vision 무료 한도(기본 950건/월) 및 OpenAI `web_search` 상한(기본 200건/월) 초과 과금 원천 차단
- **굿즈 컬렉션 관리 & 추억 기록**
  - 확정 굿즈 CRUD, **저장된 굿즈 사진 교체**, 획득일·획득 장소·즐겨찾기·메모 기록
  - 이름·메모·획득 장소·태그 통합 검색, 카테고리·태그·즐겨찾기 필터, 정렬(최신순·오래된순·이름순)
- **인증 · 계정 관리 · 운영 관측성**
  - 아이디/비밀번호 로그인, Access Token(30분) + Refresh Token(7일 HttpOnly Cookie, SHA-256 해시 저장 및 원자적 Rotation)
  - 닉네임 변경, 비밀번호 변경(기존 세션 일괄 폐기), 회원 탈퇴(`deleting_at` 격리 및 S3 객체 정리)
  - 사용자별 분석 비용·토큰·성공률·월간 검색 쿼터 통계(`GET /api/v1/analyses/stats`) 및 큐 헬스체크(`GET /api/v1/health`)
- **외부 서비스 연동 (YUME)**
  - Spring Boot 기반 여행 기록 서비스(YUME) 연동을 위한 서버 간 내부 분석 API(`/api/v1/internal/analyses`) 및 `SpotPurchase` 호환 응답 매퍼 제공

---

## 시스템 아키텍처

```mermaid
flowchart LR
    User["Browser / Mobile (React TS)"] --> API["FastAPI Backend"]
    YUME["YUME (Spring Boot)"] -. "X-Internal-Api-Key" .-> API

    API --> PG[("PostgreSQL 16")]
    API --> Redis[("Redis 7 (Rate Limit / Broker)")]
    API --> Storage[("AWS S3 / Local Storage")]

    Redis --> Worker["Celery Worker (analysis 큐)"]
    Redis --> Maint["Celery Worker (maintenance 큐)"]
    Beat["Celery Beat"] --> Redis

    Worker --> Storage
    Worker --> Vision["Google Cloud Vision (선택 · 월 950건 캡)"]
    Worker --> LLM["OpenAI / Gemini Multimodal (+ web_search 선택)"]
    Worker --> PG
    Maint --> PG
    Maint --> Storage
```

---

## 기술 스택


| 영역                      | 기술                                                                                                                     |
| ----------------------- | ---------------------------------------------------------------------------------------------------------------------- |
| **Frontend**            | React 19, TypeScript, Vite                                                                                             |
| **Backend API**         | Python 3.12, FastAPI, SQLAlchemy 2.0, Alembic, Pydantic v2                                                             |
| **Async Queue / Batch** | Celery 5 (전용 `analysis` / `maintenance` 큐 분리 + Beat)                                                                   |
| **Database / Cache**    | PostgreSQL 16, Redis 7 (AOF 영속화)                                                                                       |
| **Object Storage**      | AWS S3 (Private 버킷 + Presigned GET URL) / 로컬 디스크(`local`) / 테스트 인메모리(`fake`)                                           |
| **Multimodal AI**       | OpenAI (`Chat Completions` / `Responses API web_search`), Google Gemini, Google Cloud Vision (`WEB_DETECTION`), `mock` |
| **Infra / CI**          | Docker Compose, GitHub Actions (`.github/workflows/ci.yml`)                                                            |


---

## 핵심 설계 및 신뢰성 포인트

- **엔티티 분리**: 임시 비동기 분석(`analysis_jobs`)과 확정 컬렉션(`goods_items`)을 분리하고, `goods_items.analysis_job_id` UNIQUE FK로 `1작업 = 최대 1굿즈`를 보장합니다.
- **비동기 작업 신뢰성 (Dual Write & Fencing)**:
  - DB `QUEUED` 커밋 후 큐 발행 실패 시 `enqueued_at = NULL`을 유지해 재조정 배치(`reconcile_unqueued_jobs`)로 자동 복구합니다.
  - 워커 완료·고착 복구·수동 재시도는 모두 `(status, attempt_no)` 조건부 UPDATE(Fencing)로 좀비 워커의 덮어쓰기를 차단합니다.
  - `analysis` 큐와 `maintenance` 큐를 분리해 AI 호출이 지연되어도 복구·만료 배치가 기아 상태에 빠지지 않습니다.
- **S3 만료·삭제 정합성**: DB에 등록된 이미지를 삭제할 때는 반드시 DB에서 `EXPIRING` 상태를 선점 커밋한 뒤 S3 `DELETE` → `EXPIRED` 순으로 마감해 고아 객체와 깨진 참조를 방지합니다.
- **장애 격리 (Redis Fail-Closed / Isolation)**: Redis 장애 시 분석 요청·웹 검색 보강은 비용 폭주 방지를 위해 Fail-Closed로 차단하되, 로그인·토큰 재발급·컬렉션 조회/수정/삭제는 정상 동작합니다.

---

## 빠른 시작 (Quick Start)

### 1. 환경 변수 설정

루트 디렉토리에서 `.env.example`을 복사해 `.env`를 생성합니다.

```bash
cp .env.example .env
```

기본값(`STORAGE_BACKEND=local`, `AI_PROVIDER=mock`)으로 외부 API 키 없이 전체 흐름을 바로 체험할 수 있습니다.

### 2. 실행 방법

#### 방법 A: Docker Compose로 전체 스택 실행 (권장)

```bash
# 1) 이미지 빌드 및 DB/Redis/API/Worker/Beat/Frontend 실행
docker compose --profile app up -d --build

# 2) 최초 실행 시 PostgreSQL 테이블 마이그레이션
docker compose --profile app exec backend alembic upgrade head
```

- Frontend: `http://localhost:5173`
- Backend API Docs (Swagger): `http://localhost:8000/docs`
- Health Check: `http://localhost:8000/api/v1/health`

> `.env`를 수정한 뒤에는 `restart`가 아니라 `docker compose --profile app up -d backend worker`로 컨테이너를 재생성해야 변경된 환경 변수가 반영됩니다.

#### 방법 B: DB/Redis만 Docker로 띄우고 로컬 개발 실행

```bash
# 1) PostgreSQL & Redis 실행
docker compose up -d postgres redis

# 2) Backend 의존성 설치 & DB 마이그레이션
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate  /  macOS·Linux: source .venv/bin/activate
pip install -r requirements.txt
alembic upgrade head
uvicorn app.main:app --reload --port 8000

# 3) Celery Worker 실행 (별도 터미널 — Windows 로컬에서는 --pool=solo 필수)
celery -A app.worker.celery_app:celery_app worker -Q analysis,maintenance --loglevel=info --pool=solo

# 4) Celery Beat 실행 (별도 터미널 — 미발행 재조정·고착 복구·24시간 만료 배치 스케줄러)
celery -A app.worker.celery_app:celery_app beat --loglevel=info

# 5) Frontend 실행 (별도 터미널)
cd ../frontend
npm install
npm run dev
```

---

## 주요 환경 변수 (`.env`)


| 변수명                               | 기본값           | 설명                                                                   |
| --------------------------------- | ------------- | -------------------------------------------------------------------- |
| `APP_ENV`                         | `development` | `development` / `test` / `staging` / `production` (운영 시 보안 설정 강제 검증) |
| `STORAGE_BACKEND`                 | `local`       | `local`(로컬 디스크) / `fake`(인메모리 테스트) / `s3`(AWS S3)                    |
| `AI_PROVIDER`                     | `mock`        | `mock` / `openai` / `gemini`                                         |
| `AI_API_KEY`                      | *(비어 있음)*     | OpenAI 또는 Gemini API 키 (`AI_PROVIDER != mock`일 때 필수)                 |
| `AI_MODEL_NAME`                   | *(비어 있음)*     | 사용할 멀티모달 모델명                                                         |
| `GOOGLE_VISION_ENABLED`           | `false`       | Google Cloud Vision `WEB_DETECTION` 역이미지 검색 활성화 여부                   |
| `GOOGLE_VISION_API_KEY`           | *(비어 있음)*     | Google Cloud Vision API 키 (Cloud Vision API 전용 제한 권장)                |
| `GOOGLE_VISION_MONTHLY_LIMIT`     | `950`         | 월간 호출 하드 캡 (무료 월 1,000건 대비 50건 안전 버퍼, 미국 태평양 시간 기준)                  |
| `OPENAI_WEB_SEARCH_ENABLED`       | `false`       | OpenAI Responses API `web_search` 보강 활성화 여부                          |
| `OPENAI_WEB_SEARCH_MONTHLY_LIMIT` | `200`         | 월간 웹 검색 하드 캡 (UTC 월 기준)                                              |
| `INTERNAL_API_KEY`                | *(비어 있음)*     | YUME 내부 연동 API 인증 키 (미설정 시 내부 API `503` 비활성)                         |


---

## 테스트 및 검증

모든 자동화 테스트는 Storage(`fake`)와 AI(`mock` / `httpx.MockTransport`) 인터페이스를 분리해 **외부 네트워크·과금 없이 독립 실행**됩니다.

```bash
# Backend 테스트 (PostgreSQL / Redis 실행 상태)
cd backend
pytest -q

# Frontend 타입 체크 및 프로덕션 빌드
cd frontend
npx tsc --noEmit
npm run build
```

---

## 프로젝트 구조

```text
GEM/
├── backend/
│   ├── alembic/                 # DB 스키마 마이그레이션
│   ├── app/
│   │   ├── api/v1/              # Auth, Analyses, Goods, Internal(YUME), Health 라우터
│   │   ├── core/                # 설정 검증, 예외, 보안(JWT/Argon2), JSON 로깅
│   │   ├── models/              # SQLAlchemy 2.0 ORM 모델 (6개 테이블 + ai_call_logs)
│   │   ├── schemas/             # Pydantic 요청/응답 및 AI 출력 스키마
│   │   ├── services/            # AI 어댑터, Google Vision, Rate Limit/Quota, Storage, 이미지 검증
│   │   └── worker/              # Celery 앱, 분석 워커, 장애 복구·만료 배치
│   ├── scripts/                 # 모델 비교 벤치마크 스크립트
│   └── tests/                   # pytest 통합·단위 테스트 (49개)
├── frontend/
│   └── src/
│       ├── api/                 # API 클라이언트 및 토큰 자동 재발급
│       ├── components/          # 업로드/크롭/검토, 컬렉션, 상세 모달, 통계·계정 모달
│       ├── types/               # TypeScript API 타입 정의
│       └── utils/               # 클라이언트 리사이징·크롭·SHA-256 해시
├── docs/
│   ├── design/                  # 기획서, 의사결정(DEC-001~020), 상태 머신, DB/API 스키마
│   ├── architecture/            # 시스템 구조 및 비동기 큐·Redis·Celery 가이드
│   └── phases/                  # Phase 0~5 단계별 구현 계획
├── infra/postgres/              # 테스트 DB 초기화 스크립트
├── .github/workflows/ci.yml     # Backend(pytest) + Frontend(build) + Docker 빌드 CI
└── docker-compose.yml
```

---

## 문서 안내

### 기획 및 설계 (`docs/design/`)

- [기획서 (plan.md)](./docs/design/plan.md)
- [의사결정 기록 (decisions.md)](./docs/design/decisions.md)
- [분석 작업 상태 흐름 및 장애 대응 (analysis-flow.md)](./docs/design/analysis-flow.md)
- [AI 분석 출력 스키마 (ai-schema.md)](./docs/design/ai-schema.md)
- [DB 스키마 설계 (db-schema.md)](./docs/design/db-schema.md)
- [MVP API 명세 (api-spec.md)](./docs/design/api-spec.md)
- [YUME(Spring Boot) 연동 설계 (yume-integration.md)](./docs/design/yume-integration.md)

### 아키텍처 (`docs/architecture/`)

- [전체 시스템 구조 (system-overview.md)](./docs/architecture/system-overview.md)
- [비동기 큐 및 Redis·Celery 인프라 가이드 (async-queue-redis-celery.md)](./docs/architecture/async-queue-redis-celery.md)

### 단계별 구현 계획 (`docs/phases/`)

- [Phase 0. 프로젝트 셋업 & 로컬 인프라](./docs/phases/phase-0-setup.md)
- [Phase 1. DB 마이그레이션 & 인증 시스템](./docs/phases/phase-1-auth-db.md)
- [Phase 2. 이미지 업로드 & 비동기 AI 분석 파이프라인](./docs/phases/phase-2-analysis-pipeline.md)
- [Phase 3. 굿즈 컬렉션 CRUD & 태그 필터링](./docs/phases/phase-3-goods-collection.md)
- [Phase 4. 장애 복구 배치 (Celery Beat) & 신뢰성 검증](./docs/phases/phase-4-recovery-tests.md)
- [Phase 5. 프론트엔드 (React TS) & E2E 통합](./docs/phases/phase-5-frontend-e2e.md)