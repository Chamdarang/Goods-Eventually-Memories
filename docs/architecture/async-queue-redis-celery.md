# 비동기 큐 구조 및 Redis·Celery 인프라 학습 가이드

GEM의 비동기 작업 파이프라인을 읽고 학습할 수 있도록 **① 기능·설계 관점**과 **② Redis·Celery·Docker 인프라 관점**으로 나누어 정리한 문서입니다.

---

# Part 1. 기능적 측면 — 왜 비동기 큐를 쓰고, 어떻게 안전하게 설계했는가?

## 1. 동기 방식의 한계 vs 비동기 큐의 장점

만약 `POST /api/v1/analyses` 안에서 FastAPI가 직접 AI API를 호출하고 끝날 때까지 기다린다면(동기 방식) 다음 문제가 생깁니다.

1. **HTTP 연결 점유 & 타임아웃**: AI 모델 응답이 2~15초 걸리면 그 시간 동안 API 서버 워커 스레드가 묶이고, 프록시/모바일 네트워크가 중간에 끊기기 쉽습니다.
2. **재시도·장애 복구 불가**: AI API가 `429`(한도 초과)나 `503`을 냈을 때, 사용자가 연결을 끊어버리면 서버가 백그라운드에서 지수 백오프 재시도를 이어갈 수 없습니다.
3. **트래픽 급증(버스트) 방어 불가**: 동시에 50명이 분석을 누르면 API 서버가 그대로 AI API에 50개를 쏟아붓다 전체 서버가 느려집니다.

**비동기 큐 구조**로 바꾸면:
- API 서버는 이미지 검증·저장·DB 기록·큐 발행만 **수십 ms 안에 끝내고 `202 Accepted` + `job_id`를 즉시 반환**합니다.
- 실제 무거운 AI 호출은 별도 프로세스(Celery Worker)가 큐에서 하나씩 꺼내 처리하고, 클라이언트는 `GET /api/v1/analyses/{job_id}`를 1.5초마다 조회(**Short Polling**)합니다.

```mermaid
sequenceDiagram
    participant C as 브라우저 (React)
    participant A as FastAPI API
    participant DB as PostgreSQL
    participant R as Redis (Queue/RateLimit)
    participant W as Celery Worker
    participant AI as OpenAI / Gemini

    C->>A: POST /analyses (이미지 + Idempotency-Key)
    A->>DB: 1) Idempotency-Key 중복 확인
    A->>R: 2) Rate Limit 차감 (분당 20 / 일 50)
    A->>DB: 3) AnalysisJob(QUEUED, enqueued_at=NULL) 커밋
    A->>R: 4) Celery 태스크 발행 (LPUSH)
    A->>DB: 5) enqueued_at = NOW() 기록
    A-->>C: 202 Accepted { job_id }

    loop 1.5초 Short Polling
        C->>A: GET /analyses/{job_id}
        A->>DB: 상태 조회
        A-->>C: status: QUEUED / PROCESSING
    end

    R->>W: 태스크 소비 (BRPOP)
    W->>DB: 선점 UPDATE (QUEUED → PROCESSING, attempt_no + 1)
    W->>AI: 이미지 분석 요청 (Structured Output)
    AI-->>W: JSON 결과 + 토큰 수
    W->>DB: Fencing UPDATE (WHERE attempt_no = my_attempt → SUCCEEDED)

    C->>A: GET /analyses/{job_id}
    A-->>C: status: SUCCEEDED + 정제된 suggestion DTO
```

---

## 2. 비동기 시스템에서 실제로 터지는 5가지 문제와 GEM의 해법

비동기 큐를 도입하면 **"두 시스템(PostgreSQL + Redis + Storage + Worker)이 따로 움직인다"**는 특성 때문에 동기 방식에는 없던 동시성·장애 문제가 생깁니다. GEM은 아래 5가지 패턴으로 이를 해결했습니다.

