# 설계 및 기획 결정 기록 (Decisions)

프로젝트를 진행하며 확정한 주요 기획·기술 의사결정을 기록한다.

---

## DEC-001. 첫 버전은 실시간 분석 없이 촬영/업로드 사진 1장 = 굿즈 1개 등록에 집중
- **날짜**: 2026-12-09
- **상태**: 확정
- **결정 내용**:
  - 실시간 카메라 스트림 분석은 하지 않고, 촬영 또는 업로드한 정적 사진을 분석한다.
  - 첫 버전(MVP)은 사진 한 장당 굿즈 하나를 등록하는 전체 흐름 완성에 집중한다.
- **배경/이유**:
  - 실시간 분석 대비 API 비용과 구현 복잡도를 크게 줄일 수 있다.
  - 한 장에 여러 굿즈를 인식하는 기능은 추후 확장 후보로 분리한다.

---

## DEC-002. AI 분석 결과는 '제안'으로 취급하고 불확실한 항목은 명시적으로 표시
- **날짜**: 2026-12-09
- **상태**: 확정
- **결정 내용**:
  - AI 분석 결과를 확정 값으로 저장하지 않고, 사용자가 검토·수정 후 저장한다.
  - 고리·자석 등이 보이지 않아 종류 판단이 어려우면 `"확인 필요"`로 표시한다.
  - 공식 상품명·캐릭터를 확신할 수 없으면 임의로 단정하지 않고 눈에 보이는 특징 기반으로 이름을 제안한다.
- **배경/이유**:
  - 멀티모달 모델의 할루시네이션으로 인한 잘못된 컬렉션 데이터 축적을 방지하고 사용자 신뢰도를 높이기 위함.

---

## DEC-003. 첫 버전 이미지는 프론트에서 긴 변 1024px로 리사이징해 단일 규격으로 통일
- **날짜**: 2026-12-09
- **상태**: 확정
- **결정 내용**:
  - 업로드 직전 **프론트엔드에서** 원본 비율을 유지하며 **긴 변 기준 최대 1024px**로 리사이징한다.
  - 첫 버전에서는 원본 보관이나 목록용 별도 썸네일을 생성하지 않고, **1024px 리사이징 이미지 한 장으로 저장·화면 표시·AI 분석을 모두 통일**한다.
  - 서버에서는 클라이언트 우회 업로드나 비정상 파일을 막기 위해 파일 크기 상한(2MB), 허용 포맷(WebP/JPEG/PNG), Pillow 실제 디코딩 및 최대 해상도(2048px)를 검증한다.
- **배경/이유**:
  - 모바일 촬영 원본(5~15MB)을 그대로 올리지 않아 업로드 체감 속도가 빨라지고 네트워크·스토리지 트래픽을 절감할 수 있다.
  - 백엔드에서 CPU 부하가 큰 이미지 리사이징과 임시 원본 삭제 처리를 덜어내 첫 버전 파이프라인을 단순화한다.
  - 멀티모달 AI 호출 토큰 비용을 절감하면서도 굿즈 1개 단위 인식과 컬렉션 조회에 충분한 화질을 유지한다.
- **추후 재검토 조건**:
  - 컬렉션 목록 이미지 수가 많아져 로딩 최적화(목록용 300~400px 썸네일 분리)가 필요해질 때
  - "한 장에 여러 굿즈 등록" 기능을 도입해 더 높은 분석 해상도가 필요해질 때
  - 브라우저별 호환성(예: HEIC 업로드) 대응이 서버 측 전처리를 요구할 때
- **미결 사항**:
  - 프론트엔드 출력 포맷(WebP vs JPEG) 및 압축 품질(quality) 기준은 구현 시점에 확정한다.

---

## DEC-004. YUME와 독립된 서비스로 우선 개발
- **날짜**: 2026-12-09
- **상태**: 확정
- **결정 내용**:
  - 첫 버전은 여행 기록 프로젝트 YUME와 독립적인 서비스로 구축한다.
