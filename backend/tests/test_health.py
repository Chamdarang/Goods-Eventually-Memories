from fastapi.testclient import TestClient


def test_health_check(client: TestClient) -> None:
    response = client.get("/api/v1/health", headers={"X-Request-Id": "req-test-123"})
    assert response.status_code == 200
    assert response.headers.get("X-Request-Id") == "req-test-123"
    body = response.json()
    assert body["status"] == "ok"
    assert body["dependencies"]["database"] == "ok"
    assert body["dependencies"]["redis"] == "ok"
    assert body["queue"] == {"unqueued_jobs": 0, "stuck_jobs": 0, "expiring_jobs": 0}