### 문제 ① 중복 요청 & 동시 클릭 (Idempotency)
- **상황**: 모바일 네트워크가 느려 사용자가 "분석 요청"을 연타하거나 클라이언트가 재전송함.
- **해결** (`backend/app/api/v1/analyses.py`):
  - 요청 헤더 `Idempotency-Key`를 **Rate Limit 차감보다 먼저** DB에서 조회해, 이미 있으면 기존 `job_id`를 반환하고 횟수를 깎지 않습니다.
  - 0.01초 차이로 두 요청이 동시에 사전 조회를 통과해도, DB의 `UNIQUE (user_id, idempotency_key)` 제약이 두 번째 INSERT를 막습니다. 충돌을 잡은 쪽은 방금 올린 **자기 스토리지 객체와 Rate Limit 카운터를 즉시 보상(삭제/환급)**하고 기존 `job_id`를 반환합니다.

### 문제 ② Dual Write 장애 (DB는 저장됐는데 큐 발행이 실패함)
- **상황**: PostgreSQL에 `status = 'QUEUED'`를 커밋한 직후 Redis가 끊기거나 API 서버가 죽음 → DB엔 `QUEUED`인데 큐에 메시지가 없어 영원히 실행 안 됨.
- **해결** (`enqueued_at` + `maintenance.py`의 `run_reconcile_unqueued_jobs`):
  - DB에 먼저 `enqueued_at = NULL`로 커밋하고, Redis 발행이 확인된 뒤에만 `enqueued_at = NOW()`를 채웁니다.
  - 발행 중 타임아웃이 나더라도 절대 `FAILED`로 덮어쓰지 않고 `QUEUED, enqueued_at = NULL`을 유지합니다. (실제로는 Redis에 들어갔을 수도 있기 때문!)
  - 1분마다 도는 **재조정 배치**가 `queued_at` 기준 30초 이상 `enqueued_at IS NULL`인 작업을 찾아 재발행합니다. Redis가 10분 넘게 장기 장애라면 `FAILED (QUEUE_UNAVAILABLE)`로 마감하고 일일 횟수를 환급합니다.

### 문제 ③ 워커 강제 종료 고착 & 좀비 워커 덮어쓰기 (Fencing Token)
- **상황**: 워커 #1이 `PROCESSING`으로 바꾸고 AI를 호출하다 멈추거나 죽음 → 3분 뒤 복구 배치가 워커 #2를 실행해 완료시켰는데, 죽은 줄 알았던 워커 #1이 뒤늦게 깨어나 옛날 결과를 덮어씀!
- **해결** (`attempt_no` Fencing 패턴 — `tasks.py`, `maintenance.py`):
  - 워커가 작업을 시작할 때마다 `attempt_no = attempt_no + 1`로 **단조 증가하는 회차 번호(호텔 키카드 번호)**를 발급받습니다.
  - 완료할 때도 반드시 `WHERE id = :id AND status = 'PROCESSING' AND attempt_no = :my_attempt` 조건으로 UPDATE합니다.
  - 워커 #1(`attempt_no = 1`)이 뒤늦게 결과를 쓰려 해도 이미 DB가 `attempt_no = 2`이므로 **0건 수정으로 안전하게 무시(fenced)**됩니다.
  - 고착 복구 배치 역시 조회 시점에 본 `attempt_no`를 조건에 넣어, 조회 직후 정상 완료된 작업을 되돌리는 사고를 차단합니다.

### 문제 ④ 일시 오류 재시도 vs 영구 오류 구분 & 할당량 환급
- **상황**: AI API가 일시적 `429`/`503`/타임아웃을 낼 때는 자동 재시도가 필요하지만, 정책 위반(`CONTENT_POLICY_BLOCKED`) 같은 영구 오류는 재시도해 봐야 소용없습니다. 또 서버 실패로 분석이 안 됐는데 일일 50회 횟수가 깎이면 억울합니다.
- **해결** (`tasks.py`, `rate_limit.py`):
  - 일시 오류는 최대 2회 지수 백오프(5초 → 15초)로 `next_retry_at`을 기록하고 Celery `countdown`으로 직접 재예약합니다. (재예약 유실 시 재조정 배치가 안전망)
  - 최종 `FAILED`로 마감될 때는 `RETURNING user_id`로 단 1회만 **일일 50회 카운터를 자동 환급**합니다. (분당 20회 카운터는 DoS 방어용으로 유지)

