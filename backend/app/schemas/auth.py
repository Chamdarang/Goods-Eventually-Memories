import re
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

_USERNAME_RE = re.compile(r"^[a-zA-Z0-9_-]{3,50}$")


class SignupRequest(BaseModel):
    username: str = Field(min_length=3, max_length=50)
    password: str = Field(min_length=8, max_length=128)
    nickname: str | None = Field(default=None, max_length=50)

    @field_validator("username")
    @classmethod
    def validate_username(cls, v: str) -> str:
        trimmed = v.strip()
        if not _USERNAME_RE.match(trimmed):
            raise ValueError("아이디는 3~50자의 영문, 숫자, 밑줄(_), 하이픈(-)만 사용할 수 있습니다.")
        return trimmed

    @field_validator("nickname")
    @classmethod
    def normalize_nickname(cls, v: str | None) -> str | None:
        if v is None:
            return None
        trimmed = v.strip()
        return trimmed or None


class SignupResponse(BaseModel):
    id: UUID
    username: str
    nickname: str | None
    created_at: datetime


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=50)
    password: str = Field(min_length=1, max_length=128)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int


class QuotaResponse(BaseModel):
    daily_limit: int
    daily_used: int
    daily_remaining: int


class UserMeResponse(BaseModel):
    id: UUID
    username: str
    nickname: str | None
    quota: QuotaResponse | None


class UpdateProfileRequest(BaseModel):
    nickname: str | None = Field(default=None, max_length=50)

    @field_validator("nickname")
    @classmethod
    def normalize_nickname(cls, v: str | None) -> str | None:
        if v is None:
            return None
        trimmed = v.strip()
        return trimmed or None


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


class DeleteAccountRequest(BaseModel):
    password: str = Field(min_length=1, max_length=128)
