# Phase 5. 프론트엔드 (React TS) & E2E 통합

## 목표
모바일·데스크톱 웹에서 촬영·업로드 → 리사이징 → AI 분석 → 확인·수정 → 컬렉션 정리까지의 전체 사용자 흐름을 완성하고 E2E로 검증한다.

## 참고 설계 문서
- [plan.md](../design/plan.md)
- [api-spec.md](../design/api-spec.md)
- [ai-schema.md](../design/ai-schema.md)
- [decisions.md](../design/decisions.md) (`DEC-001` ~ `DEC-013`)

## 작업 체크리스트
- [x] API 클라이언트 & 인증 상태 관리:
  - [x] `credentials: 'include'` 설정(HttpOnly Refresh Cookie 전송) + `Authorization: Bearer` 자동 첨부 및 `401` 시 `/api/v1/auth/refresh` 자동 재발급 인터셉터
  - [x] 로그인 / 회원가입 페이지 (아이디 가입, 이메일 미수집·비밀번호 분실 시 복구 불가 안내 표시)
- [x] **이미지 촬영·업로드 & 1024px 리사이징**:
  - [x] 모바일 웹 카메라 촬영(`capture="environment"`) 및 앨범 파일 선택 UI
  - [x] 브라우저 Canvas 기반 원본 비율 유지 **긴 변 1024px WebP/JPEG 리사이징** + 미리보기 확인 (미지원 포맷/HEIC 오류 시 명확한 안내)
  - [x] `Idempotency-Key` 생성 후 `POST /api/v1/analyses` 요청 (남은 일일 분석 쿼터 표시)
- [x] **분석 대기 & 재접속 복구 UX**:
  - [x] 1.5초 간격 Short Polling (`QUEUED` / `PROCESSING` 상태 안내)
  - [x] 메인/업로드 진입 시 `GET /api/v1/analyses/pending` 조회 → 미저장 분석 작업 이어서 확인하기 배너
- [x] **결과 확인·수정·저장 폼**:
  - [x] `NEEDS_REVIEW` 배지, `review_reason` 안내, `category_candidates` 원클릭 후보 선택 버튼
  - [x] 이름, 확정 8종 카테고리(필수), 외형 특징 목록, 태그(추가/삭제), 메모 편집 후 `POST /api/v1/goods` 저장
  - [x] `FAILED` 시 `retryable` 여부에 따른 재시도 버튼 + **AI 없이 직접 입력해 저장** 경로 제공
- [x] **컬렉션 목록 & 상세 관리**:
  - [x] 저장된 굿즈 그리드 목록 + 종류 필터 탭 + 내 태그 필터 칩(`/api/v1/tags`) + 페이지네이션
  - [x] 굿즈 상세 보기, 수정(`PATCH`), 삭제(`DELETE` 확인 모달)
- [x] 전체 E2E 흐름 점검 (실제 브라우저에서 회원가입 → 촬영/리사이징 → 분석 → 수정 저장 → 필터 조회 → 삭제)

## 완료 기준 (DoD)
- 모바일 화면 크기와 데스크톱 브라우저 모두에서 사진 1장 → 굿즈 1개 등록 전체 흐름이 끊김 없이 동작
- 분석 중 새로고침·재접속해도 미저장 작업 복구 가능
- Rate Limit 초과(`429`), 분석 실패(`FAILED`), 만료(`410`) 등 에러 상황에서 명확한 안내 메시지 표시
- 프론트엔드 `tsc --noEmit` 및 `npm run build` 통과, 백엔드 `pytest` 전체 통과
