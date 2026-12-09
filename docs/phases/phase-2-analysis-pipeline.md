# Phase 2. 이미지 업로드 & 비동기 AI 분석 파이프라인

## 목표
리사이징 이미지 검증·S3 업로드부터 비동기 Celery 워커 분석, Polling 상태 조회, 재접속 복구, 실패 재시도까지 핵심 파이프라인을 완성하고 실제 굿즈 사진으로 AI 모델을 선정·연동한다.

## 참고 설계 문서
- [analysis-flow.md](../design/analysis-flow.md)
- [ai-schema.md](../design/ai-schema.md)
- [api-spec.md](../design/api-spec.md) (`3. 이미지 분석`)
- [decisions.md](../design/decisions.md) (`DEC-002`, `DEC-003`, `DEC-007`, `DEC-009`, `DEC-010`, `DEC-012`)

## 작업 체크리스트

### Step 2-A. Mock AI 기반 비동기 파이프라인 완성 및 테스트
- [ ] 서버 이미지 검증 유틸 (최대 2MB, WebP/JPEG/PNG, Pillow 실제 디코딩, 가로/세로 최대 2048px)
- [ ] `StorageClient` 인터페이스 추상화 및 구현:
  - [ ] `S3StorageClient` (`images/{user_id}/{job_id}.<ext>` 업로드, 삭제, 1시간 단기 Presigned GET URL 발급)
  - [ ] 테스트·로컬 독립 실행용 `FakeStorageClient` (외부 S3 호출 없이 `pytest` 검증)
- [ ] Redis Rate Limiter 구현 (사용자당 분당 5회 / 일 50회, KST 자정 리셋, Redis 장애 시 Fail-Closed `503`)
- [ ] `POST /api/v1/analyses`:
  - [ ] `Idempotency-Key` 우선 확인 (중복 요청 시 할당량 미차감 + 기존 `job_id` 반환)
  - [ ] DB 저장 실패 및 동시 중복 요청 `UNIQUE` 충돌 시 자기 S3 객체 보상 삭제 (충돌 시 중복 차감된 Rate Limit 카운터 보상 + 기존 `job_id` 반환)
  - [ ] DB `QUEUED(queued_at=NOW(), enqueued_at=NULL)` 커밋 → Celery 발행 → 조건부(`attempt_no`) `enqueued_at=NOW()` 업데이트
- [ ] `AIAnalyzer` 인터페이스 추상화 + `MockAIAnalyzer` 및 Celery 분석 워커 구현:
  - [ ] 선점 및 회차 발급 (`WHERE id=:id AND status='QUEUED' AND (next_retry_at IS NULL OR next_retry_at <= NOW())`, `attempt_no += 1`)
  - [ ] 완료 시 Fencing 조건부 UPDATE (`WHERE id=:id AND status='PROCESSING' AND attempt_no=:my_attempt`)
  - [ ] 일시 오류 지수 백오프 자동 재시도(최대 2회, `next_retry_at` 기록 + 워커가 Celery `countdown`으로 직접 재예약) 및 영구/일시 `retryable` 매핑
  - [ ] 관측 메타데이터(`model_name`, `prompt_version`, `input/output_tokens`, `estimated_cost_usd`, `latency_ms`) 누적 기록
- [ ] 조회·재시도 API 구현:
  - [ ] `GET /api/v1/analyses/{job_id}` (소유권 검증, LLM 원본 → `suggestion` DTO 변환, `SAVED`/`EXPIRED` 처리)
  - [ ] `GET /api/v1/analyses/pending` (만료 전 미저장 최근 10건 조회)
  - [ ] `POST /api/v1/analyses/{job_id}/retry` (조건부 UPDATE로 경쟁 차단, 이전 오류/시각 초기화)

### Step 2-B. 멀티모달 AI 모델 비교 실험 & 실연동
- [ ] 실제 굿즈 사진 15~30장 테스트셋 준비 (잘 찍힌 사진 + 고리/자석 안 보이는 애매한 사진 + 배경 복잡한 사진)
- [ ] 후보 모델별 분류 정확도, `NEEDS_REVIEW` 적절성, 스키마 준수율, 평균 응답시간, 장당 비용 측정 및 기록
- [ ] 선정된 모델의 `AIAnalyzer` 구현체 작성 (Pydantic Structured Output → `result_json` 저장 및 `suggestion` DTO 변환)

## 완료 기준 (DoD)
- 이미지 업로드 → `QUEUED` → `PROCESSING` → `SUCCEEDED` 전체 비동기 흐름이 실제 AI 모델로 동작
- `Idempotency-Key` 중복 요청(동시 충돌 포함), 분당 5회·일 50회 초과(`429` + `Retry-After`) 및 KST 자정 리셋, 잘못된 이미지(`400`), 타인 작업 조회(`404`) 테스트 포함 백엔드 `pytest` 전체 통과
- AI 모델 비교 실험 결과 및 선택 근거가 문서로 기록됨
