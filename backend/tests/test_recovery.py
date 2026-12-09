from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from io import BytesIO
from threading import Event
from uuid import UUID

from fastapi.testclient import TestClient
from PIL import Image
from pytest import MonkeyPatch
from sqlalchemy import select, update

from app.api.v1 import analyses as analyses_api
from app.api.v1.auth import REFRESH_COOKIE_NAME
from app.main import app
from app.models.analysis_job import AnalysisJob
from app.models.enums import AnalysisJobStatus
from app.models.user import RefreshToken
from app.services import rate_limit
from app.services.ai_analyzer import AIAnalyzer, AIAnalyzerResult, MockAIAnalyzer
from app.services.storage import FakeStorageClient, get_storage_client
from app.worker.maintenance import (
    run_cleanup_expired_refresh_tokens,
    run_expire_unsaved_jobs,
    run_reconcile_unqueued_jobs,
    run_recover_stuck_jobs,
)
from app.worker.tasks import run_analysis_job
from tests.conftest import TestingSessionLocal


def _img_bytes() -> bytes:
    buf = BytesIO()
    Image.new("RGB", (200, 200), color=(40, 180, 120)).save(buf, format="WEBP")
    return buf.getvalue()


def _signup_login(client: TestClient, username: str) -> tuple[dict[str, str], str]:
    assert client.post("/api/v1/auth/signup", json={"username": username, "password": "securePass123!"}).status_code == 201
    res = client.post("/api/v1/auth/login", json={"username": username, "password": "securePass123!"})
    assert res.status_code == 200
    cookie = res.cookies.get(REFRESH_COOKIE_NAME)
    assert cookie is not None
    return {"Authorization": f"Bearer {res.json()['access_token']}"}, cookie


def _make_succeeded_job(client: TestClient, headers: dict[str, str], monkeypatch: MonkeyPatch, key: str) -> tuple[UUID, str]:
    monkeypatch.setattr(analyses_api, "enqueue_analysis_task", lambda _jid: None)
    res = client.post(
        "/api/v1/analyses",
        headers={**headers, "Idempotency-Key": key},
        files={"image": ("item.webp", _img_bytes(), "image/webp")},
    )
    assert res.status_code == 202
    job_id = UUID(res.json()["job_id"])
    assert run_analysis_job(job_id, session_factory=TestingSessionLocal) == "succeeded"
    with TestingSessionLocal() as db:
        image_key = db.scalar(select(AnalysisJob.image_key).where(AnalysisJob.id == job_id))
        assert image_key is not None
    return job_id, image_key


