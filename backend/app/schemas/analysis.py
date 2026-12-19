from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator

from app.models.enums import AICategory

RETRYABLE_ERROR_CODES = frozenset(
    {
        "AI_TIMEOUT",
        "AI_RATE_LIMIT",
        "AI_UPSTREAM_ERROR",
        "WORKER_TIMEOUT",
        "QUEUE_UNAVAILABLE",
    }
)


def is_error_retryable(error_code: str | None) -> bool:
    return bool(error_code and error_code in RETRYABLE_ERROR_CODES)


class AIFeatures(BaseModel):
    colors: list[str] = Field(default_factory=list, max_length=3)
    materials: list[str] = Field(default_factory=list, max_length=3)
    motif: str = Field(default="", max_length=120)
    visible_text: list[str] = Field(default_factory=list, max_length=5)


class AIAnalysisOutput(BaseModel):
    category: AICategory
    category_candidates: list[AICategory] = Field(default_factory=list, max_length=2)
    suggested_name: str = Field(min_length=1, max_length=50)
    suggested_place: str | None = Field(default=None, max_length=200)
    subject_bbox: list[int] | None = None
    features: AIFeatures = Field(default_factory=AIFeatures)
    suggested_tags: list[str] = Field(default_factory=list, max_length=5)
    confidence: Literal["HIGH", "MEDIUM", "LOW"]
    needs_review: bool
    review_reason: str | None = None

    @field_validator("suggested_place", mode="before")
    @classmethod
    def normalize_suggested_place(cls, value: Any) -> str | None:
        if value is None or not isinstance(value, str):
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        return cleaned[:200].rstrip()

    @field_validator("subject_bbox", mode="before")
    @classmethod
    def normalize_subject_bbox(cls, value: Any) -> list[int] | None:
        if not isinstance(value, list) or len(value) != 4:
            return None
        try:
            coords = [max(0, min(1000, int(round(float(v))))) for v in value]
        except (TypeError, ValueError):
            return None
        x1, y1, x2, y2 = coords
        if x2 - x1 < 80 or y2 - y1 < 80:
            return None
        return [x1, y1, x2, y2]

    @model_validator(mode="after")
    def enforce_review_rules(self) -> "AIAnalysisOutput":
        if self.category == AICategory.NEEDS_REVIEW or self.confidence == "LOW":
            self.needs_review = True
        if self.needs_review and not (self.review_reason and self.review_reason.strip()):
            self.review_reason = "종류 또는 외형 정보를 사용자가 한 번 더 확인해 주세요."
        return self


class SuggestedCropRect(BaseModel):
    x: float = Field(ge=0.0, lt=1.0)
    y: float = Field(ge=0.0, lt=1.0)
    width: float = Field(gt=0.0, le=1.0)
    height: float = Field(gt=0.0, le=1.0)


class AnalysisSuggestion(BaseModel):
    name: str
    category: AICategory
    category_candidates: list[AICategory]
    features: list[str]
    tags: list[str]
    acquired_place: str | None = None
    suggested_crop: SuggestedCropRect | None = None
    needs_review: bool
    review_reason: str | None = None


def to_suggestion(result_json: dict[str, Any]) -> AnalysisSuggestion:
    parsed = AIAnalysisOutput.model_validate(result_json)
    feature_items: list[str] = []
    if parsed.features.colors:
        feature_items.append("·".join(c.strip() for c in parsed.features.colors if c.strip()))
    if parsed.features.materials:
        feature_items.append(", ".join(m.strip() for m in parsed.features.materials if m.strip()))
    if parsed.features.motif.strip():
        feature_items.append(parsed.features.motif.strip())
    if parsed.features.visible_text:
        visible = ", ".join(t.strip() for t in parsed.features.visible_text if t.strip())
        if visible:
            feature_items.append(f"문구: {visible}")

    tags: list[str] = []
    seen: set[str] = set()
    for raw_tag in parsed.suggested_tags:
        cleaned = raw_tag.strip()[:40]
        if cleaned and cleaned.lower() not in seen:
            seen.add(cleaned.lower())
            tags.append(cleaned)

    acquired_place = (
        parsed.suggested_place.strip()[:200]
        if parsed.suggested_place and parsed.suggested_place.strip()
        else None
    )

    suggested_crop: SuggestedCropRect | None = None
    if parsed.subject_bbox is not None:
        x1, y1, x2, y2 = parsed.subject_bbox
        raw_w = (x2 - x1) / 1000.0
        raw_h = (y2 - y1) / 1000.0
        pad_x = max(0.03, raw_w * 0.08)
        pad_y = max(0.03, raw_h * 0.08)
        left = max(0.0, x1 / 1000.0 - pad_x)
        top = max(0.0, y1 / 1000.0 - pad_y)
        right = min(1.0, x2 / 1000.0 + pad_x)
        bottom = min(1.0, y2 / 1000.0 + pad_y)
        crop_w = right - left
        crop_h = bottom - top
        # 이미 프레임의 92% 이상을 차지하고 있으면 크롭 제안 생략
        if crop_w >= 0.12 and crop_h >= 0.12 and (crop_w * crop_h) < 0.92:
            suggested_crop = SuggestedCropRect(
                x=round(left, 4),
                y=round(top, 4),
                width=round(crop_w, 4),
                height=round(crop_h, 4),
            )

    return AnalysisSuggestion(
        name=parsed.suggested_name.strip(),
        category=parsed.category,
        category_candidates=parsed.category_candidates,
        features=[item for item in feature_items if item],
        tags=tags,
        acquired_place=acquired_place,
        suggested_crop=suggested_crop,
        needs_review=parsed.needs_review,
        review_reason=parsed.review_reason,
    )


class AnalysisErrorResponse(BaseModel):
    code: str
    message: str
    retryable: bool


class AnalysisCreateResponse(BaseModel):
    job_id: UUID
    status: str
    image_url: str
    created_at: datetime


class AnalysisDetailResponse(BaseModel):
    job_id: UUID
    status: str
    image_url: str | None
    suggestion: AnalysisSuggestion | None = None
    error: AnalysisErrorResponse | None = None
    goods_item_id: UUID | None = None
    completed_at: datetime | None = None
    expires_at: datetime | None = None
    created_at: datetime


class AnalysisPendingItem(BaseModel):
    job_id: UUID
    status: str
    image_url: str
    created_at: datetime
    expires_at: datetime | None = None


class AnalysisPendingListResponse(BaseModel):
    items: list[AnalysisPendingItem]


class DuplicateCheckRequest(BaseModel):
    sha256: str = Field(min_length=64, max_length=64, pattern=r"^[a-fA-F0-9]{64}$")


class DuplicateGoodsInfo(BaseModel):
    id: UUID
    name: str
    image_url: str


class DuplicateCheckResponse(BaseModel):
    exists: bool
    goods: DuplicateGoodsInfo | None = None


class ModelStatsItem(BaseModel):
    model_name: str
    count: int
    avg_latency_ms: int | None
    total_estimated_cost_usd: str


class MonthlyQuotaResponse(BaseModel):
    enabled: bool
    month: str
    monthly_limit: int
    monthly_used: int
    monthly_remaining: int


class AnalysisStatsResponse(BaseModel):
    total_jobs: int
    succeeded_count: int
    failed_count: int
    saved_count: int
    success_rate: float | None
    avg_latency_ms: int | None
    total_input_tokens: int
    total_output_tokens: int
    total_estimated_cost_usd: str
    by_model: list[ModelStatsItem]
    vision_monthly_quota: MonthlyQuotaResponse | None = None
    openai_web_search_monthly_quota: MonthlyQuotaResponse | None = None
