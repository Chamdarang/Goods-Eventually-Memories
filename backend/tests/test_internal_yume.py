from io import BytesIO
from uuid import UUID

from fastapi.testclient import TestClient
from PIL import Image
from pytest import MonkeyPatch

from app.api.v1 import analyses as analyses_api
from app.core.config import settings
from app.services.storage import FakeStorageClient, get_storage_client
from app.worker.tasks import run_analysis_job
from tests.conftest import TestingSessionLocal


def _img_bytes() -> bytes:
    buf = BytesIO()
    Image.new("RGB", (240, 240), color=(90, 140, 210)).save(buf, format="WEBP")
    return buf.getvalue()


def test_internal_api_rejects_disabled_or_invalid_key(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "internal_api_key", "")
    res_disabled = client.post(
        "/api/v1/internal/analyses",
        headers={"X-Internal-Api-Key": "any", "X-External-User-Id": "42"},
        files={"image": ("g.webp", _img_bytes(), "image/webp")},
    )
    assert res_disabled.status_code == 503
    assert res_disabled.json()["error"]["code"] == "INTERNAL_INTEGRATION_DISABLED"

    monkeypatch.setattr(settings, "internal_api_key", "super-secret-yume-key")
    res_wrong = client.post(
        "/api/v1/internal/analyses",
        headers={"X-Internal-Api-Key": "wrong-key", "X-External-User-Id": "42"},
        files={"image": ("g.webp", _img_bytes(), "image/webp")},
    )
    assert res_wrong.status_code == 401

    res_no_user = client.post(
        "/api/v1/internal/analyses",
        headers={"X-Internal-Api-Key": "super-secret-yume-key"},
        files={"image": ("g.webp", _img_bytes(), "image/webp")},
    )
    assert res_no_user.status_code == 400


def test_yume_internal_analysis_flow_mapping_isolation_and_cleanup(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "internal_api_key", "super-secret-yume-key")
    monkeypatch.setattr(analyses_api, "enqueue_analysis_task", lambda _jid: None)

    yume_user_42 = {
        "X-Internal-Api-Key": "super-secret-yume-key",
        "X-External-User-Id": "42",
        "Idempotency-Key": "yume-req-1",
    }
    yume_user_99 = {
        "X-Internal-Api-Key": "super-secret-yume-key",
        "X-External-User-Id": "99",
    }

    # 1) YUME Spring Boot -> GEM 분석 요청
    created = client.post(
        "/api/v1/internal/analyses",
        headers=yume_user_42,
        files={"image": ("keyring.webp", _img_bytes(), "image/webp")},
    )
    assert created.status_code == 202
    job_id = UUID(created.json()["job_id"])

    # 2) 워커 실행 (MockAIAnalyzer -> KEYRING)
    assert run_analysis_job(job_id, session_factory=TestingSessionLocal) == "succeeded"

    # 3) YUME 규격(yume_suggestion) 매핑 확인
    detail = client.get(f"/api/v1/internal/analyses/{job_id}", headers=yume_user_42)
    assert detail.status_code == 200
    body = detail.json()
    assert body["status"] == "SUCCEEDED"
    assert body["yume_suggestion"] == {
        "kind": "SOUVENIR",
        "category": "키링",
        "item_name": "파란 모자를 쓴 고양이 아크릴 키링",
        "tags": ["고양이", "아크릴", "파란색", "osaka"],
        "needs_review": False,
        "review_reason": None,
    }

    # 4) 다른 YUME 사용자(99)는 404 격리
    other = client.get(f"/api/v1/internal/analyses/{job_id}", headers=yume_user_99)
    assert other.status_code == 404

    # 5) 섀도우 계정은 일반 로그인 불가
    shadow_login = client.post(
        "/api/v1/auth/login",
        json={"username": "yume:42", "password": "!internal-service-account-login-disabled!"},
    )
    assert shadow_login.status_code == 401

    # 6) YUME 저장 완료/취소 후 임시 이미지 정리
    storage = get_storage_client()
    assert isinstance(storage, FakeStorageClient)
    assert len(storage._objects) == 1

    cleanup = client.delete(f"/api/v1/internal/analyses/{job_id}", headers=yume_user_42)
    assert cleanup.status_code == 204
    assert len(storage._objects) == 0
