# Phase 0. 프로젝트 셋업 & 로컬 인프라

## 목표
백엔드(FastAPI + Celery), 프론트엔드(React TS), 로컬 인프라(PostgreSQL + Redis)가 모두 기동되고 서로 통신할 수 있는 최소 뼈대를 구축한다.

## 참고 설계 문서
- [decisions.md](../design/decisions.md) (`DEC-008`)

## 작업 체크리스트
- [x] 루트 설정 파일 작성: `.gitignore`, `.env.example`, `docker-compose.yml`
- [x] Docker Compose로 `PostgreSQL 16` + `Redis 7` 구성 및 로컬 기동 확인 (테스트 전용 DB `gem_test` 생성 포함, 호스트 로컬 Postgres 5432 충돌 방지를 위해 포트 `5433` 매핑)
- [x] `backend/` 초기화:
  - [x] Python 가상환경 및 의존성 관리(`requirements.txt`)
  - [x] FastAPI 앱 뼈대 (`app/main.py`, `app/core/config.py`, `GET /api/v1/health`, CORS `allow_credentials=True` + 명시적 Origin)
  - [x] SQLAlchemy 2.0 + Alembic 초기화 및 PostgreSQL 연결 확인
  - [x] Celery 앱 초기화 (`app/worker/celery_app.py`) 및 Redis 연결 확인 *(Windows 로컬 실행 시 `--pool=solo` 사용 또는 Docker 컨테이너 실행)*
  - [x] `pytest` 테스트 환경 설정 (`tests/conftest.py`, 테스트 DB `gem_test` 연결)
- [x] `frontend/` 초기화:
  - [x] Vite + React + TypeScript 프로젝트 생성
  - [x] 개발 서버 `/api` 프록시 설정 및 `/api/v1/health` 호출 확인

## 완료 기준 (DoD)
- `docker compose up -d`로 PostgreSQL, Redis 정상 기동
- FastAPI 서버 실행 후 `GET /api/v1/health`가 DB·Redis 연결 상태를 `200 OK`로 반환
- Celery 워커가 Redis 브로커에 정상 연결되어 대기 상태 진입
- `pytest` 전체 통과 (기본 헬스체크 테스트 1건 포함)
- React 개발 서버에서 백엔드 `/api/v1/health` 호출 성공 및 `tsc --noEmit`, `npm run build` 통과
