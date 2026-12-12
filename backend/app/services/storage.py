import hashlib
import hmac
import time
from abc import ABC, abstractmethod
from pathlib import Path
from threading import Lock
from typing import Any
from urllib.parse import quote

import boto3
from botocore.config import Config as BotocoreConfig
from botocore.exceptions import ClientError

from app.core.config import BACKEND_DIR, settings

_S3_NOT_FOUND_CODES = frozenset({"NoSuchKey", "404", "NotFound"})


def sign_local_storage_url(key: str, exp: int) -> str:
    msg = f"{key}:{exp}".encode("utf-8")
    return hmac.new(settings.jwt_secret_key.encode("utf-8"), msg, hashlib.sha256).hexdigest()


def verify_local_storage_signature(key: str, exp: int, sig: str) -> bool:
    if exp < int(time.time()):
        return False
    expected = sign_local_storage_url(key, exp)
    return hmac.compare_digest(expected, sig)


class StorageClient(ABC):
    @abstractmethod
    def upload_bytes(self, key: str, data: bytes, content_type: str) -> None:
        raise NotImplementedError

    @abstractmethod
    def download_bytes(self, key: str) -> bytes:
        raise NotImplementedError

    @abstractmethod
    def delete_object(self, key: str) -> None:
        raise NotImplementedError

    @abstractmethod
    def generate_presigned_get_url(self, key: str, expires_in: int | None = None) -> str:
        raise NotImplementedError


class FakeStorageClient(StorageClient):
    """테스트 및 로컬 S3 미연동 환경용 인메모리 스토리지."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._objects: dict[str, tuple[bytes, str]] = {}

    def upload_bytes(self, key: str, data: bytes, content_type: str) -> None:
        with self._lock:
            self._objects[key] = (bytes(data), content_type)

    def download_bytes(self, key: str) -> bytes:
        with self._lock:
            if key not in self._objects:
                raise FileNotFoundError(f"Storage object not found: {key}")
            return self._objects[key][0]

    def delete_object(self, key: str) -> None:
        with self._lock:
            self._objects.pop(key, None)

    def generate_presigned_get_url(self, key: str, expires_in: int | None = None) -> str:
        ttl = expires_in or settings.presigned_url_expire_seconds
        return f"https://fake-storage.local/{key}?expires={ttl}"

    def clear(self) -> None:
        with self._lock:
            self._objects.clear()

    def exists(self, key: str) -> bool:
        with self._lock:
            return key in self._objects


class S3StorageClient(StorageClient):
    def __init__(self) -> None:
        client_kwargs: dict[str, Any] = {
            "region_name": settings.aws_region,
            "config": BotocoreConfig(
                connect_timeout=5,
                read_timeout=15,
                retries={"max_attempts": 2, "mode": "standard"},
            ),
        }
        if settings.aws_access_key_id and settings.aws_secret_access_key:
            client_kwargs["aws_access_key_id"] = settings.aws_access_key_id
            client_kwargs["aws_secret_access_key"] = settings.aws_secret_access_key
        self._bucket = settings.aws_s3_bucket
        self._client = boto3.client("s3", **client_kwargs)

    def upload_bytes(self, key: str, data: bytes, content_type: str) -> None:
        self._client.put_object(
            Bucket=self._bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
        )

    def download_bytes(self, key: str) -> bytes:
        try:
            res = self._client.get_object(Bucket=self._bucket, Key=key)
            return res["Body"].read()
        except ClientError as exc:
            err_code = str(exc.response.get("Error", {}).get("Code", ""))
            if err_code in _S3_NOT_FOUND_CODES:
                raise FileNotFoundError(f"S3 object not found: {key}") from exc
            raise

    def delete_object(self, key: str) -> None:
        self._client.delete_object(Bucket=self._bucket, Key=key)

    def generate_presigned_get_url(self, key: str, expires_in: int | None = None) -> str:
        ttl = expires_in or settings.presigned_url_expire_seconds
        return self._client.generate_presigned_url(
            "get_object",
            Params={"Bucket": self._bucket, "Key": key},
            ExpiresIn=ttl,
        )


class LocalStorageClient(StorageClient):
    """로컬 개발 시 API 서버와 Celery 워커가 파일을 공유하고 브라우저에서 이미지를 볼 수 있게 하는 디스크 스토리지."""

    def __init__(self, base_dir: Path | None = None) -> None:
        self._base_dir = (base_dir or (BACKEND_DIR / ".local_storage")).resolve()
        self._base_dir.mkdir(parents=True, exist_ok=True)

    def _resolve(self, key: str) -> Path:
        target = (self._base_dir / key).resolve()
        if not target.is_relative_to(self._base_dir):
            raise ValueError("Invalid storage key")
        return target

    def upload_bytes(self, key: str, data: bytes, content_type: str) -> None:
        _ = content_type
        target = self._resolve(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    def download_bytes(self, key: str) -> bytes:
        target = self._resolve(key)
        if not target.is_file():
            raise FileNotFoundError(f"Local storage object not found: {key}")
        return target.read_bytes()

    def delete_object(self, key: str) -> None:
        target = self._resolve(key)
        if target.is_file():
            target.unlink(missing_ok=True)

    def generate_presigned_get_url(self, key: str, expires_in: int | None = None) -> str:
        ttl = expires_in or settings.presigned_url_expire_seconds
        exp = int(time.time()) + ttl
        sig = sign_local_storage_url(key, exp)
        encoded_key = quote(key, safe="/")
        return f"/api/v1/local-storage/{encoded_key}?exp={exp}&sig={sig}"


_fake_storage_singleton = FakeStorageClient()
_local_storage_singleton: LocalStorageClient | None = None
_s3_storage_singleton: S3StorageClient | None = None


def get_storage_client() -> StorageClient:
    global _local_storage_singleton, _s3_storage_singleton
    backend = settings.storage_backend.lower()
    if backend == "s3":
        if _s3_storage_singleton is None:
            _s3_storage_singleton = S3StorageClient()
        return _s3_storage_singleton
    if backend == "local":
        if _local_storage_singleton is None:
            _local_storage_singleton = LocalStorageClient()
        return _local_storage_singleton
    return _fake_storage_singleton
