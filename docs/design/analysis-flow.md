# 분석 작업(AnalysisJob) 상태 흐름 및 처리 설계

이미지 업로드부터 AI 분석, 사용자 확인·수정, 컬렉션 저장, 미저장 정리까지의 상태 전이와 장애 대응 정책을 정의한다.

---

## 1. 상태 머신 (State Machine)

```mermaid
stateDiagram-v2
    [*] --> QUEUED: 이미지 업로드 & 분석 요청
    QUEUED --> PROCESSING: Celery 워커 작업 시작
    PROCESSING --> QUEUED: 일시 오류 (재시도 대기, 최대 2회)
    PROCESSING --> SUCCEEDED: AI 분석 성공 (제안 결과 저장, expires_at=+24h)
    PROCESSING --> FAILED: 영구 오류 또는 재시도 초과 (expires_at=+24h)
    FAILED --> QUEUED: 사용자가 재시도 요청 (expires_at 초기화)
    SUCCEEDED --> SAVED: 사용자가 확인·수정 후 굿즈 저장
    FAILED --> SAVED: 분석 실패 시 사용자가 직접 입력해 수동 저장
    SAVED --> EXPIRING: 굿즈 삭제 시 S3 정리 대상으로 전환
    SUCCEEDED --> EXPIRING: 만료 배치 조건부 선점 (expires_at <= NOW)
    FAILED --> EXPIRING: 만료 배치 조건부 선점 (expires_at <= NOW)
    EXPIRING --> EXPIRED: S3 이미지 삭제 완료
```

| 상태 | 설명 | 클라이언트(프론트) 동작 |
|---|---|---|
| `QUEUED` | S3 업로드 + DB 기록 + Celery 큐 발행 완료 | Polling 지속 ("분석 대기 중") |
| `PROCESSING` | Celery 워커가 멀티모달 AI API 호출 중 | Polling 지속 ("분석 중") |
| `SUCCEEDED` | AI 제안 결과(종류·이름·외형 특징) 저장 완료 | Polling 종료, 수정·저장 폼 표시 |
| `FAILED` | 분석 실패 (`error_code`, `error_message` 기록) | Polling 종료, 실패 안내 및 재시도 버튼 |
| `SAVED` | `GoodsItem` 생성 및 연결 완료 (이미지 영구 보존) | 컬렉션 저장 완료 화면 |
| `EXPIRING` | 만료 배치가 삭제 대상으로 선점 (저장·재시도 차단, S3 삭제 진행 중) | 만료 안내 |
| `EXPIRED` | S3 이미지 삭제까지 완료된 최종 만료 상태 | 만료 안내 |

---

## 2. 단계별 처리 시퀀스

### ① 분석 요청 (`POST /api/v1/analyses`)
1. 프론트엔드에서 긴 변 1024px로 리사이징된 이미지를 Multipart로 전송 (`Idempotency-Key` 헤더 포함).
2. FastAPI에서 인증 확인 후 **`Idempotency-Key` 중복 확인을 먼저 수행**: 동일 키의 기존 요청이 있으면 Rate Limit을 차감하지 않고 기존 `job_id` 반환.
3. 신규 요청에 대해서만 Redis Rate Limit 검사 및 차감 (사용자당 **분당 20회 / 일 50회**, KST 자정 리셋, 서버 자동 재시도는 미차감).
4. 파일 검증(실제 이미지 디코딩, 허용 포맷·해상도·용량 상한) 후 S3 단일 경로(`images/{user_id}/{job_id}.<ext>`)에 업로드.
5. PostgreSQL에 `AnalysisJob(status='QUEUED', queued_at=NOW(), enqueued_at=NULL)` 저장 및 커밋.
   - DB 저장 실패 또는 동시 중복 요청으로 `UNIQUE(user_id, idempotency_key)` 충돌이 발생하면, 방금 업로드한 자기 S3 객체를 즉시 보상 삭제하고(중복 충돌 시 중복 차감된 Rate Limit 카운터도 보상), 충돌 케이스에서는 기존 `job_id`를 반환한다.
6. Celery 태스크 발행 시도 → 성공 시 `WHERE id = :id AND status = 'QUEUED' AND attempt_no = :observed_attempt AND enqueued_at IS NULL` 조건으로 `enqueued_at = NOW()` 업데이트 후 `202 Accepted`와 `job_id` 반환. (발행 중 예외·타임아웃이 나더라도 `FAILED`로 단정하지 않고 `QUEUED` + `enqueued_at = NULL` 유지)

### ② 상태 조회 (`GET /api/v1/analyses/{job_id}`)
- 본인 소유(`user_id`) 검증 후 Short Polling(1.5~2초 간격) 응답 반환.
- `status`와 함께 `SUCCEEDED` 시 정제된 `suggestion` DTO, `FAILED` 시 실패 사유 반환.

