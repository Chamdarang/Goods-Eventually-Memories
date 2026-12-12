from fastapi.testclient import TestClient
from pytest import MonkeyPatch

from app.api.v1 import health as health_api


def test_health_check(client: TestClient, monkeypatch: MonkeyPatch) -> None:
    response = client.get("/api/v1/health", headers={"X-Request-Id": "req-test-123"})
    assert response.status_code == 200
    assert response.headers.get("X-Request-Id") == "req-test-123"
    body = response.json()
    assert body["status"] == "ok"
    assert body["dependencies"]["database"] == "ok"
    assert body["dependencies"]["redis"] == "ok"
    assert body["features"] == {"core_api": "ok", "async_analysis": "ok"}

    # Redis 장애 시에도 DB가 정상이면 핵심 API 가용성(200) 유지 + async_analysis만 degraded 표시
    monkeypatch.setattr(health_api, "check_redis", lambda: False)
    degraded = client.get("/api/v1/health")
    assert degraded.status_code == 200
    assert degraded.json()["status"] == "degraded"
    assert degraded.json()["dependencies"] == {"database": "ok", "redis": "error"}
    assert degraded.json()["features"] == {"core_api": "ok", "async_analysis": "degraded"}

    queue_res = client.get("/api/v1/health/queue")
    assert queue_res.status_code == 200
    assert queue_res.json() == {
        "status": "ok",
        "queue": {"unqueued_jobs": 0, "stuck_jobs": 0, "expiring_jobs": 0},
    }
