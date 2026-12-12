"""add goods memory fields (acquired_date, acquired_place, is_favorite)

Revision ID: 7c3a9f1b2e4d
Revises: 49545d69313e
Create Date: 2026-12-12 15:42:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "7c3a9f1b2e4d"
down_revision: Union[str, Sequence[str], None] = "49545d69313e"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("goods_items", sa.Column("acquired_date", sa.Date(), nullable=True))
    op.add_column("goods_items", sa.Column("acquired_place", sa.String(length=200), nullable=True))
    op.add_column(
        "goods_items",
        sa.Column("is_favorite", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.create_index(
        "ix_goods_items_user_id_favorite_created_at_desc",
        "goods_items",
        ["user_id", sa.text("created_at DESC")],
        unique=False,
        postgresql_where=sa.text("is_favorite = true"),
    )


def downgrade() -> None:
    op.drop_index("ix_goods_items_user_id_favorite_created_at_desc", table_name="goods_items")
    op.drop_column("goods_items", "is_favorite")
    op.drop_column("goods_items", "acquired_place")
    op.drop_column("goods_items", "acquired_date")