### 문제 ⑤ 만료 배치 ↔ 굿즈 저장 경쟁 (데이터 유실 방지)
- **상황**: 24시간 만료 배치가 `SELECT`로 삭제 대상을 뽑아둔 직후, 사용자가 "저장하기"를 눌러 `SAVED`로 바꿈 → 배치가 방금 저장된 굿즈의 이미지를 삭제해 버림!
- **해결** (`EXPIRING` 2단계 선점 — `maintenance.py`, `goods.py`):
  - 배치는 이미지를 지우기 전에 먼저 DB에서 `UPDATE ... SET status = 'EXPIRING' WHERE status IN ('SUCCEEDED', 'FAILED') AND expires_at <= NOW()`를 실행하고 **트랜잭션을 커밋**합니다.
  - PostgreSQL 행 잠금 덕분에 저장(`FOR UPDATE`)과 만료(`EXPIRING`) 중 **반드시 하나만 성공**합니다.
  - 굿즈 삭제(`DELETE /goods/{id}`)와 분석 취소(`DELETE /analyses/{id}`)도 똑같이 `EXPIRING` 커밋 → 스토리지 삭제 → `EXPIRED` 경로를 타므로, 삭제 중 스토리지 오류가 나도 다음 배치가 자동으로 정리합니다.

---

# Part 2. 인프라적 측면 — Redis와 Celery는 어떻게 동작하는가?

## 1. Redis의 역할과 내부 구성

GEM에서 Redis 7 컨테이너(`gem-redis`)는 하나의 인스턴스 안에서 **논리 DB 번호(0, 1, 2)**를 나누어 3가지 용도로 쓰입니다.

| Redis DB | 환경변수 | 용도 | 키 / 데이터 예시 |
|---|---|---|---|
| **DB 0** | `REDIS_URL` | Rate Limit & 월간 검색 쿼터 | `rate:analysis:minute:{user_id}` (TTL 60s)<br>`rate:analysis:daily:{user_id}:{YYYY-MM-DD}` (KST 자정 TTL)<br>`rate:login:ip:{ip}`, `rate:login:user:{username}`<br>`quota:google_vision:monthly:{YYYY-MM}` (미국 태평양 시간 월 TTL)<br>`quota:openai_web_search:monthly:{YYYY-MM}` (UTC 월 TTL) |
| **DB 1** | `CELERY_BROKER_URL` | Celery 메시지 브로커 (작업 큐) | FastAPI·Beat가 넣은 작업 메시지가 리스트(List)로 쌓이고 Worker가 꺼냄 |
| **DB 2** | `CELERY_RESULT_BACKEND` | Celery 태스크 결과 저장 | `gem.ping` 같은 테스트 태스크의 반환값 임시 보관 |

### 왜 Rate Limit에 Lua 스크립트를 썼나요? (`rate_limit.py`)
- 만약 Python에서 `GET`(현재 값 확인) → `INCR`(증가) → `EXPIRE`(만료 설정)를 3번 따로 호출하면, 그 사이에 다른 요청이 끼어들어 한도를 초과하거나 TTL이 영원히 안 붙는 버그가 생깁니다.
- Redis는 **싱글 스레드**로 명령을 실행하며 **Lua 스크립트(`client.eval`) 1개를 원자적(Atomic)**으로 처리하므로, "분당 20회 & 일 50회 동시 검사 + 차감 + TTL 설정"이 경쟁 조건 없이 한 번에 실행됩니다.

