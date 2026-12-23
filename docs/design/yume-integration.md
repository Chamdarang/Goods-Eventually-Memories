# YUME(Spring Boot) ↔ GEM(FastAPI) 연동 설계

YUME 백엔드(Spring Boot)에서 GEM(FastAPI + Celery)을 **AI 굿즈 분석 마이크로서비스(패턴 A)**로 서버 간 호출하기 위한 계약과 연동 가이드를 정의합니다.

---

## 1. 연동 아키텍처 (BFF / 서버 간 호출)

```mermaid
sequenceDiagram
    participant YF as YUME 프론트엔드
    participant YB as YUME 백엔드 (Spring Boot)
    participant GB as GEM API (FastAPI)
    participant GW as GEM Worker (Celery + AI)

    YF->>YB: 기념품 사진 AI 분석 요청 (YUME 세션 인증)
    YB->>GB: POST /api/v1/internal/analyses\n(X-Internal-Api-Key, X-External-User-Id, Idempotency-Key)
    GB-->>YB: 202 Accepted { job_id }
    YB-->>YF: { job_id }

    loop Short Polling (1.5s)
        YF->>YB: GET /api/purchases/ai-analyses/{job_id}
        YB->>GB: GET /api/v1/internal/analyses/{job_id}
        GB-->>YB: { status, suggestion, yume_suggestion }
        YB-->>YF: SpotPurchase 폼 초안 반환
    end

    Note over YF,YB: 사용자가 YUME 폼에서 확인·수정 후 SpotPurchase 저장
    YB->>GB: DELETE /api/v1/internal/analyses/{job_id} (선택: 임시 이미지 즉시 정리)
```

---

## 2. 인증 및 사용자 격리 방식

- **인증 헤더**:
  - `X-Internal-Api-Key`: YUME와 GEM 서버 간 공유 시크릿 (`.env`의 `INTERNAL_API_KEY`, 미설정 시 `503` 자동 비활성)
  - `X-External-User-Id`: YUME의 `User.id` (예: `"42"`)
- **섀도우 계정 매핑**:
  - GEM은 `X-External-User-Id`를 내부 전용 계정 `yume:<id>`로 자동 매핑합니다.
  - 일반 회원가입은 `:` 문자를 허용하지 않으므로 일반 GEM 계정과 충돌하지 않으며, 비밀번호 해시가 비활성화되어 직접 로그인도 불가능합니다.
  - 덕분에 **기존 Rate Limit(분당 20/일 50), `Idempotency-Key`, 소유권 검증(`404`), 24시간 만료 배치, 비용 통계가 YUME 사용자별로 그대로 적용**됩니다.

---

## 3. 내부 연동 API 계약

| Method | Path | 설명 | 상태 코드 |
|---|---|---|---|
| `POST` | `/api/v1/internal/analyses` | Multipart `image` 업로드 + 비동기 분석 요청 | `202 Accepted` |
| `GET` | `/api/v1/internal/analyses/{job_id}` | 상태 및 `yume_suggestion` 조회 (`received_place_name`, `note_draft`, `suggested_crop` 포함) | `200 OK` |
| `POST` | `/api/v1/internal/analyses/{job_id}/crop` | 정규화 크롭 좌표(`x`, `y`, `width`, `height`)로 자른 이미지 바이너리 반환 (YUME `collection_photo` 저장용) | `200 OK` |
| `DELETE` | `/api/v1/internal/analyses/{job_id}` | YUME 저장 완료/취소 후 GEM 임시 이미지 즉시 정리 | `204 No Content` |

### `yume_suggestion` 주요 필드 (`SpotPurchase` 호환)
- `kind` / `category`: 아래 매핑 표 기준 `PurchaseKind` 및 세부 분류
- `item_name`: AI 제안 굿즈명 (`SpotPurchase.itemName`)
- `received_place_name`: AI/웹 검색으로 특정된 획득 장소 (`SpotPurchase.receivedPlaceName` 및 YUME 장소 보관함 검색용)
- `note_draft`: 추천 태그를 해시태그 문자열로 정리한 메모 초안 (예: `"#피카츄 #포켓몬 #아크릴"`, `SpotPurchase.note` 초안용)
- `tags`: 원본 태그 배열
- `suggested_crop`: AI `subject_bbox` 기반 정규화 크롭 영역 (`{ x, y, width, height }` 또는 `null`)

### `yume_suggestion` 매핑 규칙 (`SpotPurchase` 호환)

| GEM `category` | YUME `PurchaseKind` (`kind`) | YUME `category` |
|---|---|---|
| `KEYRING` | `SOUVENIR` | `"키링"` |
| `MAGNET` | `SOUVENIR` | `"마그넷"` |
| `BADGE` | `SOUVENIR` | `"뱃지"` |
| `PAPER_GOODS` | `SOUVENIR` | `"지류/스티커"` |
| `FIGURE` | `GACHA` | `"피규어/가챠"` |
| `PLUSH` | `SOUVENIR` | `"인형"` |
| `OMAMORI` | `SOUVENIR` | `"부적"` |
| `OTHER` | `OTHER` | `"기타"` |
| `NEEDS_REVIEW` | `SOUVENIR` | `null` (`needs_review: true`) |

---

## 4. YUME(Spring Boot) 장애 격리 및 운영 연동 가이드
- **타임아웃·폴백**: YUME 백엔드는 GEM 호출 시 짧은 타임아웃(연결 2초 / 응답 5초)을 설정합니다. GEM이 점검 중이거나 `503`/`5xx`/타임아웃을 반환하더라도, YUME 프론트엔드는 **"AI 분석이 일시적으로 불가합니다. 직접 입력해 등록해 주세요."**로 자연스럽게 폴백해 **YUME의 기념품 수동 등록 기능은 100% 독립 동작**하도록 유지합니다.
- **최종 사진 저장 주체 분리**: YUME 저장 시 최종 사진은 GEM이 아니라 YUME 자체 저장소(`collection_photo`)에 저장(필요 시 `POST /api/v1/internal/analyses/{job_id}/crop`으로 크롭본을 내려받아 저장)하고, `DELETE /api/v1/internal/analyses/{job_id}`로 GEM 임시본을 정리합니다.
- **로컬 동시 실행 포트 분리**: YUME와 GEM을 한 PC에서 동시에 띄울 때는 Redis 기본 포트(`6379`) 충돌을 피하기 위해 GEM `.env`에 `REDIS_PORT=6380`을 지정합니다. Docker Compose 컨테이너 내부(`backend`/`worker`)는 내부 네트워크 `redis:6379`를 자동 사용하지만, **호스트에서 `uvicorn`·`celery`·`pytest`를 직접 실행할 때는 `REDIS_URL`, `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND`의 포트도 `6380`으로 함께 맞춰야** YUME Redis(`6379`)로 잘못 연결되지 않습니다. (GEM 단독 실행 시에는 기본값 그대로 사용)
- **분산 로그 추적 (`X-Request-ID`)**: YUME 백엔드가 GEM 호출 시 요청의 `X-Request-ID` 헤더를 그대로 전달하면, GEM JSON 로그의 `request_id`와 동일한 값으로 기록되어 두 서버 간 장애 추적을 일원화할 수 있습니다.
