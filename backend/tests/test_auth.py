from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient
from pytest import MonkeyPatch

from app.api.v1.auth import REFRESH_COOKIE_NAME
from app.main import app
from app.services import rate_limit


def _signup_and_login(client: TestClient, username: str = "collector01", password: str = "securePass123!") -> tuple[str, str]:
    signup_res = client.post(
        "/api/v1/auth/signup",
        json={"username": username, "password": password, "nickname": "수집가"},
    )
    assert signup_res.status_code == 201

    login_res = client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
    )
    assert login_res.status_code == 200
    access_token = login_res.json()["access_token"]
    refresh_cookie = login_res.cookies.get(REFRESH_COOKIE_NAME)
    assert refresh_cookie is not None
    return access_token, refresh_cookie


def test_signup_duplicate_username_returns_409(client: TestClient) -> None:
    payload = {"username": "dup_user", "password": "securePass123!", "nickname": "첫유저"}
    first = client.post("/api/v1/auth/signup", json=payload)
    assert first.status_code == 201
    assert first.json()["username"] == "dup_user"

    second = client.post("/api/v1/auth/signup", json=payload)
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "USERNAME_ALREADY_EXISTS"


def test_login_invalid_credentials_returns_401(client: TestClient) -> None:
    client.post(
        "/api/v1/auth/signup",
        json={"username": "user01", "password": "securePass123!"},
    )
    res = client.post(
        "/api/v1/auth/login",
        json={"username": "user01", "password": "wrongPassword!"},
    )
    assert res.status_code == 401
    assert res.json()["error"]["code"] == "INVALID_CREDENTIALS"


def test_me_returns_user_and_quota(client: TestClient) -> None:
    access_token, _ = _signup_and_login(client)

    me_res = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {access_token}"})
    assert me_res.status_code == 200
    body = me_res.json()
    assert body["username"] == "collector01"
    assert body["nickname"] == "수집가"
    assert body["quota"] == {
        "daily_limit": 50,
        "daily_used": 0,
        "daily_remaining": 50,
    }


