# Phase 3. 굿즈 컬렉션 CRUD & 태그 필터링

## 목표
분석 결과를 확인·수정해 컬렉션에 저장하고, 종류·태그 필터링으로 조회·수정·삭제할 수 있는 핵심 컬렉션 API를 완성한다.

## 참고 설계 문서
- [db-schema.md](../design/db-schema.md)
- [api-spec.md](../design/api-spec.md) (`4. 굿즈 컬렉션`, `5. 태그`)
- [decisions.md](../design/decisions.md) (`DEC-005`, `DEC-013`)

## 작업 체크리스트
- [x] 태그 정규화 유틸 구현 (앞뒤 공백 trim, 연속 공백 1칸, 영문 소문자화, 빈 태그 제거, 개별 최대 40자, 굿즈당 최대 10개)
- [x] `POST /api/v1/goods`:
  - [x] 단일 DB 트랜잭션 내 `AnalysisJob` `FOR UPDATE` 잠금 및 소유권 검증
  - [x] `status IN ('SUCCEEDED', 'FAILED')` 및 만료 전(`expires_at IS NULL OR expires_at > NOW()`) 허용 (`SAVED` → `409`, `EXPIRING`/`EXPIRED` 또는 만료 경과 → `410`)
  - [x] `category` 확정 8종 검증 (`NEEDS_REVIEW` 저장 시 `400 Bad Request`)
  - [x] `goods_items` 생성 + `tags` upsert + `goods_item_tags` 매핑 + `analysis_jobs.status = 'SAVED'`, `expires_at = NULL`
- [x] `GET /api/v1/goods`:
  - [x] `category`, `tag`, `q`(이름 검색) 필터링 및 `page`/`size` 페이징
  - [x] `ORDER BY created_at DESC, id DESC` 정렬 적용 및 Presigned GET URL 발급
- [x] `GET /api/v1/goods/{goods_id}` & `PATCH /api/v1/goods/{goods_id}` (소유권 검증, 태그 동기화)
- [x] `DELETE /api/v1/goods/{goods_id}`:
  - [x] 단일 트랜잭션 내 `goods_items` 삭제 + 연결된 `analysis_jobs.status = 'EXPIRING'` 전환
  - [x] 즉시 S3 `DELETE` 시도 → 성공 시 `EXPIRED` 마감 (실패 시 `EXPIRING` 유지해 배치 재시도)
- [x] `GET /api/v1/tags`: `count > 0`인 사용 중 태그 목록 및 개수 조회
- [x] 컬렉션 CRUD·필터·중복 저장(`409`)·삭제 정합성 통합 테스트 작성

## 완료 기준 (DoD)
- 분석 완료(`SUCCEEDED`) 및 실패(`FAILED`) 작업 모두에서 굿즈 저장 가능, 중복 저장 시 `409 Conflict`
- 종류·태그 필터 조합 조회 및 페이징이 정확히 동작
- 굿즈 삭제 시 DB와 S3 이미지가 함께 정리되고, S3 실패 시에도 `EXPIRING` 상태로 안전하게 남음
- 백엔드 `pytest` 전체 통과