### 왜 `--appendonly yes` (AOF 영속화)를 켰나요? (`docker-compose.yml`)
- Redis는 기본이 메모리 저장소라 컨테이너가 재시작되면 큐에 쌓인 작업과 일일 Rate Limit 카운터가 날아갈 수 있습니다.
- **AOF(Append Only File)**를 켜면 쓰기 명령을 디스크(`gem_redis_data` 볼륨)에 기록해 재시작 시 복구합니다.

---

## 2. Celery의 4가지 구성요소와 핵심 옵션

Celery는 Python 생태계의 분산 작업 큐 프레임워크로, GEM에서는 4개 주체가 협업합니다.

1. **Producer (FastAPI `gem-backend`)**: `process_analysis_job.delay(job_id)`로 "이 작업 ID를 처리해줘"라는 JSON 메시지만 Redis(DB 1)에 넣습니다. (이미지 바이트 자체를 큐에 넣지 않고 가벼운 `job_id` UUID만 넣는 것이 핵심!)
2. **Broker (Redis `gem-redis`)**: Producer가 넣은 메시지를 Worker가 가져갈 때까지 보관하는 우체통 역할.
3. **Worker (`gem-worker` / `gem-worker-maintenance`)**: 역할을 두 개의 전용 큐로 분리해 실행합니다.
   - `gem-worker` (`-Q analysis --concurrency=2`): AI 분석(`run_analysis_job`) 전담
   - `gem-worker-maintenance` (`-Q maintenance --concurrency=1`): 복구·만료·토큰 정리 배치 전담 (AI 호출이 밀려도 유지보수 배치가 기아 상태에 빠지지 않도록 격리)
4. **Beat (`gem-beat`)**: 리눅스 `cron`처럼 정해진 주기마다 Redis(`maintenance` 큐)에 정기 작업 메시지를 넣어주는 스케줄러. (Beat 자체는 작업을 실행하지 않고 큐에 넣기만 하며, 실제 실행은 `gem-worker-maintenance`가 수행!)

### `celery_app.py` 핵심 설정값의 의미
| 설정 | 값 | 이유 |
|---|---|---|
| `task_acks_late` | `True` | 워커가 작업을 **시작할 때**가 아니라 **끝냈을 때** 브로커에 완료(ACK) 응답. 작업 중 워커가 죽으면 메시지가 유실되지 않고 재전달됨 |
| `task_reject_on_worker_lost` | `True` | 워커 프로세스가 OOM/강제 종료(SIGKILL)됐을 때 진행 중이던 메시지를 다시 큐로 돌려보냄 |
| `worker_prefetch_multiplier` | `1` | 워커가 한 번에 1개 작업만 미리 가져오게 제한 (오래 걸리는 AI 작업이 한 워커에 몰려 뒤 작업이 막히는 현상 방지) |
| `soft_time_limit` / `time_limit` | `55s` / `70s` | Vision + LLM(`web_search`) 호출이 응답 없이 무한 대기할 때 워커를 강제로 회수해 고착 방지 (`stop_grace_period: 75s` 이내 종료) |
| `timezone` | `Asia/Seoul` | 한국 시간 기준 스케줄·로그 일관성 유지 |

### Windows 로컬 vs Linux Docker에서의 Celery 차이
- Celery 5.x의 기본 멀티프로세싱 풀(`prefork`)은 Unix의 `fork()` 시스템 콜에 의존하므로 **Windows에서는 동작하지 않습니다.**
- 그래서 Windows 호스트에서 직접 돌릴 때는 `--pool=solo`(단일 스레드)를 써야 하고, Docker(`python:3.12-slim` Linux 컨테이너)에서는 기본 `prefork` 풀로 병렬 처리가 정상 동작합니다.

---

## 3. Docker Compose 네트워크 & 볼륨 구조 (`docker-compose.yml`)

