import uuid
from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.enums import GoodsCategory

_CATEGORY_VALUES = ", ".join(f"'{c.value}'" for c in GoodsCategory)


class GoodsItem(Base):
    __tablename__ = "goods_items"
    __table_args__ = (
        CheckConstraint(f"category IN ({_CATEGORY_VALUES})", name="ck_goods_items_category"),
        Index("ix_goods_items_user_id_created_at_desc", "user_id", text("created_at DESC")),
        Index(
            "ix_goods_items_user_id_category_created_at_desc",
            "user_id",
            "category",
            text("created_at DESC"),
        ),
        Index(
            "ix_goods_items_user_id_favorite_created_at_desc",
            "user_id",
            text("created_at DESC"),
            postgresql_where=text("is_favorite = true"),
        ),
        Index(
            "ix_goods_items_user_id_image_sha256",
            "user_id",
            "image_sha256",
            postgresql_where=text("image_sha256 IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    analysis_job_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("analysis_jobs.id"), unique=True, nullable=True
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    category: Mapped[str] = mapped_column(String(30), nullable=False)
    image_key: Mapped[str] = mapped_column(String(255), nullable=False)
    image_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    features: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    memo: Mapped[str | None] = mapped_column(Text, nullable=True)
    acquired_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    acquired_place: Mapped[str | None] = mapped_column(String(200), nullable=True)
    is_favorite: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class Tag(Base):
    __tablename__ = "tags"
    __table_args__ = (
        UniqueConstraint("user_id", "name", name="uq_tags_user_id_name"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(40), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class GoodsItemTag(Base):
    __tablename__ = "goods_item_tags"
    __table_args__ = (
        Index("ix_goods_item_tags_tag_id_goods_item_id", "tag_id", "goods_item_id"),
    )

    goods_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("goods_items.id", ondelete="CASCADE"), primary_key=True
    )
    tag_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True
    )
