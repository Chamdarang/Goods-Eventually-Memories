# Phase 1. DB 마이그레이션 & 인증 시스템

## 목표
설계된 PostgreSQL 6개 테이블을 마이그레이션으로 구축하고, 아이디/비밀번호 기반 회원가입·로그인·JWT 이중 토큰(Refresh Rotation) 인증을 완성한다.

## 참고 설계 문서
- [db-schema.md](../design/db-schema.md)
- [api-spec.md](../design/api-spec.md) (`1. 공통 규칙`, `2. 인증`)
- [decisions.md](../design/decisions.md) (`DEC-006`, `DEC-011`, `DEC-013`)

## 작업 체크리스트
- [ ] SQLAlchemy 모델 6종 작성: `users`, `refresh_tokens`, `analysis_jobs`, `goods_items`, `tags`, `goods_item_tags`
- [ ] Alembic 초기 마이그레이션 생성 및 적용:
  - [ ] `analysis_jobs.status`, `goods_items.category` `CHECK` 제약
  - [ ] `UNIQUE (user_id, idempotency_key)` 및 배치용 Partial Index 2종(`QUEUED`, `PROCESSING`)
  - [ ] `goods_items.analysis_job_id` `UNIQUE` FK
- [ ] 보안 유틸 구현:
  - [ ] 비밀번호 해싱 (Argon2 또는 bcrypt)
  - [ ] JWT Access Token (30분, Bearer) + Refresh Token (7일, HttpOnly Cookie, SHA-256 해시 DB 저장)
  - [ ] 쿠키 `Secure` 속성은 환경변수(`COOKIE_SECURE`, 로컬 `false` / 운영 `true`)로 분기해 로컬 HTTP 개발 호환성 확보
- [ ] 인증 API 구현:
  - [ ] `POST /api/v1/auth/signup` (아이디 중복 `409` 처리)
  - [ ] `POST /api/v1/auth/login` (로그인 분당 10회 Rate Limit, Redis 장애 시 Fail-Open)
  - [ ] `POST /api/v1/auth/refresh` (단일 트랜잭션 내 `WHERE id=:jti AND revoked_at IS NULL AND expires_at > NOW()` 원자적 1회 소비 후 Rotation)
  - [ ] `POST /api/v1/auth/logout` (`revoked_at` 갱신 + 쿠키 삭제)
  - [ ] `GET /api/v1/auth/me` (오늘 남은 일일 분석 쿼터 포함, Redis 장애 시 `quota: null` 폴백)
- [ ] 인증 단위·통합 테스트 작성 (가입, 로그인, 재발급 Rotation, 동시 재발급 차단, 로그아웃 후 재사용 차단)

## 완료 기준 (DoD)
- Alembic 마이그레이션 `upgrade head` / `downgrade` 정상 동작
- 회원가입 → 로그인 → Access Token으로 `/auth/me` 조회 → `/auth/refresh` 재발급 → 로그아웃 전체 흐름 테스트 통과
- 이미 사용된 Refresh Token 재사용 시 `401 Unauthorized` 반환 검증
- 백엔드 `pytest` 전체 통과