- **배경/이유**:
  - 초기 설계 복잡도를 줄이고 굿즈 인식·컬렉션 핵심 흐름과 백엔드 과제에 집중하기 위함.
- **추후 재검토 조건**:
  - MVP 완성 후 YUME의 여행 기록과 굿즈 연결 기능을 구체화할 때

---

## DEC-005. 분석 작업과 컬렉션 굿즈 엔티티 분리
- **날짜**: 2026-12-09
- **상태**: 확정
- **결정 내용**:
  - 이미지 업로드 및 AI 분석을 관리하는 **분석 작업(AnalysisJob)**과 사용자가 최종 확인·저장한 **컬렉션 굿즈(GoodsItem)**를 별도 엔티티로 분리한다.
- **배경/이유**:
  - 분석 완료 후 사용자가 저장하지 않고 이탈하더라도 컬렉션 데이터가 오염되지 않는다.
  - 미저장 임시 이미지·작업을 주기적으로 정리(TTL/배치)하고, 분석 재시도·이력·비용 관측 데이터를 독립적으로 관리하기 쉽다.

---

## DEC-006. 첫 버전에 아이디/비밀번호 로그인(인증) 포함 및 Rate Limit 기준 확정
- **날짜**: 2026-12-09
- **상태**: 확정
- **결정 내용**:
  - 첫 버전부터 **아이디(`username`)/비밀번호 기반 로그인**을 포함한다. (이메일은 별도로 수집·저장하지 않으며, 가입 화면에 분실 시 복구 불가 안내를 표시한다.)
  - **JWT 이중 토큰**을 사용한다: Access Token(30분, `Authorization: Bearer`) + Refresh Token(7일, `HttpOnly` Cookie, `POST /api/v1/auth/refresh` 재발급). 로그인 API에는 브루트포스 방어 Rate Limit(IP/아이디당 분당 10회)을 적용한다.
  - AI 분석 API 비용 방어를 위해 사용자 기준 **분당 5회, 일 50회** Rate Limit을 적용한다.
  - Rate Limit 차감은 **신규 분석 요청 및 사용자 수동 재시도**에만 적용하며, `Idempotency-Key` 중복 재전송과 워커 내부 자동 재시도는 차감하지 않는다. 워커·복구 배치에서 최종 `FAILED`로 마감될 경우 일일 할당량은 1회 자동 환급한다(분당 제한은 DoS 방어용으로 유지). 일일 한도는 **KST(`Asia/Seoul`) 자정** 기준으로 초기화한다.
- **배경/이유**:
  - 개인별 컬렉션 관리와 AI 분석 호출량 제한(비용 방어)을 위해 사용자 식별이 필요하다.
  - 기존 YUME 프로젝트의 사용자 정보 구조(아이디 기반, 이메일 미수집)와 일관성을 맞추고, 이메일 인증·개인정보 관리 복잡도를 줄이기 위해 아이디 로그인을 선택한다.
  - 여행 후 굿즈를 연속 등록하는 정상 사용 패턴을 수용하면서도 1일 최대 비용을 예측 가능하게 통제한다.

---

## DEC-007. 첫 버전 분석 상태 전달 방식은 Short Polling으로 구현
- **날짜**: 2026-12-09
- **상태**: 확정
- **결정 내용**:
  - 비동기 이미지 분석 상태 확인은 첫 버전에서 **Short Polling**(`GET` 상태 조회 API 주기적 호출)으로 구현한다.
- **배경/이유**:
  - 구현이 단순하고 모바일 네트워크 끊김·새로고침 복구에 강하다.
  - 3~8초 내외의 단건 분석에서는 SSE 대비 체감 지연 차이가 크지 않다.
- **추후 재검토 조건**:
  - 실시간 이벤트 푸시 아키텍처 확장이나 다건 분석 도입 시 **SSE** 전환을 검토한다.

---

