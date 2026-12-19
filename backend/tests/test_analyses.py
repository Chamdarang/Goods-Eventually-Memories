from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from io import BytesIO
from uuid import UUID

from fastapi.testclient import TestClient
from PIL import Image
from pytest import MonkeyPatch
from sqlalchemy import select, update

from app.api.v1 import analyses as analyses_api
from app.core.config import settings
from app.main import app
from app.models.analysis_job import AnalysisJob
from app.models.enums import AnalysisJobStatus
from app.services import rate_limit
from app.services.ai_analyzer import AIAnalyzer, AIAnalyzerError, AIAnalyzerResult, MockAIAnalyzer
from app.services.storage import FakeStorageClient, get_storage_client
from app.worker.tasks import run_analysis_job
from tests.conftest import TestingSessionLocal


def _make_image_bytes(width: int = 320, height: int = 240, fmt: str = "WEBP") -> bytes:
    buf = BytesIO()
    img = Image.new("RGB", (width, height), color=(64, 128, 220))
    img.save(buf, format=fmt)
    return buf.getvalue()


def _auth_header(client: TestClient, username: str = "u_analysis") -> dict[str, str]:
    res = client.post(
        "/api/v1/auth/signup",
        json={"username": username, "password": "securePass123!"},
    )
    assert res.status_code == 201
    login_res = client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": "securePass123!"},
    )
    assert login_res.status_code == 200
    return {"Authorization": f"Bearer {login_res.json()['access_token']}"}


