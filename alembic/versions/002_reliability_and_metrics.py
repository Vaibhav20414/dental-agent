"""Reliability and metrics improvements

Revision ID: 002
Revises: 001
Create Date: 2026-03-25
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "002"
down_revision: Union[str, None] = "001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. processed_message_ids table for Twilio idempotency
    op.create_table(
        "processed_message_ids",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("message_sid", sa.String(64), unique=True, nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("NOW()"),
        ),
    )

    # 2. confidence_score column on conversations
    op.add_column(
        "conversations",
        sa.Column("confidence_score", sa.Float, nullable=True),
    )

    # 3. Index on conversation_events(clinic_id, created_at DESC)
    op.create_index(
        "idx_events_clinic_created_desc",
        "conversation_events",
        ["clinic_id", sa.text("created_at DESC")],
    )

    # 4. Index on leads(clinic_id, funnel_stage)
    op.create_index(
        "idx_leads_clinic_funnel",
        "leads",
        ["clinic_id", "funnel_stage"],
    )

    # 5. Index on leads(clinic_id, created_at DESC)
    op.create_index(
        "idx_leads_clinic_created_desc",
        "leads",
        ["clinic_id", sa.text("created_at DESC")],
    )


def downgrade() -> None:
    op.drop_index("idx_leads_clinic_created_desc", table_name="leads")
    op.drop_index("idx_leads_clinic_funnel", table_name="leads")
    op.drop_index("idx_events_clinic_created_desc", table_name="conversation_events")
    op.drop_column("conversations", "confidence_score")
    op.drop_table("processed_message_ids")
