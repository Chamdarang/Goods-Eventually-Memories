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
    db_pool_size: int = 5
    db_max_overflow: int = 5
    db_pool_timeout: int = 10
    db_pool_recycle: int = 1800

    redis_url: str = "redis://localhost:6379/0"
    celery_broker_url: str = "redis://localhost:6379/1"
    celery_result_backend: str = "redis://localhost:6379/2"

    jwt_secret_key: str = "change-me-in-local-env-with-at-least-32-bytes"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 7

    minute_analysis_limit: int = 20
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

    google_vision_enabled: bool = False
    google_vision_api_key: str = ""
    google_vision_monthly_limit: int = 950

    openai_web_search_enabled: bool = False
    openai_web_search_monthly_limit: int = 200

    internal_api_key: str = ""

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    def validate_runtime_safety(self) -> None:
        env = self.app_env.strip().lower()
        allowed_envs = {"development", "test", "staging", "production"}
        if env not in allowed_envs:
            raise RuntimeError(
                f"허용되지 않은 APP_ENV 값입니다: {self.app_env!r} (허용: {', '.join(sorted(allowed_envs))})"
            )

        storage_backend = self.storage_backend.strip().lower()
        allowed_storages = {"fake", "local", "s3"}
        if storage_backend not in allowed_storages:
            raise RuntimeError(
                f"허용되지 않은 STORAGE_BACKEND 값입니다: {self.storage_backend!r}"
            )

        ai_provider = self.ai_provider.strip().lower()
        allowed_providers = {"mock", "openai", "gemini"}
        if ai_provider not in allowed_providers:
            raise RuntimeError(
                f"허용되지 않은 AI_PROVIDER 값입니다: {self.ai_provider!r}"
            )

        if self.google_vision_monthly_limit < 0:
            raise RuntimeError("GOOGLE_VISION_MONTHLY_LIMIT는 0 이상이어야 합니다.")
        if self.openai_web_search_monthly_limit < 0:
            raise RuntimeError("OPENAI_WEB_SEARCH_MONTHLY_LIMIT는 0 이상이어야 합니다.")

        if env == "production":
            if (
                not self.jwt_secret_key
                or self.jwt_secret_key.startswith("change-me")
                or len(self.jwt_secret_key) < 32
            ):
                raise RuntimeError("Production 환경에서는 32바이트 이상의 안전한 JWT_SECRET_KEY가 필요합니다.")
            if not self.cookie_secure:
                raise RuntimeError("Production 환경에서는 COOKIE_SECURE=true가 필수입니다.")
            if storage_backend != "s3":
                raise RuntimeError("Production 환경에서는 STORAGE_BACKEND=s3가 필수입니다.")
            if not self.aws_s3_bucket.strip():
                raise RuntimeError("Production 환경에서는 AWS_S3_BUCKET 설정이 필수입니다.")
            if ai_provider == "mock":
                raise RuntimeError("Production 환경에서는 AI_PROVIDER=mock을 사용할 수 없습니다.")
            if not self.ai_api_key.strip() or not self.ai_model_name.strip():
                raise RuntimeError("Production 환경에서는 AI_API_KEY와 AI_MODEL_NAME이 필수입니다.")


settings = Settings()
settings.validate_runtime_safety()
