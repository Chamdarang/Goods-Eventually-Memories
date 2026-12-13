import os
from collections.abc import Generator

import pytest
from alembic import command
from alembic.config import Config
from argon2 import PasswordHasher
from fastapi.testclient import TestClient
from redis import Redis
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.core import security
from app.core.config import BACKEND_DIR, settings
from app.db.session import get_db
from app.main import app
from app.services.storage import FakeStorageClient, get_storage_client

settings.storage_backend = "fake"
settings.ai_provider = "mock"
# Windows에서 Docker가 127.0.0.1(IPv4)에 바인딩된 경우 localhost IPv6(::1) 폴백 지연을 방지
settings.test_database_url = settings.test_database_url.replace("@localhost:", "@127.0.0.1:")
settings.redis_url = settings.redis_url.replace("://localhost:", "://127.0.0.1:")
# 테스트 전용으로 Argon2 비용을 낮춰 실행 속도를 개선 (운영 코드의 기본 보안 파라미터는 유지)
security._password_hasher = PasswordHasher(time_cost=1, memory_cost=8192, parallelism=1)

test_engine = create_engine(
    settings.test_database_url,
    pool_pre_ping=True,
    future=True,
)
TestingSessionLocal = sessionmaker(
    bind=test_engine,
    autoflush=False,
    autocommit=False,
    expire_on_commit=False,
)


@pytest.fixture(scope="session", autouse=True)
def apply_test_db_migrations() -> None:
    """테스트 세션 시작 시 테스트 DB에 최신 Alembic 마이그레이션을 자동 적용한다."""
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    prev_url = os.environ.get("ALEMBIC_DATABASE_URL")
    os.environ["ALEMBIC_DATABASE_URL"] = settings.test_database_url
    try:
        command.upgrade(cfg, "head")
    finally:
        if prev_url is None:
            os.environ.pop("ALEMBIC_DATABASE_URL", None)
        else:
            os.environ["ALEMBIC_DATABASE_URL"] = prev_url


@pytest.fixture(autouse=True)
def clean_test_state() -> Generator[None, None, None]:
    yield
    with test_engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE TABLE ai_call_logs, goods_item_tags, goods_items, tags, analysis_jobs, refresh_tokens, users RESTART IDENTITY CASCADE"
            )
        )
    redis_client = Redis.from_url(settings.redis_url, decode_responses=True)
    try:
        for pattern in ("rate:login:*", "rate:analysis:*"):
            keys = list(redis_client.scan_iter(match=pattern))
            if keys:
                redis_client.delete(*keys)
    finally:
        redis_client.close()
    storage = get_storage_client()
    if isinstance(storage, FakeStorageClient):
        storage.clear()


@pytest.fixture
def db_session() -> Generator[Session, None, None]:
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def client() -> Generator[TestClient, None, None]:
    def override_get_db() -> Generator[Session, None, None]:
        session = TestingSessionLocal()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