## DEC-008. 기본 기술 스택 확정
- **날짜**: 2026-12-09
- **상태**: 확정
- **결정 내용**:
  - **프론트엔드**: React (TypeScript)
  - **백엔드 API**: Python (FastAPI)
  - **작업 큐 / 워커**: Redis + Celery
  - **데이터베이스**: PostgreSQL (로컬 DB 사용)
  - **이미지 저장소**: AWS S3
- **배경/이유**:
  - Python(FastAPI)은 멀티모달 AI API 연동 및 Pydantic 기반 구조화 출력 처리에 유리하다.
  - Redis 하나로 작업 큐 브로커, Rate Limit(분당 5회·일 50회), 추후 SSE Pub/Sub까지 통합 활용할 수 있다.
  - Celery는 재시도, 지연 실행, 주기적 배치(Celery Beat) 등 기획상의 백엔드 과제를 체계적으로 구현하기에 적합하다.
  - 개발 및 초기 운영 비용을 없애기 위해 PostgreSQL은 로컬 DB(Docker 등)로 구성한다.

---

## DEC-009. 이미지 업로드·경로 유지 및 분석 작업 상태 흐름 확정
- **날짜**: 2026-12-09
- **상태**: 확정
- **결정 내용**:
  - **업로드 방식**: API 서버(FastAPI) 경유 Multipart 업로드 (서버에서 2MB·포맷·Pillow 디코딩·최대 2048px 검증 후 S3 업로드)
  - **S3 경로 정책**: `images/{user_id}/{uuid}.<ext>` 형태의 단일 경로를 유지하며, 굿즈 저장 시 S3 경로 이동(COPY+DELETE)을 하지 않는다.
  - **상태 머신**: `QUEUED → PROCESSING → SUCCEEDED / FAILED → SAVED / EXPIRING → EXPIRED`
  - **미저장 만료(TTL)**: 분석 완료(`SUCCEEDED`) 또는 실패(`FAILED`) 시 `expires_at`(+24시간)을 기록한다. 만료 배치(Celery Beat)는 저장·재시도와의 경쟁 조건을 막기 위해 먼저 DB에서 `EXPIRING`으로 조건부 선점한 뒤 S3 이미지를 삭제하고 `EXPIRED`로 마감한다.
- **배경/이유**:
  - 프론트에서 이미 1024px(~200KB)로 리사이징해 전송하므로 서버 경유 업로드 부담이 작고 API 흐름이 단순하다.
  - 굿즈 저장 시 S3 경로를 옮기지 않음으로써 DB 트랜잭션과 S3 이동 간의 불필요한 분산 실패 구간을 제거한다.
- **관련 문서**: [analysis-flow.md](./analysis-flow.md)

---

## DEC-010. AI 분석 출력 스키마 및 굿즈 종류 9종 확정
- **날짜**: 2026-12-09
- **상태**: 확정
- **결정 내용**:
  - 첫 버전 굿즈 종류(`category`)를 9종(`KEYRING`, `MAGNET`, `BADGE`, `PAPER_GOODS`, `FIGURE`, `PLUSH`, `OMAMORI`, `OTHER`, `NEEDS_REVIEW`)으로 확정한다.
  - 사진상 구분이 어려운 스티커·엽서·포토카드는 `PAPER_GOODS`(스티커/엽서/포토카드) 하나로 통합한다.
  - AI 응답은 Pydantic 기반 Structured Output으로 수신하며, `category_candidates`, `suggested_name`, `features(colors/materials/motif/visible_text)`, `suggested_tags`, `confidence`, `needs_review`, `review_reason`을 포함한다.
- **배경/이유**:
  - 정면 사진만으로는 스티커·엽서·포토카드 구분이 어려워 억지로 분리하면 오분류율과 `NEEDS_REVIEW` 빈도만 높아진다. 세부 구분이 필요하면 태그로 보완한다.
  - 기존 YUME의 `PurchaseKind`(`SOUVENIR`, `GACHA` 등) + 자유 입력 `category` 구조와 추후 깔끔하게 매핑되도록 굿즈 세부 종류 중심으로 설계했다.
  - 고리·자석 미식별 시 `NEEDS_REVIEW` + 후보군(`category_candidates`)을 함께 제공해 사용자 수정 UX를 개선하고 할루시네이션을 방지한다.
