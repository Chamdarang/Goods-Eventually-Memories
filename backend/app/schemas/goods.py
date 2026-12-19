from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator

from app.models.enums import GoodsCategory

_VALID_GOODS_CATEGORIES = frozenset(c.value for c in GoodsCategory)


class CropRectInput(BaseModel):
    x: float = Field(ge=0.0, lt=1.0)
    y: float = Field(ge=0.0, lt=1.0)
    width: float = Field(gt=0.0, le=1.0)
    height: float = Field(gt=0.0, le=1.0)

    @model_validator(mode="after")
    def validate_bounds(self) -> "CropRectInput":
        if self.x + self.width > 1.005 or self.y + self.height > 1.005:
            raise ValueError("크롭 영역이 이미지 범위를 벗어났습니다.")
        return self


class GoodsCreateRequest(BaseModel):
    analysis_job_id: UUID
    name: str = Field(min_length=1, max_length=100)
    category: str = Field(min_length=1, max_length=30)
    features: list[str] = Field(default_factory=list, max_length=20)
    tags: list[str] = Field(default_factory=list)
    memo: str | None = Field(default=None, max_length=2000)
    acquired_date: date | None = None
    acquired_place: str | None = Field(default=None, max_length=200)
    is_favorite: bool = False
    crop_rect: CropRectInput | None = None

    @field_validator("acquired_place")
    @classmethod
    def clean_acquired_place(cls, v: str | None) -> str | None:
        if v is None:
            return None
        trimmed = v.strip()
        return trimmed or None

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
    acquired_date: date | None = None
    acquired_place: str | None = Field(default=None, max_length=200)
    is_favorite: bool | None = None

    @field_validator("acquired_place")
    @classmethod
    def clean_update_acquired_place(cls, v: str | None) -> str | None:
        if v is None:
            return None
        trimmed = v.strip()
        return trimmed or None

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
    acquired_date: date | None = None
    acquired_place: str | None = None
    is_favorite: bool = False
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
    acquired_date: date | None = None
    acquired_place: str | None = None
    is_favorite: bool = False
    created_at: datetime
    updated_at: datetime


class TagItem(BaseModel):
    id: int
    name: str
    count: int


class TagListResponse(BaseModel):
    items: list[TagItem]