`docker compose --profile app up`을 실행하면 7개 컨테이너(`postgres`, `redis`, `backend`, `worker`, `worker-maintenance`, `beat`, `frontend`)가 하나의 가상 네트워크(`gem_default`)에 묶입니다.

- **컨테이너 간 통신(내부 DNS)**: 컨테이너끼리는 `localhost`가 아니라 **서비스 이름**으로 통신합니다.
  - `backend`, `worker`, `beat` → `postgres:5432`, `redis:6379`
  - `frontend` (Vite 프록시) → `http://backend:8000`
- **호스트에서 접근(포트 포워딩)**:
  - 브라우저 → `localhost:5173` (`frontend`), `localhost:8000` (`backend`)
  - 호스트 `pytest` / DB 툴 → `localhost:5433` (`postgres`, 호스트 5432 충돌 방지), `localhost:6379` (`redis`)
- **파일 공유 볼륨 (`./backend:/app`)**:
  - `backend`와 `worker`가 같은 디렉터리(`/app/.local_storage`)를 마운트해 로컬 개발 시에도 두 컨테이너가 업로드된 이미지를 공유합니다. (운영 환경에서는 `STORAGE_BACKEND=s3`로 전환해 AWS S3 공유)

---

# Part 3. 핵심 설계 Q&A

1. **Q. 왜 Celery 큐에 이미지 파일 자체를 넣지 않고 `job_id`만 넣나요?**
   - **A.** Redis는 메모리 기반 브로커이므로 수백 KB 이미지를 큐에 쌓으면 메모리가 급격히 차고 직렬화 비용이 커집니다. 이미지는 S3/스토리지에 두고 큐에는 36바이트 UUID(`job_id`)만 전달하는 **Claim Check 패턴**을 사용합니다.
2. **Q. `acks_late=True`가 있는데도 왜 DB에 `attempt_no` Fencing과 고착 복구 배치를 따로 두었나요?**
   - **A.** Celery의 브로커 재전달만으로는 "워커가 죽은 게 아니라 3분 넘게 멈춰 있다가 뒤늦게 결과를 저장하는(좀비 워커)" 상황이나 "DB 커밋 직후 Redis 발행이 실패한(Dual Write)" 상황을 막을 수 없기 때문입니다. DB를 최종 진실의 원천(Source of Truth)으로 삼아 이중 안전망을 구성했습니다.
3. **Q. Redis가 완전히 죽으면 우리 서비스는 어떻게 되나요?**
   - **A.** AI 분석 요청(`/analyses`, `/retry`)은 비용 폭주 방어를 위해 `503`으로 차단(Fail-Closed)되지만, Refresh Token을 PostgreSQL에 저장하고 로그인 Rate Limit은 Fail-Open으로 두었기 때문에 **로그인·토큰 재발급·컬렉션 조회·수정·삭제는 모두 정상 동작**합니다.
4. **Q. 24시간 만료 배치가 실행되는 순간 사용자가 "저장하기"를 누르면 이미지가 지워지지 않나요?**
   - **A.** 배치는 S3를 지우기 전 DB에서 `EXPIRING`으로 조건부 선점·커밋하고, 저장 트랜잭션은 `FOR UPDATE` 행 잠금으로 `SUCCEEDED`/`FAILED`만 허용합니다. PostgreSQL 행 잠금으로 둘 중 하나만 통과하므로 저장된 이미지는 절대 삭제되지 않습니다.
5. **Q. 같은 `Idempotency-Key`로 요청이 0.01초 간격으로 2개 동시에 오면 어떻게 되나요?**
   - **A.** 둘 다 사전 조회를 통과해도 DB의 `UNIQUE (user_id, idempotency_key)` 제약에서 한쪽이 `IntegrityError`로 실패합니다. 실패한 요청은 방금 자신이 올린 S3 객체만 삭제하고 차감한 Rate Limit을 환급한 뒤, 먼저 성공한 쪽의 `job_id`를 그대로 반환합니다.
