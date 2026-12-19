from datetime import datetime, timedelta, timezone
from io import BytesIO
from uuid import UUID

from fastapi.testclient import TestClient
from PIL import Image
from pytest import MonkeyPatch
from sqlalchemy import select, update

from app.api.v1 import analyses as analyses_api
from app.models.analysis_job import AnalysisJob
from app.models.enums import AnalysisJobStatus
from app.services.ai_analyzer import AIAnalyzer, AIAnalyzerError, AIAnalyzerResult
from app.services.storage import FakeStorageClient, get_storage_client
from app.worker.tasks import run_analysis_job
from tests.conftest import TestingSessionLocal


def _img_bytes() -> bytes:
    buf = BytesIO()
    Image.new("RGB", (200, 200), color=(200, 80, 80)).save(buf, format="WEBP")
    return buf.getvalue()


def _auth_header(client: TestClient, username: str) -> dict[str, str]:
    assert client.post("/api/v1/auth/signup", json={"username": username, "password": "securePass123!"}).status_code == 201
    res = client.post("/api/v1/auth/login", json={"username": username, "password": "securePass123!"})
    assert res.status_code == 200
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def _create_succeeded_job(client: TestClient, headers: dict[str, str], monkeypatch: MonkeyPatch, key: str) -> UUID:
    monkeypatch.setattr(analyses_api, "enqueue_analysis_task", lambda _jid: None)
    res = client.post(
        "/api/v1/analyses",
        headers={**headers, "Idempotency-Key": key},
        files={"image": ("g.webp", _img_bytes(), "image/webp")},
    )
    assert res.status_code == 202
    job_id = UUID(res.json()["job_id"])
    assert run_analysis_job(job_id, session_factory=TestingSessionLocal) == "succeeded"
    return job_id


