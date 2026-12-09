# Phase 4. 장애 복구 배치 (Celery Beat) & 신뢰성 검증

## 목표
설계한 3종의 주기적 복구·정리 배치를 구현하고, 동시성·경쟁 조건·인프라 장애 시나리오를 자동화 테스트로 검증해 백엔드 포트폴리오 수준의 신뢰성을 확보한다.

## 참고 설계 문서
- [analysis-flow.md](../design/analysis-flow.md) (`⑥`, `⑦`, `⑧`, `3. 정합성 및 장애 대응 요약`)
- [decisions.md](../design/decisions.md) (`DEC-012`, `DEC-013`)

## 작업 체크리스트
- [x] Celery Beat 스케줄러 구성 (`docker-compose.yml` 및 `celery_app.py` `beat_schedule`)
- [x] **배치 1 — 미저장 만료 정리 배치** (10분 주기):
  - [x] `status IN ('SUCCEEDED', 'FAILED') AND expires_at <= NOW()` 조건부 `EXPIRING` 선점 및 **DB 커밋**
  - [x] 커밋 완료된 `EXPIRING` 작업의 S3 객체 `DELETE` → `EXPIRED` 마감
- [x] **배치 2 — 미발행 큐 재조정 배치** (1분 주기):
  - [x] `status = 'QUEUED' AND enqueued_at IS NULL AND (next_retry_at IS NULL OR next_retry_at <= NOW()) AND queued_at <= NOW() - 30s` 재발행
  - [x] `queued_at` 10분 초과 작업 `FAILED (QUEUE_UNAVAILABLE)` 마감
- [x] **배치 3 — 고착 작업 복구 배치** (1분 주기):
  - [x] `status = 'PROCESSING' AND processing_started_at <= NOW() - 3m` 감지
  - [x] `WHERE id=:id AND status='PROCESSING' AND attempt_no=:observed_attempt` Fencing 조건부 UPDATE로 재큐잉 또는 `FAILED (WORKER_TIMEOUT)` 마감
- [x] 만료된 `refresh_tokens` 정리 배치 (일 1회)
- [x] **핵심 동시성·장애 시나리오 테스트 작성**:
  - [x] 만료 배치 선점 ↔ 굿즈 저장 및 만료 배치 ↔ 수동 재시도 동시 충돌 테스트 (한쪽만 성공, 저장된 이미지 절대 미삭제 검증)
  - [x] 이전 배치 중단·굿즈 삭제 S3 실패로 남아 있는 `EXPIRING` 작업 재처리 → `EXPIRED` 마감 테스트
  - [x] 좀비 워커(이전 `attempt_no`)의 늦은 결과 덮어쓰기 차단 및 큐 발행·10분 마감 회차 검증 테스트
  - [x] DB 커밋 후 큐 발행 실패 시 재조정 배치 자동 복구 테스트
  - [x] Redis 장애 모킹 시: 분석 요청 `503` Fail-Closed vs 로그인·`/auth/refresh`·`/auth/me`(`quota: null`)·`/goods` 조회·수정·삭제 정상 동작 검증

## 완료 기준 (DoD)
- 3종 복구 배치가 Celery Beat에서 정상 스케줄링·실행됨
- 모든 동시성·장애 시나리오 포함 백엔드 `pytest` 전체 통과
- 장애 복구 테스트 결과 및 동작 로그를 포트폴리오 증빙 자료로 정리 가능