- **관련 문서**: [ai-schema.md](./ai-schema.md)

---

## DEC-011. PostgreSQL 핵심 데이터 모델 확정 (6개 테이블)
- **날짜**: 2026-12-09
- **상태**: 확정
- **결정 내용**:
  - 핵심 테이블을 `users`, `refresh_tokens`, `analysis_jobs`, `goods_items`, `tags`, `goods_item_tags` 6개로 구성한다.
  - `analysis_jobs`에 서버 발급 `id(UUID)`와 별도로 클라이언트 요청용 `idempotency_key`를 분리해 `UNIQUE(user_id, idempotency_key)`로 중복 요청을 방지한다.
  - `goods_items.analysis_job_id`에 `UNIQUE` 제약을 두어 하나의 분석 작업으로 굿즈가 중복 생성되는 것을 DB 레벨에서 차단한다.
  - 태그는 사용자별 정규화 테이블(`tags`) + M:N 매핑(`goods_item_tags`)으로 관리한다.
  - AI 호출 비용·토큰·지연시간·모델명·프롬프트 버전 등 운영 관측 컬럼을 `analysis_jobs`에 함께 저장한다.
- **관련 문서**: [db-schema.md](./db-schema.md)

---

## DEC-012. 비동기 작업 장애 복구 및 경쟁 조건 방어 정책 확정
- **날짜**: 2026-12-09
- **상태**: 확정
- **결정 내용**:
  - **만료 ↔ 저장 경쟁 방어**: 배치가 S3를 삭제하기 전 DB에서 `EXPIRING`으로 조건부 선점·**커밋 완료 후** 삭제 → `EXPIRED` 2단계로 처리한다. (`expires_at` 명시 컬럼 사용)
  - **DB 커밋 ↔ 큐 발행(Dual Write) 복구**: 발행 실패·타임아웃 시 `FAILED`로 단정하지 않고 `QUEUED(enqueued_at=NULL)`를 유지하며, `queued_at`과 `next_retry_at`을 기준으로 1분 주기 재조정 배치가 재발행(10분 초과 시 `FAILED` 마감)한다.
  - **워커 크래시 고착 복구 & Fencing**: `processing_started_at`(3분 임대 만료)으로 고착 작업을 감지해 재큐잉/마감하되, 완료·복구·수동 재시도 모두 `status`와 `attempt_no` 조건부 UPDATE로 좀비 워커 및 배치 간 덮어쓰기를 차단한다. (인프라 전면 중단 중에는 배치도 지연되며 복구 시 자동 회복)
  - **멱등성 우선 검사**: `Idempotency-Key` 중복 확인을 Rate Limit 차감보다 먼저 수행하며, 동시 요청으로 DB `UNIQUE` 충돌 시 자기 S3 객체만 보상 삭제하고 기존 `job_id`를 반환한다.
- **관련 문서**: [analysis-flow.md](./analysis-flow.md), [db-schema.md](./db-schema.md)

---

