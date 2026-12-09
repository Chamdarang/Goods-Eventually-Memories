from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
ROOT_DIR = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ROOT_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    app_name: str = "GEM"
    cors_origins: str = "http://localhost:5173"
    cookie_secure: bool = False

    database_url: str = "postgresql+psycopg://gem:gem_dev_password@localhost:5433/gem"
    test_database_url: str = "postgresql+psycopg://gem:gem_dev_password@localhost:5433/gem_test"

    redis_url: str = "redis://localhost:6379/0"
    celery_broker_url: str = "redis://localhost:6379/1"
    celery_result_backend: str = "redis://localhost:6379/2"

    jwt_secret_key: str = "change-me-in-local-env-with-at-least-32-bytes"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 7

    minute_analysis_limit: int = 5
    daily_analysis_limit: int = 50
    login_rate_limit_per_minute: int = 10

    max_image_size_bytes: int = 2 * 1024 * 1024
    max_image_dimension: int = 2048

    storage_backend: str = "fake"
    aws_region: str = "ap-northeast-2"
    aws_s3_bucket: str = ""
    aws_access_key_id: str = ""
    aws_secret_access_key: str = ""
    presigned_url_expire_seconds: int = 3600

    ai_provider: str = "mock"
    ai_api_key: str = ""
    ai_model_name: str = "mock-multimodal-v1"

    internal_api_key: str = ""

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    def validate_runtime_safety(self) -> None:
        if self.app_env.lower() == "production":
            if (
                not self.jwt_secret_key
                or self.jwt_secret_key.startswith("change-me")
                or len(self.jwt_secret_key) < 32
            ):
                raise RuntimeError("Production 환경에서는 32바이트 이상의 안전한 JWT_SECRET_KEY가 필요합니다.")
            if not self.cookie_secure:
                raise RuntimeError("Production 환경에서는 COOKIE_SECURE=true가 필수입니다.")
            if self.storage_backend.lower() != "s3":
                raise RuntimeError("Production 환경에서는 STORAGE_BACKEND=s3가 필수입니다.")


settings = Settings()
settings.validate_runtime_safety()