def test_upload_analyze_and_get_suggestion_dto(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    enqueued: list[UUID] = []
    monkeypatch.setattr(analyses_api, "enqueue_analysis_task", lambda jid: enqueued.append(jid))

    headers = _auth_header(client)
    res = client.post(
        "/api/v1/analyses",
        headers={**headers, "Idempotency-Key": "idem-001"},
        files={"image": ("keyring.webp", _make_image_bytes(), "image/webp")},
    )
    assert res.status_code == 202
    job_id = UUID(res.json()["job_id"])
    assert res.json()["status"] == "QUEUED"
    assert enqueued == [job_id]

    # 워커 실행 (MockAIAnalyzer)
    outcome = run_analysis_job(job_id, session_factory=TestingSessionLocal)
    assert outcome == "succeeded"

    detail = client.get(f"/api/v1/analyses/{job_id}", headers=headers)
    assert detail.status_code == 200
    body = detail.json()
    assert body["status"] == "SUCCEEDED"
    assert body["error"] is None
    assert body["suggestion"]["name"] == "파란 모자를 쓴 고양이 아크릴 키링"
    assert body["suggestion"]["category"] == "KEYRING"
    assert isinstance(body["suggestion"]["features"], list)
    assert "파란색·흰색" in body["suggestion"]["features"]
    assert "confidence" not in body["suggestion"]


def test_image_validation_rejects_invalid_and_oversized(client: TestClient) -> None:
    headers = _auth_header(client, "u_img")

    # 위장 텍스트 파일
    bad = client.post(
        "/api/v1/analyses",
        headers=headers,
        files={"image": ("fake.webp", b"not-an-image", "image/webp")},
    )
    assert bad.status_code == 400
    assert bad.json()["error"]["code"] == "INVALID_IMAGE"

    # 2MB 초과
    too_large = client.post(
        "/api/v1/analyses",
        headers=headers,
        files={"image": ("big.webp", b"x" * (2 * 1024 * 1024 + 1), "image/webp")},
    )
    assert too_large.status_code == 400
    assert too_large.json()["error"]["code"] == "IMAGE_TOO_LARGE"

    # 해상도 2048px 초과
    huge_dim = client.post(
        "/api/v1/analyses",
        headers=headers,
        files={"image": ("huge.png", _make_image_bytes(2100, 100, "PNG"), "image/png")},
    )
    assert huge_dim.status_code == 400
    assert huge_dim.json()["error"]["code"] == "IMAGE_RESOLUTION_TOO_LARGE"


def test_idempotency_key_deduplicates_without_consuming_quota(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    monkeypatch.setattr(analyses_api, "enqueue_analysis_task", lambda _jid: None)
    headers = _auth_header(client, "u_idem")
    img = _make_image_bytes()

    first = client.post(
        "/api/v1/analyses",
        headers={**headers, "Idempotency-Key": "same-key-1"},
        files={"image": ("a.webp", img, "image/webp")},
    )
    second = client.post(
        "/api/v1/analyses",
        headers={**headers, "Idempotency-Key": "same-key-1"},
        files={"image": ("a.webp", img, "image/webp")},
    )
    assert first.status_code == 202
    assert second.status_code == 202
    assert first.json()["job_id"] == second.json()["job_id"]

    me = client.get("/api/v1/auth/me", headers=headers)
    assert me.json()["quota"]["daily_used"] == 1


def test_concurrent_same_idempotency_key_compensates_storage_and_quota(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    monkeypatch.setattr(analyses_api, "enqueue_analysis_task", lambda _jid: None)
    headers = _auth_header(client, "u_race_idem")
    img = _make_image_bytes()

    def send_once() -> tuple[int, str]:
        with TestClient(app) as local_client:
            res = local_client.post(
                "/api/v1/analyses",
                headers={**headers, "Idempotency-Key": "race-key-999"},
                files={"image": ("r.webp", img, "image/webp")},
            )
            return res.status_code, res.json()["job_id"]

    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(lambda _: send_once(), range(4)))

    statuses = [r[0] for r in results]
    job_ids = {r[1] for r in results}
    assert statuses == [202, 202, 202, 202]
    assert len(job_ids) == 1

    storage = get_storage_client()
    assert isinstance(storage, FakeStorageClient)
    assert len(storage._objects) == 1

    me = client.get("/api/v1/auth/me", headers=headers)
    assert me.json()["quota"]["daily_used"] == 1


def test_rate_limit_minute_daily_kst_reset_and_redis_fail_closed(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    monkeypatch.setattr(analyses_api, "enqueue_analysis_task", lambda _jid: None)
    monkeypatch.setattr(settings, "minute_analysis_limit", 5)
    headers = _auth_header(client, "u_rl")
    img = _make_image_bytes()

    # 분당 5회 성공, 6번째 429
    for i in range(5):
        res = client.post(
            "/api/v1/analyses",
            headers={**headers, "Idempotency-Key": f"m-{i}"},
            files={"image": ("a.webp", img, "image/webp")},
        )
        assert res.status_code == 202

    blocked = client.post(
        "/api/v1/analyses",
        headers={**headers, "Idempotency-Key": "m-over"},
        files={"image": ("a.webp", img, "image/webp")},
    )
    assert blocked.status_code == 429
    assert "Retry-After" in blocked.headers

    # 일일 한도 초과 및 KST 자정 이후 리셋 단위 검증 (현재 시각과 겹치지 않는 미래 날짜 사용)
    monkeypatch.setattr(settings, "minute_analysis_limit", 100)
    monkeypatch.setattr(settings, "daily_analysis_limit", 2)
    uid = UUID(client.get("/api/v1/auth/me", headers=headers).json()["id"])
    future_base = (datetime.now(rate_limit.KST) + timedelta(days=5)).replace(
        hour=0, minute=0, second=5, microsecond=0
    )
    day1 = future_base - timedelta(minutes=1)
    day2 = future_base

    rate_limit.consume_analysis_rate_limit(uid, now=day2)
    rate_limit.consume_analysis_rate_limit(uid, now=day2)
    try:
        rate_limit.consume_analysis_rate_limit(uid, now=day2)
        assert False, "일일 한도 초과 시 AppException이 발생해야 합니다."
    except Exception as exc:
        assert getattr(exc, "status_code", None) == 429

    # KST 다음 날(day2+1일)에는 새 키로 리셋되어 통과
    day3 = day2 + timedelta(days=1)
    rate_limit.consume_analysis_rate_limit(uid, now=day3)
    assert day1.strftime("%Y-%m-%d") != day2.strftime("%Y-%m-%d")

    # Redis 장애 시 Fail-Closed (503)
    def broken_redis() -> object:
        raise RuntimeError("Redis down")

    monkeypatch.setattr(rate_limit, "get_redis_client", broken_redis)
    unavailable = client.post(
        "/api/v1/analyses",
        headers={**headers, "Idempotency-Key": "redis-down"},
        files={"image": ("a.webp", img, "image/webp")},
    )
    assert unavailable.status_code == 503
    assert unavailable.json()["error"]["code"] == "ANALYSIS_SERVICE_UNAVAILABLE"


def test_ownership_isolation_returns_404(client: TestClient, monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setattr(analyses_api, "enqueue_analysis_task", lambda _jid: None)
    headers_a = _auth_header(client, "owner_a")
    headers_b = _auth_header(client, "owner_b")

    res = client.post(
        "/api/v1/analyses",
        headers=headers_a,
        files={"image": ("a.webp", _make_image_bytes(), "image/webp")},
    )
    job_id = res.json()["job_id"]

    other_get = client.get(f"/api/v1/analyses/{job_id}", headers=headers_b)
    assert other_get.status_code == 404

    other_retry = client.post(f"/api/v1/analyses/{job_id}/retry", headers=headers_b)
    assert other_retry.status_code == 404


def test_worker_auto_retry_manual_retry_and_non_retryable(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    monkeypatch.setattr(analyses_api, "enqueue_analysis_task", lambda _jid: None)
    headers = _auth_header(client, "u_retry")

    # 1) 일시 오류 3회 → 자동 재시도 2회 후 FAILED(retryable=True) → 수동 재시도 성공
    res = client.post(
        "/api/v1/analyses",
        headers=headers,
        files={"image": ("t.webp", _make_image_bytes(), "image/webp")},
    )
    job_id = UUID(res.json()["job_id"])

    class TransientFailAnalyzer(AIAnalyzer):
        def analyze(self, image_bytes: bytes, mime_type: str) -> AIAnalyzerResult:
            raise AIAnalyzerError("AI_TIMEOUT", "타임아웃", retryable=True)

    scheduled_backoffs: list[int] = []
    # 1차 실패 → 자동 재시도 1회 예약
    out1 = run_analysis_job(
        job_id,
        session_factory=TestingSessionLocal,
        analyzer=TransientFailAnalyzer(),
        schedule_retry=lambda _jid, b: scheduled_backoffs.append(b),
    )
    assert out1 == "retry_scheduled"
    assert scheduled_backoffs == [5]

    # next_retry_at 이전 조기 실행은 skipped
    early = run_analysis_job(job_id, session_factory=TestingSessionLocal, analyzer=TransientFailAnalyzer())
    assert early == "skipped"

    # next_retry_at 경과 시켜 2차 실패 → 자동 재시도 2회 예약
    past = datetime.now(timezone.utc) - timedelta(seconds=1)
    with TestingSessionLocal() as db:
        db.execute(update(AnalysisJob).where(AnalysisJob.id == job_id).values(next_retry_at=past))
        db.commit()
    out2 = run_analysis_job(
        job_id,
        session_factory=TestingSessionLocal,
        analyzer=TransientFailAnalyzer(),
        schedule_retry=lambda _jid, b: scheduled_backoffs.append(b),
    )
    assert out2 == "retry_scheduled"
    assert scheduled_backoffs == [5, 15]

    # 3차 실패 → 재시도 한도 초과로 FAILED
    with TestingSessionLocal() as db:
        db.execute(update(AnalysisJob).where(AnalysisJob.id == job_id).values(next_retry_at=past))
        db.commit()
    out3 = run_analysis_job(job_id, session_factory=TestingSessionLocal, analyzer=TransientFailAnalyzer())
    assert out3 == "failed"

    failed_detail = client.get(f"/api/v1/analyses/{job_id}", headers=headers).json()
    assert failed_detail["status"] == "FAILED"
    assert failed_detail["error"]["retryable"] is True

    # 수동 재시도 → 초기화 후 QUEUED → MockAIAnalyzer로 성공
    retry_res = client.post(f"/api/v1/analyses/{job_id}/retry", headers=headers)
    assert retry_res.status_code == 202
    assert retry_res.json()["status"] == "QUEUED"

    out_ok = run_analysis_job(job_id, session_factory=TestingSessionLocal, analyzer=MockAIAnalyzer())
    assert out_ok == "succeeded"

    # 2) 영구 오류 → 즉시 FAILED(retryable=False), 일일 할당량 자동 환급, 수동 재시도 400 차단
    before_used = client.get("/api/v1/auth/me", headers=headers).json()["quota"]["daily_used"]
    res2 = client.post(
        "/api/v1/analyses",
        headers=headers,
        files={"image": ("p.webp", _make_image_bytes(), "image/webp")},
    )
    perm_job_id = UUID(res2.json()["job_id"])
    assert client.get("/api/v1/auth/me", headers=headers).json()["quota"]["daily_used"] == before_used + 1

    class PermanentFailAnalyzer(AIAnalyzer):
        def analyze(self, image_bytes: bytes, mime_type: str) -> AIAnalyzerResult:
            raise AIAnalyzerError("CONTENT_POLICY_BLOCKED", "정책 위반", retryable=False)

    assert run_analysis_job(perm_job_id, session_factory=TestingSessionLocal, analyzer=PermanentFailAnalyzer()) == "failed"
    # 최종 FAILED 마감 시 일일 사용량 1회 환급 확인
    assert client.get("/api/v1/auth/me", headers=headers).json()["quota"]["daily_used"] == before_used
    perm_retry = client.post(f"/api/v1/analyses/{perm_job_id}/retry", headers=headers)
    assert perm_retry.status_code == 400


def test_enqueue_failure_keeps_queued_and_pending_excludes_expired(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    def failing_enqueue(_jid: UUID) -> None:
        raise RuntimeError("Broker timeout")

    monkeypatch.setattr(analyses_api, "enqueue_analysis_task", failing_enqueue)
    headers = _auth_header(client, "u_pending")

    res = client.post(
        "/api/v1/analyses",
        headers=headers,
        files={"image": ("q.webp", _make_image_bytes(), "image/webp")},
    )
    assert res.status_code == 202
    job_id = UUID(res.json()["job_id"])

    # 큐 발행 실패해도 FAILED로 덮어쓰지 않고 QUEUED + enqueued_at=NULL 유지
    with TestingSessionLocal() as db:
        job = db.scalar(select(AnalysisJob).where(AnalysisJob.id == job_id))
        assert job is not None
        assert job.status == AnalysisJobStatus.QUEUED.value
        assert job.enqueued_at is None

    # pending 조회에 포함됨
    pending = client.get("/api/v1/analyses/pending", headers=headers)
    assert pending.status_code == 200
    assert [item["job_id"] for item in pending.json()["items"]] == [str(job_id)]

    # expires_at이 지난 작업은 pending 조회에서 제외됨
    with TestingSessionLocal() as db:
        db.execute(
            update(AnalysisJob)
            .where(AnalysisJob.id == job_id)
            .values(
                status=AnalysisJobStatus.SUCCEEDED.value,
                expires_at=datetime.now(timezone.utc) - timedelta(minutes=1),
            )
        )
        db.commit()

    pending_after = client.get("/api/v1/analyses/pending", headers=headers)
    assert pending_after.json()["items"] == []


def test_cancel_unsaved_analysis_removes_from_pending_and_deletes_storage(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    monkeypatch.setattr(analyses_api, "enqueue_analysis_task", lambda _jid: None)
    headers = _auth_header(client, "u_cancel")
    storage = get_storage_client()
    assert isinstance(storage, FakeStorageClient)

    res = client.post(
        "/api/v1/analyses",
        headers=headers,
        files={"image": ("c.webp", _make_image_bytes(), "image/webp")},
    )
    job_id = UUID(res.json()["job_id"])

    with TestingSessionLocal() as db:
        image_key = db.scalar(select(AnalysisJob.image_key).where(AnalysisJob.id == job_id))
        assert image_key is not None and storage.exists(image_key)

    del_res = client.delete(f"/api/v1/analyses/{job_id}", headers=headers)
    assert del_res.status_code == 204
    assert not storage.exists(image_key)

    pending = client.get("/api/v1/analyses/pending", headers=headers)
    assert pending.json()["items"] == []

    with TestingSessionLocal() as db:
        status_after = db.scalar(select(AnalysisJob.status).where(AnalysisJob.id == job_id))
        assert status_after == AnalysisJobStatus.EXPIRED.value

    # 이미 SAVED된 작업은 취소 불가 (409)
    res2 = client.post(
        "/api/v1/analyses",
        headers=headers,
        files={"image": ("c2.webp", _make_image_bytes(), "image/webp")},
    )
    saved_job_id = UUID(res2.json()["job_id"])
    assert run_analysis_job(saved_job_id, session_factory=TestingSessionLocal) == "succeeded"
    save_res = client.post(
        "/api/v1/goods",
        headers=headers,
        json={"analysis_job_id": str(saved_job_id), "name": "저장됨", "category": "KEYRING", "tags": []},
    )
    assert save_res.status_code == 201
    cancel_saved = client.delete(f"/api/v1/analyses/{saved_job_id}", headers=headers)
    assert cancel_saved.status_code == 409


def test_analysis_stats_aggregates_user_metrics_and_isolates_others(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    monkeypatch.setattr(analyses_api, "enqueue_analysis_task", lambda _jid: None)
    headers_a = _auth_header(client, "stats_a")
    headers_b = _auth_header(client, "stats_b")

    # 유저 A: 성공 1건 + 실패 1건
    r1 = client.post(
        "/api/v1/analyses",
        headers=headers_a,
        files={"image": ("s1.webp", _make_image_bytes(), "image/webp")},
    )
    j1 = UUID(r1.json()["job_id"])
    assert run_analysis_job(j1, session_factory=TestingSessionLocal) == "succeeded"

    r2 = client.post(
        "/api/v1/analyses",
        headers=headers_a,
        files={"image": ("s2.webp", _make_image_bytes(), "image/webp")},
    )
    j2 = UUID(r2.json()["job_id"])

    class PermFail(AIAnalyzer):
        def analyze(self, image_bytes: bytes, mime_type: str) -> AIAnalyzerResult:
            raise AIAnalyzerError("INVALID_IMAGE", "실패", retryable=False)

    assert run_analysis_job(j2, session_factory=TestingSessionLocal, analyzer=PermFail()) == "failed"

    stats_a = client.get("/api/v1/analyses/stats", headers=headers_a)
    assert stats_a.status_code == 200
    body_a = stats_a.json()
    assert body_a["total_jobs"] == 2
    assert body_a["succeeded_count"] == 1
    assert body_a["failed_count"] == 1
    assert body_a["success_rate"] == 50.0
    assert body_a["total_input_tokens"] == 420
    assert body_a["total_output_tokens"] == 115
    assert body_a["total_estimated_cost_usd"] == "0.000250"
    assert len(body_a["by_model"]) == 1

    # 사용자가 실패 작업 j2를 취소(삭제)하면 failed_count에서 제외됨
    assert client.delete(f"/api/v1/analyses/{j2}", headers=headers_a).status_code == 204
    stats_after_cancel = client.get("/api/v1/analyses/stats", headers=headers_a).json()
    assert stats_after_cancel["failed_count"] == 0
    assert stats_after_cancel["success_rate"] == 100.0

    # 유저 B는 0건 격리
    stats_b = client.get("/api/v1/analyses/stats", headers=headers_b).json()
    assert stats_b["total_jobs"] == 0
    assert stats_b["success_rate"] is None
