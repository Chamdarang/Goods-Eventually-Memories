from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient
from redis import Redis
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.db.session import get_db
from app.main import app
from app.services.storage import FakeStorageClient, get_storage_client

settings.storage_backend = "fake"
settings.ai_provider = "mock"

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


@pytest.fixture(autouse=True)
def clean_test_state() -> Generator[None, None, None]:
    yield
    with test_engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE TABLE goods_item_tags, goods_items, tags, analysis_jobs, refresh_tokens, users RESTART IDENTITY CASCADE"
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
