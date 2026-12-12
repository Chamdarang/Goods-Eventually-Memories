"""add image_sha256 for duplicate upload detection

Revision ID: 9e4b2c1d8f7a
Revises: 7c3a9f1b2e4d
Create Date: 2026-12-12 20:50:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "9e4b2c1d8f7a"
down_revision: Union[str, Sequence[str], None] = "7c3a9f1b2e4d"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("analysis_jobs", sa.Column("image_sha256", sa.String(length=64), nullable=True))
    op.add_column("goods_items", sa.Column("image_sha256", sa.String(length=64), nullable=True))
    op.create_index(
        "ix_goods_items_user_id_image_sha256",
        "goods_items",
        ["user_id", "image_sha256"],
        unique=False,
        postgresql_where=sa.text("image_sha256 IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_goods_items_user_id_image_sha256", table_name="goods_items")
    op.drop_column("goods_items", "image_sha256")
    op.drop_column("analysis_jobs", "image_sha256")