## DEC-013. 삭제 정합성·재접속 복구·수동 저장·보안 검증 정책 확정
- **날짜**: 2026-12-09
- **상태**: 확정
- **결정 내용**:
  - **굿즈 삭제 시 S3 정합성**: `DELETE /api/v1/goods/{id}` 시 DB에서 `goods_items`를 삭제하고 연결된 `analysis_jobs.status = 'EXPIRING'`으로 전환한 뒤 S3 삭제를 시도한다. 실패해도 기존 만료 배치가 `EXPIRING`을 자동 재시도한다.
  - **재접속·타 기기 복구**: `sessionStorage`에만 의존하지 않고 `GET /api/v1/analyses/pending` API로 미저장·만료 전 최근 분석 작업(최대 10건)을 조회할 수 있게 한다.
  - **분석 실패 시 수동 저장 허용**: `FAILED` 상태에서도 업로드된 S3 이미지로 사용자가 직접 입력해 `POST /api/v1/goods` 저장할 수 있도록 허용한다.
  - **오류 구분 및 비용 누적**: `FAILED` 오류는 `retryable`(일시 vs 영구)로 구분하며, `analysis_jobs`의 토큰·비용은 자동 재시도 포함 누적 합계로 기록한다.
  - **보안·검증·목록 규칙**: 모든 리소스·Presigned URL 발급 시 본인 소유 검증(타인 리소스는 `404`), 서버 이미지 검증(최대 2MB, WebP/JPEG/PNG, Pillow 디코딩 + 최대 2048px), `goods_items` 저장 시 `NEEDS_REVIEW` 미허용(확정 8종 필수 선택), Refresh Token은 PostgreSQL(`refresh_tokens`, SHA-256 해시)에 저장해 로그아웃·재발급 시 무효화(Rotation), 목록 정렬 `created_at DESC, id DESC`, 태그 정규화(공백 trim·영문 소문자·40자·최대 10개·미사용 태그 미노출).
  - **인프라 장애 격리**: Redis 장애 시 분석 요청·재시도는 Fail-Closed(`503`)로 비용 폭주를 차단하되, 로그인·토큰 재발급·컬렉션 조회·수정·삭제는 모두 정상 동작한다. Celery 워커만 장애 시 요청은 큐에 적재되어 복구 시 자동 소화되며, 10분 초과 지연 시 `FAILED` 마감 후 수동 저장으로 우회할 수 있다.
- **관련 문서**: [api-spec.md](./api-spec.md), [analysis-flow.md](./analysis-flow.md), [db-schema.md](./db-schema.md)

---

## DEC-014. 사용자 UI에서 외형 특징(`features`) 입력 제거 및 `이름·종류·태그·메모`로 단순화
- **날짜**: 2026-12-09
- **상태**: 확정
- **결정 내용**:
  - 등록·수정 폼과 컬렉션 상세 화면에서 `외형 특징(features)` 입력·표시를 제거하고 **`이름 · 종류 · 태그 · 메모`** 4가지로 단순화한다.
  - AI 모델의 구조화 특징(`colors`, `materials`, `motif`, `visible_text`)은 좋은 이름과 태그를 제안하기 위한 내부 추론 재료로 `analysis_jobs.result_json`에 그대로 보존한다.
- **배경/이유**:
  - 실제 사용 테스트 결과, 칩 형태의 `features`와 `tags`가 내용·역할이 중복되어 사용자 입력 피로만 높였다.

---

## DEC-015. YUME(Spring Boot) 연동은 서버 간 내부 API 호출(패턴 A)로 구성
- **날짜**: 2026-12-09
- **상태**: 확정
- **결정 내용**:
  - YUME(Spring Boot)와 GEM(FastAPI)은 DB를 공유하지 않고, 서버 간 HTTP API(`/api/v1/internal/analyses`)로 연동한다.
  - 인증은 `X-Internal-Api-Key`(미설정 시 `503` 비활성) + `X-External-User-Id` 헤더를 사용하며, GEM 내부에 로그인 불가 섀도우 계정(`yume:<id>`)으로 매핑해 기존 Rate Limit·멱등성·소유권·만료 배치를 그대로 재사용한다.
  - 조회 응답에 YUME `SpotPurchase` 호환 `yume_suggestion` (`kind`, `category`, `item_name`, `tags`, `needs_review`, `review_reason`)을 함께 반환한다.
- **관련 문서**: [yume-integration.md](./yume-integration.md)

---