### ③ 비동기 분석 실행 (Celery Worker)
1. **선점 및 회차 발급**:
   `UPDATE analysis_jobs SET status='PROCESSING', processing_started_at=NOW(), attempt_no=attempt_no+1 WHERE id=:id AND status='QUEUED' AND (next_retry_at IS NULL OR next_retry_at <= NOW()) RETURNING attempt_no`로 중복·조기 실행 차단 및 실행 회차(`my_attempt`) 획득.
2. S3 이미지를 멀티모달 AI 모델 API에 전달해 구조화 JSON 응답 수신 (Celery `soft_time_limit=45s`, `time_limit=60s`).
3. **완료 시 조건부 UPDATE (Fencing 패턴)**:
   - 성공 시: `WHERE id=:id AND status='PROCESSING' AND attempt_no=:my_attempt` 조건으로 `status='SUCCEEDED'`, `expires_at=NOW()+24h`, 원본 `result_json`, 관측 메타데이터(`model_name`, `prompt_version`, `input_tokens`, `output_tokens`, `estimated_cost_usd`, `latency_ms`) 기록.
   - 실패 시: 일시 오류(타임아웃, 429, 5xx)이고 `retry_count < 2`이면 동일 조건으로 `status='QUEUED'`, `queued_at=NOW()`, `next_retry_at=NOW()+backoff`, `enqueued_at=NULL`, `retry_count += 1`로 갱신한 뒤 워커가 Celery `countdown=backoff`로 직접 재예약한다(재예약 발행이 유실될 경우 재조정 배치가 안전망으로 복구). 영구 오류 또는 재시도 한도 초과 시 `status='FAILED'`, `expires_at=NOW()+24h`, `error_code`, `error_message` 기록.
   - 조건 불일치(0건 수정)면 이미 고착 복구로 다음 회차가 시작된 좀비 워커이므로 결과를 조용히 폐기.

### ④ 실패 재시도 (`POST /api/v1/analyses/{job_id}/retry`)
- 조건부 UPDATE(`WHERE id=:id AND user_id=:uid AND status='FAILED' AND (expires_at IS NULL OR expires_at > NOW())` 및 `retryable == true`)로 저장·만료 배치와의 경쟁을 차단하며, Rate Limit 검사 후 `status='QUEUED'`, `queued_at=NOW()`, `next_retry_at=NULL`, `enqueued_at=NULL`, `retry_count=0`, `expires_at=NULL`, `error_code=NULL`, `error_message=NULL`, `completed_at=NULL`, `processing_started_at=NULL`로 초기화하고 Celery 태스크 재발행.

### ⑤ 굿즈 저장 (`POST /api/v1/goods`) 및 삭제 (`DELETE /api/v1/goods/{goods_id}`)
- **저장**: 사용자가 검토·수정한 최종 정보와 `analysis_job_id`를 전송하며, **단일 DB 트랜잭션**으로 처리한다.
  1. `AnalysisJob`이 본인 소유이며 `status IN ('SUCCEEDED', 'FAILED')`이고 `(expires_at IS NULL OR expires_at > NOW())`인지 확인 (`SELECT ... FOR UPDATE` 잠금으로 중복 저장 및 만료 배치와의 경쟁 차단. 만료 시각 경과 시 `410 Gone`, 실패 상태에서도 만료 전이면 직접 입력 저장 허용).
  2. `GoodsItem` 생성 (`goods_items.analysis_job_id` UNIQUE FK로 DB 레벨 1:1 보장, S3 이미지 키는 기존 경로 그대로 참조) 및 `tags` / `goods_item_tags` 저장.
  3. `AnalysisJob.status = 'SAVED'`, `expires_at = NULL` 업데이트.
- **삭제**: 단일 DB 트랜잭션에서 `goods_items` 삭제 + 연결된 `analysis_jobs.status = 'EXPIRING'` 전환 후 즉시 S3 `DELETE`를 시도한다. 성공 시 `EXPIRED`로 마감하고, 실패 시 기존 만료 배치가 `EXPIRING` 상태를 잡아 자동 재시도한다.

### ⑥ 미저장 정리 배치 (Celery Beat — 2단계 선점 방식)
1. **1단계 선점 및 DB 커밋**: `UPDATE analysis_jobs SET status = 'EXPIRING' WHERE status IN ('SUCCEEDED', 'FAILED') AND expires_at <= NOW() RETURNING id, image_key`를 실행하고 **반드시 DB 트랜잭션을 커밋**한다.
   - 직전에 사용자가 저장(`SAVED`)하거나 재시도(`QUEUED`)했다면 조건 불일치로 선점되지 않아 이미지 유실을 방지한다.
   - 반대로 배치가 먼저 `EXPIRING`으로 선점·커밋했다면 이후 들어온 저장/재시도 요청은 상태 불일치(`409/410`)로 거절된다.
