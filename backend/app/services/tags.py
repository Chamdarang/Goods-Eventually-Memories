import re
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.core.errors import AppException
from app.models.goods import GoodsItemTag, Tag

MAX_TAGS_PER_GOODS = 10
MAX_TAG_LENGTH = 40
_WHITESPACE_RE = re.compile(r"\s+")


def normalize_single_tag(raw: str) -> str:
    cleaned = _WHITESPACE_RE.sub(" ", raw.strip()).lower()
    if len(cleaned) > MAX_TAG_LENGTH:
        raise AppException(
            status_code=400,
            code="INVALID_TAG",
            message=f"태그는 최대 {MAX_TAG_LENGTH}자까지 입력할 수 있습니다.",
        )
    return cleaned


def normalize_tags(raw_tags: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for raw in raw_tags:
        cleaned = normalize_single_tag(raw)
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            result.append(cleaned)
    if len(result) > MAX_TAGS_PER_GOODS:
        raise AppException(
            status_code=400,
            code="TOO_MANY_TAGS",
            message=f"태그는 굿즈당 최대 {MAX_TAGS_PER_GOODS}개까지 등록할 수 있습니다.",
        )
    return result


def sync_goods_item_tags(
    db: Session,
    user_id: UUID,
    goods_item_id: UUID,
    normalized_tags: list[str],
) -> list[str]:
    """사용자 태그 사전 upsert 후 굿즈-태그 매핑을 현재 목록으로 동기화한다."""
    db.execute(delete(GoodsItemTag).where(GoodsItemTag.goods_item_id == goods_item_id))

    if not normalized_tags:
        return []

    stmt = (
        pg_insert(Tag)
        .values([{"user_id": user_id, "name": name} for name in normalized_tags])
        .on_conflict_do_nothing(constraint="uq_tags_user_id_name")
    )
    db.execute(stmt)

    tag_rows = db.execute(
        select(Tag.id, Tag.name).where(
            Tag.user_id == user_id,
            Tag.name.in_(normalized_tags),
        )
    ).all()
    name_to_id = {name: tag_id for tag_id, name in tag_rows}

    for name in normalized_tags:
        tag_id = name_to_id[name]
        db.add(GoodsItemTag(goods_item_id=goods_item_id, tag_id=tag_id))

    return normalized_tags
