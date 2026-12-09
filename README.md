# GEM (Goods, Eventually Memories)

키링·마그넷 같은 굿즈를 촬영하거나 업로드하면 멀티모달 AI가 종류·이름·특징을 제안하고, 사용자가 확인·수정한 뒤 자신만의 컬렉션으로 정리할 수 있는 웹서비스입니다.

## 기술 스택
- **Frontend**: React (TypeScript)
- **Backend API**: Python (FastAPI)
- **Async Queue / Worker**: Redis + Celery (Worker & Beat)
- **Database**: PostgreSQL
- **Object Storage**: AWS S3

## 문서 안내
### 기획 및 설계 (`docs/design/`)
- [기획서 (plan.md)](./docs/design/plan.md)
- [의사결정 기록 (decisions.md)](./docs/design/decisions.md)
- [분석 작업 상태 흐름 및 장애 대응 (analysis-flow.md)](./docs/design/analysis-flow.md)
- [AI 분석 출력 스키마 (ai-schema.md)](./docs/design/ai-schema.md)
- [DB 스키마 설계 (db-schema.md)](./docs/design/db-schema.md)
- [MVP API 명세 (api-spec.md)](./docs/design/api-spec.md)
- [YUME(Spring Boot) 연동 설계 (yume-integration.md)](./docs/design/yume-integration.md)

### 아키텍처 (`docs/architecture/`)
- [전체 시스템 구조 (system-overview.md)](./docs/architecture/system-overview.md)
- [비동기 큐 및 Redis·Celery 인프라 가이드 (async-queue-redis-celery.md)](./docs/architecture/async-queue-redis-celery.md)

### 단계별 구현 계획 (`docs/phases/`)
- [Phase 0. 프로젝트 셋업 & 로컬 인프라](./docs/phases/phase-0-setup.md)
- [Phase 1. DB 마이그레이션 & 인증 시스템](./docs/phases/phase-1-auth-db.md)
- [Phase 2. 이미지 업로드 & 비동기 AI 분석 파이프라인](./docs/phases/phase-2-analysis-pipeline.md)
- [Phase 3. 굿즈 컬렉션 CRUD & 태그 필터링](./docs/phases/phase-3-goods-collection.md)
- [Phase 4. 장애 복구 배치 (Celery Beat) & 신뢰성 검증](./docs/phases/phase-4-recovery-tests.md)
- [Phase 5. 프론트엔드 (React TS) & E2E 통합](./docs/phases/phase-5-frontend-e2e.md)
