import re
from typing import Literal

from pydantic import BaseModel

from app.models.enums import AICategory
from app.schemas.analysis import AnalysisSuggestion, SuggestedCropRect

YumePurchaseKind = Literal[
    "GOSHUIN",
    "GOSHUINCHO",
    "SOUVENIR",
    "STAMP",
    "TICKET",
    "FOOD_ITEM",
    "GACHA",
    "OTHER",
]

_GEM_TO_YUME_MAP: dict[AICategory, tuple[YumePurchaseKind, str | None]] = {
    AICategory.KEYRING: ("SOUVENIR", "키링"),
    AICategory.MAGNET: ("SOUVENIR", "마그넷"),
    AICategory.BADGE: ("SOUVENIR", "뱃지"),
    AICategory.PAPER_GOODS: ("SOUVENIR", "지류/스티커"),
    AICategory.FIGURE: ("GACHA", "피규어/가챠"),
    AICategory.PLUSH: ("SOUVENIR", "인형"),
    AICategory.OMAMORI: ("SOUVENIR", "부적"),
    AICategory.OTHER: ("OTHER", "기타"),
    AICategory.NEEDS_REVIEW: ("SOUVENIR", None),
}


class YumePurchaseSuggestion(BaseModel):
    """YUME SpotPurchase 등록 폼과 호환되는 제안 DTO."""

    kind: YumePurchaseKind
    category: str | None
    item_name: str
    received_place_name: str | None = None
    note_draft: str | None = None
    tags: list[str]
    suggested_crop: SuggestedCropRect | None = None
    needs_review: bool
    review_reason: str | None = None


def _format_hashtag(raw_tag: str) -> str:
    cleaned = raw_tag.strip().lstrip("#").strip()
    if not cleaned:
        return ""
    return f"#{re.sub(r'\s+', '_', cleaned)}"


def to_yume_suggestion(suggestion: AnalysisSuggestion) -> YumePurchaseSuggestion:
    kind, category = _GEM_TO_YUME_MAP.get(suggestion.category, ("OTHER", None))
    hashtags = [h for h in (_format_hashtag(tag) for tag in suggestion.tags) if h]
    note_draft = " ".join(hashtags) if hashtags else None
    return YumePurchaseSuggestion(
        kind=kind,
        category=category,
        item_name=suggestion.name,
        received_place_name=suggestion.acquired_place,
        note_draft=note_draft,
        tags=suggestion.tags,
        suggested_crop=suggestion.suggested_crop,
        needs_review=suggestion.needs_review,
        review_reason=suggestion.review_reason,
    )