def test_me_falls_back_to_null_quota_when_redis_down(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    access_token, _ = _signup_and_login(client)

    def broken_redis() -> object:
        raise RuntimeError("Redis unavailable")

    monkeypatch.setattr(rate_limit, "get_redis_client", broken_redis)

    me_res = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {access_token}"})
    assert me_res.status_code == 200
    assert me_res.json()["username"] == "collector01"
    assert me_res.json()["quota"] is None


def test_refresh_rotation_and_reuse_blocked(client: TestClient) -> None:
    _, first_refresh = _signup_and_login(client)

    # 1차 재발급 성공
    client.cookies.set(REFRESH_COOKIE_NAME, first_refresh)
    refresh_res = client.post("/api/v1/auth/refresh")
    assert refresh_res.status_code == 200
    second_refresh = refresh_res.cookies.get(REFRESH_COOKIE_NAME)
    assert second_refresh is not None
    assert second_refresh != first_refresh

    # 이미 소비된 1차 토큰 재사용 → 401 차단
    client.cookies.set(REFRESH_COOKIE_NAME, first_refresh)
    reuse_res = client.post("/api/v1/auth/refresh")
    assert reuse_res.status_code == 401
    assert reuse_res.json()["error"]["code"] == "INVALID_REFRESH_TOKEN"

    # 새로 발급된 2차 토큰은 정상 사용 가능
    client.cookies.set(REFRESH_COOKIE_NAME, second_refresh)
    third_res = client.post("/api/v1/auth/refresh")
    assert third_res.status_code == 200


def test_concurrent_refresh_allows_only_one_success(client: TestClient) -> None:
    _, refresh_cookie = _signup_and_login(client, username="race_user")

    def call_refresh() -> int:
        with TestClient(app) as local_client:
            local_client.cookies.set(REFRESH_COOKIE_NAME, refresh_cookie)
            res = local_client.post("/api/v1/auth/refresh")
            return res.status_code

    with ThreadPoolExecutor(max_workers=5) as executor:
        statuses = list(executor.map(lambda _: call_refresh(), range(5)))

    assert statuses.count(200) == 1
    assert statuses.count(401) == 4


def test_logout_revokes_refresh_token(client: TestClient) -> None:
    _, refresh_cookie = _signup_and_login(client, username="logout_user")

    client.cookies.set(REFRESH_COOKIE_NAME, refresh_cookie)
    logout_res = client.post("/api/v1/auth/logout")
    assert logout_res.status_code == 204

    client.cookies.set(REFRESH_COOKIE_NAME, refresh_cookie)
    after_logout = client.post("/api/v1/auth/refresh")
    assert after_logout.status_code == 401


def test_login_rate_limit_and_redis_fail_open(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    client.post(
        "/api/v1/auth/signup",
        json={"username": "brute_user", "password": "securePass123!"},
    )

    for _ in range(10):
        res = client.post(
            "/api/v1/auth/login",
            json={"username": "brute_user", "password": "wrongPassword!"},
        )
        assert res.status_code == 401

    limited = client.post(
        "/api/v1/auth/login",
        json={"username": "brute_user", "password": "securePass123!"},
    )
    assert limited.status_code == 429
    assert "Retry-After" in limited.headers
    assert limited.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"

    # Redis 장애 시 로그인은 Fail-Open으로 정상 동작해야 함
    def broken_redis() -> object:
        raise RuntimeError("Redis down")

    monkeypatch.setattr(rate_limit, "get_redis_client", broken_redis)

    ok_res = client.post(
        "/api/v1/auth/login",
        json={"username": "brute_user", "password": "securePass123!"},
    )
    assert ok_res.status_code == 200
    assert "access_token" in ok_res.json()


def test_profile_update_change_password_and_delete_account(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    from io import BytesIO
    from PIL import Image
    from sqlalchemy import select

    from app.api.v1 import analyses as analyses_api
    from app.models.analysis_job import AnalysisJob
    from app.services.storage import FakeStorageClient, get_storage_client
    from tests.conftest import TestingSessionLocal

    access_token, old_refresh = _signup_and_login(client, username="acct_user")
    headers = {"Authorization": f"Bearer {access_token}"}

    # 1) 닉네임 변경
    patched = client.patch("/api/v1/auth/me", headers=headers, json={"nickname": "새닉네임"})
    assert patched.status_code == 200
    assert patched.json()["nickname"] == "새닉네임"

    # 2) 비밀번호 변경 → 기존 Refresh Token 폐기 + 새 토큰 발급
    changed = client.post(
        "/api/v1/auth/change-password",
        headers=headers,
        json={"current_password": "securePass123!", "new_password": "newSecurePass456!"},
    )
    assert changed.status_code == 200
    new_access = changed.json()["access_token"]
    new_headers = {"Authorization": f"Bearer {new_access}"}

    client.cookies.set(REFRESH_COOKIE_NAME, old_refresh)
    assert client.post("/api/v1/auth/refresh").status_code == 401

    # 3) 이미지 업로드 후 회원 탈퇴 → S3 객체 및 DB 레코드 전체 정리
    monkeypatch.setattr(analyses_api, "enqueue_analysis_task", lambda _jid: None)
    buf = BytesIO()
    Image.new("RGB", (100, 100), color=(40, 120, 200)).save(buf, format="WEBP")
    up = client.post(
        "/api/v1/analyses",
        headers={**new_headers, "Idempotency-Key": "acct-del-1"},
        files={"image": ("del.webp", buf.getvalue(), "image/webp")},
    )
    assert up.status_code == 202
    job_id = up.json()["job_id"]

    with TestingSessionLocal() as db:
        img_key = db.scalar(select(AnalysisJob.image_key).where(AnalysisJob.id == job_id))
        assert img_key is not None
    storage = get_storage_client()
    assert isinstance(storage, FakeStorageClient)
    assert storage.exists(img_key)

    # 잘못된 비밀번호로 탈퇴 시도 → 401
    bad_del = client.request("DELETE", "/api/v1/auth/me", headers=new_headers, json={"password": "wrong!"})
    assert bad_del.status_code == 401

    # 정상 탈퇴 → 204 + S3 삭제 + 로그인 불가
    ok_del = client.request(
        "DELETE", "/api/v1/auth/me", headers=new_headers, json={"password": "newSecurePass456!"}
    )
    assert ok_del.status_code == 204
    assert not storage.exists(img_key)

    login_after = client.post(
        "/api/v1/auth/login",
        json={"username": "acct_user", "password": "newSecurePass456!"},
    )
    assert login_after.status_code == 401


def test_delete_account_partial_storage_failure_blocks_access_and_completes_in_batch(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    from io import BytesIO
    from PIL import Image
    from sqlalchemy import select

    from app.api.v1 import analyses as analyses_api
    from app.models.user import User
    from app.services.storage import FakeStorageClient, get_storage_client
    from app.worker.maintenance import run_expire_unsaved_jobs
    from tests.conftest import TestingSessionLocal

    monkeypatch.setattr(analyses_api, "enqueue_analysis_task", lambda _jid: None)
    access_token, _ = _signup_and_login(client, username="acct_partial")
    headers = {"Authorization": f"Bearer {access_token}"}

    buf = BytesIO()
    Image.new("RGB", (80, 80), color=(90, 90, 200)).save(buf, format="WEBP")
    up = client.post(
        "/api/v1/analyses",
        headers={**headers, "Idempotency-Key": "partial-1"},
        files={"image": ("p.webp", buf.getvalue(), "image/webp")},
    )
    assert up.status_code == 202

    storage = get_storage_client()
    assert isinstance(storage, FakeStorageClient)
    original_delete = storage.delete_object
    monkeypatch.setattr(storage, "delete_object", lambda _k: (_ for _ in ()).throw(RuntimeError("S3 down")))

    # S3 일시 실패 상황에서도 즉시 204 로그아웃 + deleting_at 마킹으로 재접근 차단
    del_res = client.request("DELETE", "/api/v1/auth/me", headers=headers, json={"password": "securePass123!"})
    assert del_res.status_code == 204
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 401
    assert (
        client.post(
            "/api/v1/auth/login",
            json={"username": "acct_partial", "password": "securePass123!"},
        ).status_code
        == 401
    )

    # S3 복구 후 만료 배치가 남은 이미지 정리 및 계정 DB 레코드 최종 삭제 완료
    monkeypatch.setattr(storage, "delete_object", original_delete)
    run_expire_unsaved_jobs(session_factory=TestingSessionLocal, storage=storage)

    with TestingSessionLocal() as db:
        assert db.scalar(select(User).where(User.username == "acct_partial")) is None