## DEC-016. 굿즈 추억 메타데이터(획득일·획득 장소·즐겨찾기)는 YUME `SpotPurchase`와 호환되도록 설계
- **날짜**: 2026-12-12
- **상태**: 확정
- **결정 내용**:
  - `goods_items`에 선택 메타데이터 컬럼 3종을 추가한다.
    - `acquired_date` (`DATE`, nullable): YUME `SpotPurchase.acquiredDate` (`LocalDate`)와 타입·의미 1:1 호환
    - `acquired_place` (`VARCHAR(200)`, nullable): YUME `SpotPurchase.receivedPlaceName` / `spotName`과 1:1 호환
    - `is_favorite` (`BOOLEAN`, NOT NULL, default `false`): GEM 단독 컬렉션 즐겨찾기 필터링(`GET /api/v1/goods?favorite=true`)용 + 부분 인덱스(`WHERE is_favorite = true`)
  - 컬렉션 검색(`q`)은 `name`, `memo`, `acquired_place`, `tags.name` 통합 검색을 지원하고, `sort=latest|oldest|name` 정렬을 제공한다.
- **배경/이유**:
  - GEM 단독 서비스의 "추억 기록" 사용성을 높이면서도, 추후 YUME 연동 시 별도 변환 손실 없이 날짜·장소 정보를 매핑할 수 있도록 필드 타입과 길이를 맞췄다.

---

## DEC-017. 계정 관리(탈퇴 시 S3 정합성), SHA-256 중복 감지, 관측성 보강
- **날짜**: 2026-12-12
- **상태**: 확정
- **결정 내용**:
  - **계정 관리**: `PATCH /api/v1/auth/me`(닉네임), `POST /api/v1/auth/change-password`(기존 모든 Refresh Token 폐기 + 현재 세션 재발급), `DELETE /api/v1/auth/me`(비밀번호 확인 → 본인 `analysis_jobs` `EXPIRING` 선점 커밋 → S3 일괄 삭제 → DB 레코드 삭제; S3 실패 시 `503` 반환해 재시도·배치 정리 보장).
  - **중복 업로드 감지**: `analysis_jobs`/`goods_items`에 `image_sha256`을 저장하고, `POST /api/v1/analyses/check-duplicate`로 AI 호출·Rate Limit 차감 전 사전 경고(Soft Warning)를 제공한다.
  - **운영 관측성**: `ContextVar` 기반 JSON 구조화 로깅(`X-Request-Id` / `job_id`)을 적용하고, `/api/v1/health`에 미발행·고착·만료중 큐 지표를 포함한다.

---

## DEC-018. 탈퇴 상태 격리(`deleting_at`), 할당량 차감 시각 보존(`quota_consumed_at`), 과금 AI 호출 로그(`ai_call_logs`)
- **날짜**: 2026-12-13
- **상태**: 확정
- **결정 내용**:
  - **탈퇴 진행 격리 (`users.deleting_at`)**: 회원 탈퇴 요청 시 단일 트랜잭션에서 `deleting_at` 기록 + 모든 Refresh Token 폐기 + 미정리 작업 `EXPIRING` 선점을 커밋해 신규 요청/로그인을 즉시 차단한다. S3 일시 실패가 있어도 즉시 로그아웃(`204`)하고, `run_expire_unsaved_jobs` 배치가 남은 S3 정리 후 계정 레코드를 최종 삭제한다.
  - **할당량 최초 차감 시각 보존 (`analysis_jobs.quota_consumed_at`)**: 최초 요청 및 수동 재시도 시점의 차감 시각을 `queued_at`과 분리 보존해, 자동 재시도·고착 복구가 자정을 넘기더라도 원래 차감일의 일일 할당량을 정확히 환급한다.
  - **과금 AI 호출 로그 (`ai_call_logs`)**: 성공 호출뿐 아니라 응답 파싱 실패(`PARSE_FAILED`) 및 Fencing 폐기(`FENCED_OUT`) 호출의 토큰·추정 비용까지 누락 없이 기록하고, `/api/v1/analyses/stats`의 비용·토큰·모델별 통계에 반영한다.

---