def test_race_between_expire_batch_and_goods_save_never_deletes_saved_image(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    headers, _ = _signup_login(client, "rec_race_save")
    job_id, image_key = _make_succeeded_job(client, headers, monkeypatch, "race-save")
    storage = get_storage_client()
    assert isinstance(storage, FakeStorageClient)

    # 만료 경계 시각으로 설정 (배치 실행 시점 +2초)
    future_now = datetime.now(timezone.utc) + timedelta(hours=24, seconds=2)

    def try_save() -> int:
        with TestClient(app) as local_client:
            res = local_client.post(
                "/api/v1/goods",
                headers=headers,
                json={"analysis_job_id": str(job_id), "name": "경합 굿즈", "category": "KEYRING", "tags": []},
            )
            return res.status_code

    def try_expire() -> dict[str, int]:
        return run_expire_unsaved_jobs(now=future_now, session_factory=TestingSessionLocal, storage=storage)

    with ThreadPoolExecutor(max_workers=2) as executor:
        save_fut = executor.submit(try_save)
        expire_fut = executor.submit(try_expire)
        save_status = save_fut.result()
        expire_res = expire_fut.result()

    if save_status == 201:
        # 저장이 이겼으면 배치가 S3 이미지를 절대 지우지 않았어야 함
        assert expire_res["expired"] == 0
        assert storage.exists(image_key)
    else:
        # 배치가 먼저 선점했으면 저장은 410으로 거절되고 S3 이미지는 삭제됨
        assert save_status == 410
        assert expire_res["expired"] == 1
        assert not storage.exists(image_key)


def test_race_between_expire_batch_and_manual_retry(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    headers, _ = _signup_login(client, "rec_race_retry")
    job_id, image_key = _make_succeeded_job(client, headers, monkeypatch, "race-retry")
    storage = get_storage_client()
    assert isinstance(storage, FakeStorageClient)

    # FAILED(retryable=True) 상태로 설정
    past_expire = datetime.now(timezone.utc) + timedelta(seconds=10)
    with TestingSessionLocal() as db:
        db.execute(
            update(AnalysisJob)
            .where(AnalysisJob.id == job_id)
            .values(
                status=AnalysisJobStatus.FAILED.value,
                error_code="AI_TIMEOUT",
                error_message="timeout",
                expires_at=past_expire,
            )
        )
        db.commit()

    # 배치가 선점·커밋한 뒤에는 수동 재시도가 410으로 차단됨
    expire_res = run_expire_unsaved_jobs(
        now=past_expire + timedelta(seconds=1),
        session_factory=TestingSessionLocal,
        storage=storage,
    )
    assert expire_res["expired"] == 1
    assert not storage.exists(image_key)

    retry_res = client.post(f"/api/v1/analyses/{job_id}/retry", headers=headers)
    assert retry_res.status_code == 410


def test_expire_batch_recovers_leftover_expiring_from_failed_delete(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    headers, _ = _signup_login(client, "rec_leftover")
    job_id, image_key = _make_succeeded_job(client, headers, monkeypatch, "leftover-1")
    storage = get_storage_client()
    assert isinstance(storage, FakeStorageClient)

    # 이전 배치 중단 또는 굿즈 삭제 S3 실패로 EXPIRING 상태만 남은 상황 시뮬레이션
    with TestingSessionLocal() as db:
        db.execute(
            update(AnalysisJob)
            .where(AnalysisJob.id == job_id)
            .values(status=AnalysisJobStatus.EXPIRING.value, expires_at=None)
        )
        db.commit()

    res = run_expire_unsaved_jobs(session_factory=TestingSessionLocal, storage=storage)
    assert res["expired"] == 1
    assert not storage.exists(image_key)

    with TestingSessionLocal() as db:
        status_after = db.scalar(select(AnalysisJob.status).where(AnalysisJob.id == job_id))
        assert status_after == AnalysisJobStatus.EXPIRED.value


def test_stuck_processing_recovery_and_zombie_worker_fencing(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    headers, _ = _signup_login(client, "rec_zombie")
    monkeypatch.setattr(analyses_api, "enqueue_analysis_task", lambda _jid: None)
    res = client.post(
        "/api/v1/analyses",
        headers=headers,
        files={"image": ("z.webp", _img_bytes(), "image/webp")},
    )
    job_id = UUID(res.json()["job_id"])

    started_evt = Event()
    release_evt = Event()

    class SlowZombieAnalyzer(AIAnalyzer):
        def analyze(self, image_bytes: bytes, mime_type: str) -> AIAnalyzerResult:
            started_evt.set()
            release_evt.wait(timeout=5)
            return MockAIAnalyzer().analyze(image_bytes, mime_type)

    # 워커 #1 (attempt_no=1) 실행 시작 후 멈춤
    with ThreadPoolExecutor(max_workers=1) as executor:
        zombie_fut = executor.submit(
            run_analysis_job,
            job_id,
            session_factory=TestingSessionLocal,
            analyzer=SlowZombieAnalyzer(),
        )
        assert started_evt.wait(timeout=3)

        # 3분 경과 시점으로 고착 복구 배치 실행 → QUEUED 재큐잉
        recovery = run_recover_stuck_jobs(
            now=datetime.now(timezone.utc) + timedelta(minutes=4),
            session_factory=TestingSessionLocal,
        )
        assert recovery == {"requeued": 1, "failed": 0}

        # 새 워커 #2 (attempt_no=2)가 정상 완료
        assert run_analysis_job(job_id, session_factory=TestingSessionLocal, analyzer=MockAIAnalyzer()) == "succeeded"

        # 이제 좀비 워커 #1이 뒤늦게 깨어나 결과를 쓰려 하지만 Fencing으로 차단됨!
        release_evt.set()
        zombie_outcome = zombie_fut.result()
        assert zombie_outcome == "fenced"

    with TestingSessionLocal() as db:
        job = db.scalar(select(AnalysisJob).where(AnalysisJob.id == job_id))
        assert job is not None
        assert job.status == AnalysisJobStatus.SUCCEEDED.value
        assert job.attempt_no == 2


def test_reconcile_unqueued_republishes_respects_backoff_and_times_out_after_10m(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    headers, _ = _signup_login(client, "rec_reconcile")

    def broken_enqueue(_jid: UUID) -> None:
        raise RuntimeError("Redis broker timeout")

    monkeypatch.setattr(analyses_api, "enqueue_analysis_task", broken_enqueue)
    res1 = client.post(
        "/api/v1/analyses",
        headers={**headers, "Idempotency-Key": "rec-1"},
        files={"image": ("1.webp", _img_bytes(), "image/webp")},
    )
    res2 = client.post(
        "/api/v1/analyses",
        headers={**headers, "Idempotency-Key": "rec-2"},
        files={"image": ("2.webp", _img_bytes(), "image/webp")},
    )
    j_republish = UUID(res1.json()["job_id"])
    j_timeout = UUID(res2.json()["job_id"])

    now = datetime.now(timezone.utc)
    # j_republish: 45초 전 queued, 백오프 20초 뒤 → 아직 조기 재발행 금지
    with TestingSessionLocal() as db:
        db.execute(
            update(AnalysisJob)
            .where(AnalysisJob.id == j_republish)
            .values(queued_at=now - timedelta(seconds=45), next_retry_at=now + timedelta(seconds=20))
        )
        # j_timeout: 11분 전 queued → 10분 초과로 FAILED(QUEUE_UNAVAILABLE) 마감 대상
        db.execute(
            update(AnalysisJob)
            .where(AnalysisJob.id == j_timeout)
            .values(queued_at=now - timedelta(minutes=11))
        )
        db.commit()

    republished: list[UUID] = []
    out1 = run_reconcile_unqueued_jobs(
        now=now,
        session_factory=TestingSessionLocal,
        enqueue_fn=lambda jid: republished.append(jid),
    )
    assert out1 == {"requeued": 0, "timed_out": 1}
    assert republished == []

    # 백오프 시간이 지난 뒤(now + 25s)에는 정상 재발행 + enqueued_at 기록
    out2 = run_reconcile_unqueued_jobs(
        now=now + timedelta(seconds=25),
        session_factory=TestingSessionLocal,
        enqueue_fn=lambda jid: republished.append(jid),
    )
    assert out2 == {"requeued": 1, "timed_out": 0}
    assert republished == [j_republish]

    with TestingSessionLocal() as db:
        j1 = db.scalar(select(AnalysisJob).where(AnalysisJob.id == j_republish))
        j2 = db.scalar(select(AnalysisJob).where(AnalysisJob.id == j_timeout))
        assert j1 is not None and j1.enqueued_at is not None
        assert j2 is not None and j2.status == AnalysisJobStatus.FAILED.value
        assert j2.error_code == "QUEUE_UNAVAILABLE"


def test_redis_outage_isolates_auth_and_goods_while_failing_closed_on_analyses(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    headers, refresh_cookie = _signup_login(client, "rec_redis_iso")
    job_id, _ = _make_succeeded_job(client, headers, monkeypatch, "iso-1")

    created = client.post(
        "/api/v1/goods",
        headers=headers,
        json={"analysis_job_id": str(job_id), "name": "격리 테스트 키링", "category": "KEYRING", "tags": ["격리"]},
    )
    assert created.status_code == 201
    goods_id = created.json()["id"]

    # Redis 전면 장애 주입
    def broken_redis() -> object:
        raise RuntimeError("Redis completely down")

    monkeypatch.setattr(rate_limit, "get_redis_client", broken_redis)

    # 1) 분석 요청은 Fail-Closed 503
    analysis_res = client.post(
        "/api/v1/analyses",
        headers=headers,
        files={"image": ("x.webp", _img_bytes(), "image/webp")},
    )
    assert analysis_res.status_code == 503

    # 2) 로그인, 토큰 재발급, /auth/me(quota: null), 굿즈 조회/수정/삭제는 모두 정상!
    login_res = client.post(
        "/api/v1/auth/login",
        json={"username": "rec_redis_iso", "password": "securePass123!"},
    )
    assert login_res.status_code == 200

    client.cookies.set(REFRESH_COOKIE_NAME, refresh_cookie)
    refresh_res = client.post("/api/v1/auth/refresh")
    assert refresh_res.status_code == 200

    me_res = client.get("/api/v1/auth/me", headers=headers)
    assert me_res.status_code == 200
    assert me_res.json()["quota"] is None

    list_res = client.get("/api/v1/goods", headers=headers)
    assert list_res.status_code == 200
    assert len(list_res.json()["items"]) == 1

    patch_res = client.patch(f"/api/v1/goods/{goods_id}", headers=headers, json={"name": "수정됨"})
    assert patch_res.status_code == 200

    del_res = client.delete(f"/api/v1/goods/{goods_id}", headers=headers)
    assert del_res.status_code == 204


def test_cleanup_expired_refresh_tokens(client: TestClient) -> None:
    _signup_login(client, "rec_rt_clean")
    deleted = run_cleanup_expired_refresh_tokens(
        now=datetime.now(timezone.utc) + timedelta(days=8),
        session_factory=TestingSessionLocal,
    )
    assert deleted >= 1
    with TestingSessionLocal() as db:
        remaining = db.scalars(select(RefreshToken)).all()
        assert remaining == []