2. **2단계 S3 삭제 및 마감**: 선점 커밋이 끝난 작업과 이전 배치 중단으로 남아 있는 `EXPIRING` 작업의 S3 객체를 `DELETE`(멱등 연산)한 뒤 `status = 'EXPIRED'`로 업데이트한다.

---

### ⑦ 미발행 큐 재조정 배치 (Celery Beat — Dual Write 복구)
- 1분마다 실행하여 `status = 'QUEUED' AND enqueued_at IS NULL AND (next_retry_at IS NULL OR next_retry_at <= NOW()) AND queued_at <= NOW() - INTERVAL '30 seconds'`인 작업의 `(id, attempt_no, queued_at)`을 조회해 Celery에 재발행하고 `WHERE id = :id AND status = 'QUEUED' AND attempt_no = :observed_attempt AND queued_at = :observed_queued_at AND enqueued_at IS NULL` 조건으로 `enqueued_at = NOW()`를 기록한다.
- Redis 장기 장애 등으로 `status = 'QUEUED'`가 `queued_at` 기준 10분 이상 지속된 작업은 `WHERE id = :id AND status = 'QUEUED' AND attempt_no = :observed_attempt AND queued_at <= NOW() - INTERVAL '10 minutes'` 조건으로 `status = 'FAILED'`(`error_code = 'QUEUE_UNAVAILABLE'`, `expires_at = NOW() + 24h`)로 마감한다.

### ⑧ 고착 작업 복구 배치 (Celery Beat — 워커 크래시 복구)
- 1분마다 실행하여 `status = 'PROCESSING' AND processing_started_at <= NOW() - INTERVAL '3 minutes'`인 고착 작업의 `(id, attempt_no, retry_count)`를 조회한다.
- 조회 직후 정상 워커가 완료한 상태를 되돌리지 않도록 반드시 **`WHERE id = :id AND status = 'PROCESSING' AND attempt_no = :observed_attempt AND processing_started_at <= NOW() - INTERVAL '3 minutes'`** 조건부 UPDATE로 전이한다.
  - `retry_count < 2`이면 `status = 'QUEUED'`, `queued_at = NOW()`, `next_retry_at = NULL`, `enqueued_at = NULL`, `retry_count += 1`로 재큐잉하고, 한도 초과 시 `status = 'FAILED'`(`error_code = 'WORKER_TIMEOUT'`, `expires_at = NOW() + 24h`)로 마감한다.

> **보장 범위 참고**: 복구·만료 배치는 Celery Beat/Worker 위에서 동작하므로, Redis 또는 모든 워커가 전면 중단된 동안에는 배치 실행도 지연되며 인프라 복구 직후 자동으로 밀린 작업을 회복한다.

---

## 3. 정합성 및 장애 대응 요약

| 장애 시나리오 | 대응 전략 |
|---|---|
| 분석 버튼 연타 / 네트워크 재전송 | Rate Limit 차감 전에 `Idempotency-Key` 먼저 확인해 동일 `job_id` 반환 |
| 워커 메시지 중복 수신 | `WHERE id = :id AND status = 'QUEUED'` 조건부 업데이트로 1회만 실행 |
| 워커 크래시로 `PROCESSING` 고착 | 3분 임대 만료 시 고착 복구 배치가 재큐잉 또는 `FAILED` 마감 |
| 좀비 워커의 늦은 결과 덮어쓰기 | 완료 시 `WHERE status = 'PROCESSING' AND attempt_no = :my_attempt` (Fencing 패턴)으로 이전 회차 결과 폐기 |
| 만료 배치 ↔ 굿즈 저장 동시 충돌 | 배치가 먼저 DB에서 `EXPIRING`으로 조건부 선점 후 S3 삭제 (경쟁 시 한쪽만 성공) |
| S3 업로드 성공 후 DB 저장 실패 | 예외 시 즉시 S3 삭제 시도(보상) + 추후 고아 객체 점검 배치 |
| DB 저장 성공 후 Redis/Celery 발행 실패·타임아웃 | `FAILED`로 덮어쓰지 않고 `QUEUED(enqueued_at=NULL)` 유지 → 1분 주기 재조정 배치가 재발행 (10분 초과 시 `FAILED` 마감) |
| 굿즈 저장 버튼 연타 | `AnalysisJob` 행 잠금(`SELECT ... FOR UPDATE`) + `goods_items.analysis_job_id` UNIQUE 제약으로 1회만 생성 |
| Redis 장애 (Rate Limit·브로커 불가) | 분석 요청/재시도는 Fail-Closed(`503`)로 AI 비용 폭주 차단. 로그인·토큰 재발급(`refresh_tokens` DB 저장)·컬렉션 조회·수정·삭제(`/goods`, `/tags`)는 모두 정상 동작(기능 격리) |
| Celery 워커만 장애 (Redis 정상) | 분석 요청은 큐에 정상 적재되어 복구 시 자동 소화. 10분 초과 지연 시 `FAILED` 마감되며 사용자는 수동 저장으로 우회 가능 |