## DEC-019. Google Cloud Vision `WEB_DETECTION` + OpenAI `web_search` 보강 및 월간 한도 하드 캡
- **날짜**: 2026-12-16
- **상태**: 확정
- **결정 내용**:
  - 희귀/현장 한정 굿즈(예: 시즈오카 반다이 하비센터 `BHCPDII MUSEUM` 디자이너 ID 키링, 순회전시 굿즈 등)의 식별률과 획득 장소(`suggested_place`) 자동 채움을 높이기 위해 두 단계 웹 보강을 선택적으로 지원한다.
    1. **Google Cloud Vision API `WEB_DETECTION`**: REST `images:annotate`로 Base64 이미지를 전송해 역이미지 검색 단서를 LLM 참고 힌트로 주입한다. 무료 티어(월 1,000건, `America/Los_Angeles` 월 기준) 초과 방지를 위해 기본 상한 `GOOGLE_VISION_MONTHLY_LIMIT=950`(50건 안전 버퍼)으로 Redis 원자적 선차감·Fail-Closed를 적용한다.
    2. **OpenAI Responses API `web_search`**: `OPENAI_WEB_SEARCH_ENABLED=true` 시 `/v1/responses` 엔드포인트에 `tools: [{"type": "web_search"}]`와 `text.format` `json_schema`를 결합해 사진 속 로고·문구 기반 실시간 웹 검색을 수행한다. 과금 폭주 방지를 위해 기본 월간 상한 `OPENAI_WEB_SEARCH_MONTHLY_LIMIT=200`(UTC 월 기준)으로 Redis 원자적 선차감·Fail-Closed를 적용하고, 한도 초과·Redis 장애·400 미지원 시 기존 `/v1/chat/completions`로 자동 폴백한다.
  - **획득 장소 자동 제안**: `AIAnalysisOutput.suggested_place` → `AnalysisSuggestion.acquired_place`로 전달해 프론트 검토 폼의 획득 장소 입력란을 자동 채운다(장소 단서가 명확할 때만 제안, 미상 시 `null`).
  - **프롬프트 인젝션 방어**: 외부 웹페이지 제목은 HTML 태그 제거·길이 제한 후 신뢰하지 않는 참고 데이터로 전달하며, 실제 사진과 교차 검증해 일치하는 단서만 채택하도록 시스템 프롬프트에 명시한다.
  - 월간 사용량은 `GET /api/v1/analyses/stats`의 `vision_monthly_quota`, `openai_web_search_monthly_quota` 필드로 조회할 수 있다.

---

## DEC-020. AI `subject_bbox` 기반 자동 크롭 제안 및 연속 촬영 배치 모드(최대 20장)
- **날짜**: 2026-12-19
- **상태**: 확정
- **결정 내용**:
  - **AI `subject_bbox` 자동 크롭 제안**: 기존 멀티모달 AI 분석 응답에 `subject_bbox: [x1, y1, x2, y2]`(0~1000 정규화 좌표)를 함께 받아 `suggestion.suggested_crop`(사방 8% 여백, 면적 92% 미만 시 제안)으로 반환한다. 검토 화면에서 CSS 크롭 미리보기를 기본 제안하고, `POST /api/v1/goods`에 선택 필드 `crop_rect`를 전달하면 백엔드가 Pillow로 크롭·업로드 후 기존 원본을 `EXPIRING` 선점 커밋 → 삭제(`EXPIRED`) 경로로 정리한다.
  - **연속 촬영 배치 모드(방식 A) & 20장 확대**: `CameraModal`을 연속 촬영 모드로 확장해 모달이 닫히지 않고 하단 썸네일 스트립에 쌓이며 흔들린 사진을 즉시 삭제한 뒤 대기열로 넘겨 한꺼번에 분석 요청할 수 있다. 이에 맞춰 배치 상한(`MAX_BATCH_FILES`)과 분당 분석 제한(`minute_analysis_limit`)을 `5` → `20`으로 확대하고, `/api/v1/analyses/pending` 조회 한도를 `30`건으로 늘렸다(일일 한도 `50`회는 유지).
