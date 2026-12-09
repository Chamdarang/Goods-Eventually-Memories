from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.goods import GoodsItemTag, Tag
from app.models.user import User
from app.schemas.goods import TagItem, TagListResponse

router = APIRouter(prefix="/tags", tags=["tags"])


@router.get("", response_model=TagListResponse)
def list_tags(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TagListResponse:
    count_col = func.count(GoodsItemTag.goods_item_id).label("goods_count")
    rows = db.execute(
        select(Tag.id, Tag.name, count_col)
        .join(GoodsItemTag, GoodsItemTag.tag_id == Tag.id)
        .where(Tag.user_id == current_user.id)
        .group_by(Tag.id, Tag.name)
        .having(count_col > 0)
        .order_by(count_col.desc(), Tag.name.asc())
    ).all()

    return TagListResponse(
        items=[TagItem(id=tag_id, name=name, count=int(cnt)) for tag_id, name, cnt in rows]
    )
