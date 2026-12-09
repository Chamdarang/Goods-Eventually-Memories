from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from app.models.enums import GoodsCategory

_VALID_GOODS_CATEGORIES = frozenset(c.value for c in GoodsCategory)


class GoodsCreateRequest(BaseModel):
    analysis_job_id: UUID
    name: str = Field(min_length=1, max_length=100)
    category: str = Field(min_length=1, max_length=30)
    features: list[str] = Field(default_factory=list, max_length=20)
    tags: list[str] = Field(default_factory=list)
    memo: str | None = Field(default=None, max_length=2000)

    @field_validator("name")
    @classmethod
    def strip_name(cls, v: str) -> str:
        trimmed = v.strip()
        if not trimmed:
            raise ValueError("굿즈 이름은 비어 있을 수 없습니다.")
        return trimmed

    @field_validator("features")
    @classmethod
    def clean_features(cls, v: list[str]) -> list[str]:
        return [item.strip()[:120] for item in v if item.strip()]


class GoodsUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    category: str | None = Field(default=None, min_length=1, max_length=30)
    features: list[str] | None = Field(default=None, max_length=20)
    tags: list[str] | None = None
    memo: str | None = Field(default=None, max_length=2000)

    @field_validator("name")
    @classmethod
    def strip_name(cls, v: str | None) -> str | None:
        if v is None:
            return None
        trimmed = v.strip()
        if not trimmed:
            raise ValueError("굿즈 이름은 비어 있을 수 없습니다.")
        return trimmed

    @field_validator("features")
    @classmethod
    def clean_features(cls, v: list[str] | None) -> list[str] | None:
        if v is None:
            return None
        return [item.strip()[:120] for item in v if item.strip()]


def is_valid_goods_category(category: str) -> bool:
    return category in _VALID_GOODS_CATEGORIES


class GoodsListItem(BaseModel):
    id: UUID
    name: str
    category: GoodsCategory
    image_url: str
    tags: list[str]
    created_at: datetime


class PaginationMeta(BaseModel):
    page: int
    size: int
    total: int
    has_next: bool


class GoodsListResponse(BaseModel):
    items: list[GoodsListItem]
    pagination: PaginationMeta


class GoodsDetailResponse(BaseModel):
    id: UUID
    analysis_job_id: UUID | None
    name: str
    category: GoodsCategory
    image_url: str
    features: list[str]
    tags: list[str]
    memo: str | None
    created_at: datetime
    updated_at: datetime


class TagItem(BaseModel):
    id: int
    name: str
    count: int


class TagListResponse(BaseModel):
    items: list[TagItem]
