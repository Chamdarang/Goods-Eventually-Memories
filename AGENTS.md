# AGENTS.md — GEM (Goods, Eventually Memories)

이 저장소에서 작업하는 모든 에이전트는 코드를 작성·수정하기 전에 아래 문서와 핵심 설계 원칙을 따른다.

---

## 1. 프로젝트 개요 및 기술 스택
키링·마그넷 같은 굿즈를 촬영·업로드하면 멀티모달 AI가 종류·이름·외형 특징을 제안하고, 사용자가 검토·수정한 뒤 컬렉션에 저장·필터링하는 웹서비스다.

- **Frontend**: React (TypeScript, Vite)
- **Backend API**: Python (FastAPI, SQLAlchemy 2.0, Alembic)
- **Async Queue / Worker**: Redis + Celery (Worker & Beat)
- **Database**: PostgreSQL (로컬 Docker)
- **Object Storage**: AWS S3 (Private 버킷 + 단기 Presigned GET URL)

---

## 2. 문서 위치 (Source of Truth)
- **기획·설계 (`docs/design/`)**
  - `docs/design/plan.md` — 서비스 개요 및 MVP 범위
  - `docs/design/decisions.md` — 확정된 모든 의사결정 (`DEC-001`~)
  - `docs/design/analysis-flow.md` — 상태 머신, 시퀀스, 장애 복구 및 경쟁 조건 방어
  - `docs/design/ai-schema.md` — 굿즈 종류 Enum 및 AI Structured Output 규격
  - `docs/design/db-schema.md` — PostgreSQL 6개 테이블, 제약조건, 인덱스
  - `docs/design/api-spec.md` — MVP REST API 명세
- **단계별 구현 계획 (`docs/phases/`)**
  - `docs/phases/phase-0-setup.md` ~ `phase-5-frontend-e2e.md`

---

## 3. 반드시 지켜야 할 설계 불변식 (Invariants)
1. **엔티티 분리**: `analysis_jobs`(임시/비동기 분석)와 `goods_items`(확정 컬렉션)는 분리 유지. `goods_items.analysis_job_id` UNIQUE FK로 1작업 = 최대 1굿즈 보장.
2. **이미지 정책**: 프론트엔드에서 긴 변 1024px 단일 규격으로 리사이징. 서버는 최대 2MB, WebP/JPEG/PNG, Pillow 실제 디코딩, 최대 2048px 검증. S3는 단일 경로(`images/{user_id}/{job_id}.<ext>`)를 유지하며 저장 시 이동(COPY+DELETE)하지 않는다.
3. **만료·삭제 정합성**: DB에 등록된 작업의 S3 객체를 지우기 전에는 반드시 DB에서 `EXPIRING`으로 조건부 선점·**커밋 완료 후** S3 `DELETE` → `EXPIRED`로 마감한다. 굿즈 삭제 시에도 연결 작업을 `EXPIRING`으로 전환해 동일 경로로 정리한다. *(예외: 업로드 직후 DB 저장 실패나 `Idempotency-Key` UNIQUE 충돌로 DB 행이 생성되지 않은 자기 S3 객체는 즉시 보상 삭제한다.)*
4. **비동기 작업 신뢰성 (Fencing & Dual Write)**:
   - DB `QUEUED` 커밋 후 큐 발행 실패·타임아웃 시 `FAILED`로 덮어쓰지 않고 `enqueued_at = NULL`을 유지해 재조정 배치로 복구한다.
   - 워커 완료, 고착 복구 배치, 수동 재시도는 모두 `status`와 `attempt_no` 조건부 UPDATE를 사용해 좀비 워커 및 배치 간 덮어쓰기를 차단한다.
   - 대기 시간 기준은 `created_at`이 아닌 `queued_at`과 `next_retry_at`을 사용한다.
5. **멱등성과 Rate Limit**: `POST /api/v1/analyses`는 `Idempotency-Key` 중복 확인을 Rate Limit 차감보다 먼저 수행한다. 분석 Rate Limit(분당 20회 / 일 50회, KST 자정 리셋)은 Redis 장애 시 Fail-Closed(`503`).
6. **인증 및 장애 격리**: 아이디(`username`)/비밀번호 로그인(이메일 미수집). Access Token(30분, Bearer) + Refresh Token(7일, HttpOnly Cookie, PostgreSQL `refresh_tokens`에 SHA-256 해시 저장 + 단일 트랜잭션 원자적 Rotation). Redis 장애 시에도 로그인·재발급·컬렉션 조회·수정·삭제는 정상 동작해야 한다.
7. **소유권 및 데이터 제약**: 모든 단건 리소스·Presigned URL 발급 시 `user_id` 본인 소유 검증(타인 리소스는 `404`). `goods_items` 저장 시 `NEEDS_REVIEW`는 미허용(확정 8종 필수).
8. **AI 출력 분리**: AI 원본 JSON은 `analysis_jobs.result_json`에 보존하고, API 응답은 프론트 폼용 정제 DTO(`suggestion`)로 변환해 반환한다.

---

## 4. 작업 및 문서 동기화 규칙
- 구현은 `docs/phases/phase-0-setup.md`부터 순서대로 진행하며, 각 Phase의 완료 기준(DoD)을 검증한 뒤 다음 단계로 넘어간다.
- 구현 중 기획·설계 변경이 발생하면 반드시 `docs/design/decisions.md`에 결정 기록을 추가하고 관련 설계 문서를 함께 갱신한다.
- 새로운 기술·라이브러리를 요구사항 없이 임의로 추가하지 않는다.

---

## 5. 개발·테스트·보안 실행 규칙
- **비밀정보 보호**: `.env`, AWS 자격증명, AI API 키, JWT 시크릿 등 민감 정보는 절대 코드나 Git에 커밋하지 않는다. (`.env.example`에 키 이름만 기록)
- **외부 의존성 추상화**: S3(`StorageClient`)와 멀티모달 AI(`AIAnalyzer`)는 인터페이스로 분리해, `pytest` 자동화 테스트는 외부 네트워크·과금 없이 독립 실행되도록 유지한다.
- **Windows 로컬 개발 주의**: Celery 5.x는 Windows에서 기본 `prefork` 풀이 동작하지 않으므로 로컬 실행 시 `--pool=solo`를 사용하거나 Docker 컨테이너에서 Worker/Beat를 실행한다.
- **로컬 쿠키·CORS**: Refresh Token 쿠키의 `Secure` 속성은 환경변수(`COOKIE_SECURE`, 로컬 `false` / 운영 `true`)로 분기하고, FastAPI CORS는 `allow_credentials=True` + 명시적 Origin(와일드카드 `*` 금지)을 사용한다.
- **작업 완료 전 필수 검증**:
  - Backend 변경 시: `pytest` 전체 통과 확인
  - Frontend 변경 시: `tsc --noEmit` 및 `npm run build` 통과 확인
