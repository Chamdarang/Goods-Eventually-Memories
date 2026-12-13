"""add users.deleting_at, analysis_jobs.quota_consumed_at, and ai_call_logs

Revision ID: b2f7a1c4d8e3
Revises: 9e4b2c1d8f7a
Create Date: 2026-12-13 23:27:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "b2f7a1c4d8e3"
down_revision: Union[str, Sequence[str], None] = "9e4b2c1d8f7a"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("users", sa.Column("deleting_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "analysis_jobs",
        sa.Column("quota_consumed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        "ai_call_logs",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("analysis_job_id", sa.UUID(), nullable=True),
        sa.Column("attempt_no", sa.Integer(), nullable=False),
        sa.Column("model_name", sa.String(length=100), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("input_tokens", sa.Integer(), server_default="0", nullable=False),
        sa.Column("output_tokens", sa.Integer(), server_default="0", nullable=False),
        sa.Column("estimated_cost_usd", sa.Numeric(precision=10, scale=6), server_default="0", nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["analysis_job_id"], ["analysis_jobs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_ai_call_logs_user_id_created_at_desc",
        "ai_call_logs",
        ["user_id", sa.text("created_at DESC")],
        unique=False,
    )
    # 기존 완료 이력(model_name IS NOT NULL)을 ai_call_logs로 백필해 누적 통계 유실 방지
    op.execute(
        sa.text(
            """
            INSERT INTO ai_call_logs (
                user_id, analysis_job_id, attempt_no, model_name, status,
                input_tokens, output_tokens, estimated_cost_usd, latency_ms, created_at
            )
            SELECT
                user_id,
                id,
                GREATEST(attempt_no, 1),
                model_name,
                'SUCCEEDED',
                COALESCE(input_tokens, 0),
                COALESCE(output_tokens, 0),
                COALESCE(estimated_cost_usd, 0),
                latency_ms,
                COALESCE(completed_at, created_at)
            FROM analysis_jobs
            WHERE model_name IS NOT NULL
            """
        )
    )


def downgrade() -> None:
    op.drop_index("ix_ai_call_logs_user_id_created_at_desc", table_name="ai_call_logs")
    op.drop_table("ai_call_logs")
    op.drop_column("analysis_jobs", "quota_consumed_at")
    op.drop_column("users", "deleting_at")