def test_create_goods_from_succeeded_and_duplicate_returns_409(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    headers = _auth_header(client, "g_user1")
    job_id = _create_succeeded_job(client, headers, monkeypatch, "g-k1")

    # NEEDS_REVIEW는 저장 불가 (400)
    bad_cat = client.post(
        "/api/v1/goods",
        headers=headers,
        json={
            "analysis_job_id": str(job_id),
            "name": "확인필요 굿즈",
            "category": "NEEDS_REVIEW",
            "features": [],
            "tags": [],
        },
    )
    assert bad_cat.status_code == 400
    assert bad_cat.json()["error"]["code"] == "INVALID_CATEGORY"

    # 정상 저장 + 태그 정규화 (공백/소문자/중복 제거)
    created = client.post(
        "/api/v1/goods",
        headers=headers,
        json={
            "analysis_job_id": str(job_id),
            "name": "오사카 고양이 키링",
            "category": "KEYRING",
            "features": ["파란색·흰색", "아크릴"],
            "tags": ["  OSAKA  ", "osaka", "고양이", "  아크릴   키링 "],
            "memo": "도톤보리에서 구매",
        },
    )
    assert created.status_code == 201
    body = created.json()
    goods_id = body["id"]
    assert body["category"] == "KEYRING"
    assert body["tags"] == ["osaka", "고양이", "아크릴 키링"]

    # 연결된 분석 작업이 SAVED + goods_item_id 반환
    job_detail = client.get(f"/api/v1/analyses/{job_id}", headers=headers).json()
    assert job_detail["status"] == "SAVED"
    assert job_detail["goods_item_id"] == goods_id

    # 중복 저장 → 409 Conflict
    dup = client.post(
        "/api/v1/goods",
        headers=headers,
        json={
            "analysis_job_id": str(job_id),
            "name": "중복 저장",
            "category": "KEYRING",
            "features": [],
            "tags": [],
        },
    )
    assert dup.status_code == 409
    assert dup.json()["error"]["code"] == "ANALYSIS_ALREADY_SAVED"


def test_create_goods_allows_failed_job_and_blocks_expired_410(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    monkeypatch.setattr(analyses_api, "enqueue_analysis_task", lambda _jid: None)
    headers = _auth_header(client, "g_user2")

    # 1) FAILED 작업에서도 만료 전이면 수동 입력 저장 허용
    res1 = client.post(
        "/api/v1/analyses",
        headers={**headers, "Idempotency-Key": "f-save"},
        files={"image": ("f.webp", _img_bytes(), "image/webp")},
    )
    failed_job_id = UUID(res1.json()["job_id"])

    class PermFail(AIAnalyzer):
        def analyze(self, image_bytes: bytes, mime_type: str) -> AIAnalyzerResult:
            raise AIAnalyzerError("INVALID_IMAGE", "실패", retryable=False)

    assert run_analysis_job(failed_job_id, session_factory=TestingSessionLocal, analyzer=PermFail()) == "failed"

    manual_save = client.post(
        "/api/v1/goods",
        headers=headers,
        json={
            "analysis_job_id": str(failed_job_id),
            "name": "수동 입력 마그넷",
            "category": "MAGNET",
            "features": ["금속"],
            "tags": ["수동"],
        },
    )
    assert manual_save.status_code == 201

    # 2) expires_at이 경과한 작업은 배치 실행 전이라도 410 Gone 차단
    expired_job_id = _create_succeeded_job(client, headers, monkeypatch, "exp-save")
    with TestingSessionLocal() as db:
        db.execute(
            update(AnalysisJob)
            .where(AnalysisJob.id == expired_job_id)
            .values(expires_at=datetime.now(timezone.utc) - timedelta(seconds=5))
        )
        db.commit()

    exp_res = client.post(
        "/api/v1/goods",
        headers=headers,
        json={
            "analysis_job_id": str(expired_job_id),
            "name": "만료 굿즈",
            "category": "OMAMORI",
            "features": [],
            "tags": [],
        },
    )
    assert exp_res.status_code == 410
    assert exp_res.json()["error"]["code"] == "ANALYSIS_EXPIRED"


def test_list_filter_tags_update_and_ownership(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    headers_a = _auth_header(client, "g_owner_a")
    headers_b = _auth_header(client, "g_owner_b")

    j1 = _create_succeeded_job(client, headers_a, monkeypatch, "list-1")
    j2 = _create_succeeded_job(client, headers_a, monkeypatch, "list-2")

    g1 = client.post(
        "/api/v1/goods",
        headers=headers_a,
        json={
            "analysis_job_id": str(j1),
            "name": "교토 오마모리",
            "category": "OMAMORI",
            "features": ["빨간색"],
            "tags": ["교토", "신사"],
        },
    ).json()
    g2 = client.post(
        "/api/v1/goods",
        headers=headers_a,
        json={
            "analysis_job_id": str(j2),
            "name": "도쿄 타워 마그넷",
            "category": "MAGNET",
            "features": ["금속"],
            "tags": ["도쿄", "신사"],
        },
    ).json()

    # 전체 조회 (최신순: g2 → g1)
    all_res = client.get("/api/v1/goods", headers=headers_a).json()
    assert [i["id"] for i in all_res["items"]] == [g2["id"], g1["id"]]
    assert all_res["pagination"]["total"] == 2

    # 종류 필터
    cat_res = client.get("/api/v1/goods", params={"category": "OMAMORI"}, headers=headers_a).json()
    assert [i["id"] for i in cat_res["items"]] == [g1["id"]]

    # 태그 필터 + 이름 검색
    tag_res = client.get("/api/v1/goods", params={"tag": "신사", "q": "도쿄"}, headers=headers_a).json()
    assert [i["id"] for i in tag_res["items"]] == [g2["id"]]

    # GET /tags (count > 0)
    tags_res = client.get("/api/v1/tags", headers=headers_a).json()["items"]
    tag_counts = {t["name"]: t["count"] for t in tags_res}
    assert tag_counts == {"신사": 2, "교토": 1, "도쿄": 1}

    # PATCH 수정 + 태그 교체 시 미사용 태그는 GET /tags에서 제외
    patched = client.patch(
        f"/api/v1/goods/{g1['id']}",
        headers=headers_a,
        json={"name": "교토 기요미즈데라 오마모리", "tags": ["기요미즈"]},
    )
    assert patched.status_code == 200
    assert patched.json()["name"] == "교토 기요미즈데라 오마모리"
    assert patched.json()["tags"] == ["기요미즈"]

    tags_after = {t["name"]: t["count"] for t in client.get("/api/v1/tags", headers=headers_a).json()["items"]}
    assert "교토" not in tags_after
    assert tags_after["기요미즈"] == 1

    # 타인 소유 접근 404
    assert client.get(f"/api/v1/goods/{g1['id']}", headers=headers_b).status_code == 404
    assert client.patch(f"/api/v1/goods/{g1['id']}", headers=headers_b, json={"name": "hack"}).status_code == 404
    assert client.delete(f"/api/v1/goods/{g1['id']}", headers=headers_b).status_code == 404


def test_delete_goods_transitions_expiring_to_expired_and_survives_s3_error(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    headers = _auth_header(client, "g_del")
    storage = get_storage_client()
    assert isinstance(storage, FakeStorageClient)

    # 1) 정상 삭제 → S3 삭제 + 연결 작업 EXPIRED 마감
    j1 = _create_succeeded_job(client, headers, monkeypatch, "del-ok")
    g1 = client.post(
        "/api/v1/goods",
        headers=headers,
        json={"analysis_job_id": str(j1), "name": "삭제할 굿즈", "category": "KEYRING", "tags": ["삭제"]},
    ).json()

    with TestingSessionLocal() as db:
        job1_key = db.scalar(select(AnalysisJob.image_key).where(AnalysisJob.id == j1))
        assert job1_key is not None and storage.exists(job1_key)

    del_res = client.delete(f"/api/v1/goods/{g1['id']}", headers=headers)
    assert del_res.status_code == 204
    assert not storage.exists(job1_key)

    with TestingSessionLocal() as db:
        job1_status = db.scalar(select(AnalysisJob.status).where(AnalysisJob.id == j1))
        assert job1_status == AnalysisJobStatus.EXPIRED.value

    # 2) S3 삭제 실패 시 → DB 굿즈는 삭제되고 연결 작업은 EXPIRING 유지 (배치 재시도 대상)
    j2 = _create_succeeded_job(client, headers, monkeypatch, "del-s3-fail")
    g2 = client.post(
        "/api/v1/goods",
        headers=headers,
        json={"analysis_job_id": str(j2), "name": "S3실패 굿즈", "category": "BADGE", "tags": []},
    ).json()

    def failing_delete(_key: str) -> None:
        raise RuntimeError("S3 transient failure")

    monkeypatch.setattr(storage, "delete_object", failing_delete)
    del_res2 = client.delete(f"/api/v1/goods/{g2['id']}", headers=headers)
    assert del_res2.status_code == 204

    assert client.get(f"/api/v1/goods/{g2['id']}", headers=headers).status_code == 404
    with TestingSessionLocal() as db:
        job2_status = db.scalar(select(AnalysisJob.status).where(AnalysisJob.id == j2))
        assert job2_status == AnalysisJobStatus.EXPIRING.value


def test_list_goods_search_matches_name_memo_and_tags(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    headers = _auth_header(client, "g_search")
    j1 = _create_succeeded_job(client, headers, monkeypatch, "search-1")
    g1 = client.post(
        "/api/v1/goods",
        headers=headers,
        json={
            "analysis_job_id": str(j1),
            "name": "후시미 이나리 여우 키링",
            "category": "KEYRING",
            "tags": ["교토여행", "여우"],
            "memo": "새벽 참배 기념품 가게에서 구매",
        },
    ).json()

    # 이름 매칭
    by_name = client.get("/api/v1/goods?q=이나리", headers=headers).json()
    assert [it["id"] for it in by_name["items"]] == [g1["id"]]

    # 메모 매칭
    by_memo = client.get("/api/v1/goods?q=참배", headers=headers).json()
    assert [it["id"] for it in by_memo["items"]] == [g1["id"]]

    # 태그 매칭
    by_tag = client.get("/api/v1/goods?q=교토여행", headers=headers).json()
    assert [it["id"] for it in by_tag["items"]] == [g1["id"]]

    # 미일치
    by_miss = client.get("/api/v1/goods?q=도쿄타워", headers=headers).json()
    assert by_miss["items"] == []

    # ILIKE 와일드카드 문자(%, _) 이스케이프 검증
    by_wildcard = client.get("/api/v1/goods?q=%25", headers=headers).json()
    assert by_wildcard["items"] == []


def test_list_goods_sort_options(client: TestClient, monkeypatch: MonkeyPatch) -> None:
    headers = _auth_header(client, "g_sort")
    j1 = _create_succeeded_job(client, headers, monkeypatch, "sort-1")
    j2 = _create_succeeded_job(client, headers, monkeypatch, "sort-2")
    j3 = _create_succeeded_job(client, headers, monkeypatch, "sort-3")

    g1 = client.post(
        "/api/v1/goods",
        headers=headers,
        json={"analysis_job_id": str(j1), "name": "다람쥐 키링", "category": "KEYRING", "tags": []},
    ).json()
    g2 = client.post(
        "/api/v1/goods",
        headers=headers,
        json={"analysis_job_id": str(j2), "name": "가을 마그넷", "category": "MAGNET", "tags": []},
    ).json()
    g3 = client.post(
        "/api/v1/goods",
        headers=headers,
        json={"analysis_job_id": str(j3), "name": "나비 배지", "category": "BADGE", "tags": []},
    ).json()

    latest = client.get("/api/v1/goods?sort=latest", headers=headers).json()["items"]
    assert [it["id"] for it in latest] == [g3["id"], g2["id"], g1["id"]]

    oldest = client.get("/api/v1/goods?sort=oldest", headers=headers).json()["items"]
    assert [it["id"] for it in oldest] == [g1["id"], g2["id"], g3["id"]]

    by_name = client.get("/api/v1/goods?sort=name", headers=headers).json()["items"]
    assert [it["name"] for it in by_name] == ["가을 마그넷", "나비 배지", "다람쥐 키링"]


def test_goods_memory_fields_and_favorite_filter(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    headers = _auth_header(client, "g_mem")
    j1 = _create_succeeded_job(client, headers, monkeypatch, "mem-1")
    j2 = _create_succeeded_job(client, headers, monkeypatch, "mem-2")

    g1 = client.post(
        "/api/v1/goods",
        headers=headers,
        json={
            "analysis_job_id": str(j1),
            "name": "기요미즈데라 오마모리",
            "category": "OMAMORI",
            "tags": ["교토"],
            "acquired_date": "2026-10-15",
            "acquired_place": "  교토 기요미즈데라  ",
            "is_favorite": True,
        },
    )
    assert g1.status_code == 201
    g1_body = g1.json()
    assert g1_body["acquired_date"] == "2026-10-15"
    assert g1_body["acquired_place"] == "교토 기요미즈데라"
    assert g1_body["is_favorite"] is True

    g2 = client.post(
        "/api/v1/goods",
        headers=headers,
        json={
            "analysis_job_id": str(j2),
            "name": "도쿄타워 마그넷",
            "category": "MAGNET",
            "tags": [],
        },
    ).json()
    assert g2["is_favorite"] is False

    # 즐겨찾기 필터
    favs = client.get("/api/v1/goods?favorite=true", headers=headers).json()["items"]
    assert [it["id"] for it in favs] == [g1_body["id"]]

    # 획득 장소 통합 검색
    by_place = client.get("/api/v1/goods?q=기요미즈데라", headers=headers).json()["items"]
    assert [it["id"] for it in by_place] == [g1_body["id"]]

    # PATCH로 즐겨찾기 토글 + 날짜/장소 초기화
    patched = client.patch(
        f"/api/v1/goods/{g1_body['id']}",
        headers=headers,
        json={"is_favorite": False, "acquired_date": None, "acquired_place": ""},
    )
    assert patched.status_code == 200
    assert patched.json()["is_favorite"] is False
    assert patched.json()["acquired_date"] is None
    assert patched.json()["acquired_place"] is None

    favs_after = client.get("/api/v1/goods?favorite=true", headers=headers).json()["items"]
    assert favs_after == []


def test_duplicate_image_sha256_detection(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    import hashlib

    headers = _auth_header(client, "g_dup")
    img_data = _img_bytes()
    img_hash = hashlib.sha256(img_data).hexdigest()

    # 저장 전에는 중복 없음
    before = client.post("/api/v1/analyses/check-duplicate", headers=headers, json={"sha256": img_hash})
    assert before.status_code == 200
    assert before.json() == {"exists": False, "goods": None}

    # 업로드 → 분석 → 굿즈 저장
    j1 = _create_succeeded_job(client, headers, monkeypatch, "dup-1")
    created = client.post(
        "/api/v1/goods",
        headers=headers,
        json={"analysis_job_id": str(j1), "name": "중복감지 키링", "category": "KEYRING", "tags": []},
    )
    assert created.status_code == 201

    # 동일 이미지 해시 재조회 시 기존 굿즈 반환
    after = client.post("/api/v1/analyses/check-duplicate", headers=headers, json={"sha256": img_hash})
    assert after.status_code == 200
    body = after.json()
    assert body["exists"] is True
    assert body["goods"]["id"] == created.json()["id"]
    assert body["goods"]["name"] == "중복감지 키링"


def test_replace_goods_image_updates_storage_and_syncs_job_key(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    headers = _auth_header(client, "g_rep_img")
    storage = get_storage_client()
    assert isinstance(storage, FakeStorageClient)

    j1 = _create_succeeded_job(client, headers, monkeypatch, "rep-img-1")
    created = client.post(
        "/api/v1/goods",
        headers=headers,
        json={"analysis_job_id": str(j1), "name": "사진교체 키링", "category": "KEYRING", "tags": []},
    ).json()

    with TestingSessionLocal() as db:
        old_key = db.scalar(select(AnalysisJob.image_key).where(AnalysisJob.id == j1))
        assert old_key is not None and storage.exists(old_key)

    new_buf = BytesIO()
    Image.new("RGB", (300, 300), color=(40, 180, 120)).save(new_buf, format="WEBP")
    replaced = client.post(
        f"/api/v1/goods/{created['id']}/image",
        headers=headers,
        files={"image": ("new.webp", new_buf.getvalue(), "image/webp")},
    )
    assert replaced.status_code == 200
    assert replaced.json()["image_url"] != created["image_url"]

    with TestingSessionLocal() as db:
        synced_key = db.scalar(select(AnalysisJob.image_key).where(AnalysisJob.id == j1))
        assert synced_key is not None and synced_key != old_key
        assert storage.exists(synced_key)
        assert not storage.exists(old_key)


def test_create_goods_with_crop_rect_crops_image_and_cleans_up_original(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    headers = _auth_header(client, "g_crop_save")
    storage = get_storage_client()
    assert isinstance(storage, FakeStorageClient)

    j1 = _create_succeeded_job(client, headers, monkeypatch, "crop-save-1")
    detail = client.get(f"/api/v1/analyses/{j1}", headers=headers)
    assert detail.status_code == 200
    suggested_crop = detail.json()["suggestion"]["suggested_crop"]
    assert suggested_crop is not None
    assert 0.0 <= suggested_crop["x"] < 1.0
    assert 0.12 <= suggested_crop["width"] <= 1.0

    with TestingSessionLocal() as db:
        old_key = db.scalar(select(AnalysisJob.image_key).where(AnalysisJob.id == j1))
        assert old_key is not None and storage.exists(old_key)

    created = client.post(
        "/api/v1/goods",
        headers=headers,
        json={
            "analysis_job_id": str(j1),
            "name": "AI 자동크롭 키링",
            "category": "KEYRING",
            "tags": ["키링"],
            "crop_rect": {"x": 0.2, "y": 0.2, "width": 0.5, "height": 0.5},
        },
    )
    assert created.status_code == 201

    with TestingSessionLocal() as db:
        new_key = db.scalar(select(AnalysisJob.image_key).where(AnalysisJob.id == j1))
        assert new_key is not None and new_key != old_key
        assert storage.exists(new_key)
        assert not storage.exists(old_key)
        cropped_bytes = storage.download_bytes(new_key)
        with Image.open(BytesIO(cropped_bytes)) as cropped_img:
            assert cropped_img.size == (100, 100)

