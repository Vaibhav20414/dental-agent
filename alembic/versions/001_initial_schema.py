"""Initial schema

Revision ID: 001
Revises:
Create Date: 2026-03-24
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision: str = "001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "clinics",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("agent_name", sa.String(50), nullable=False),
        sa.Column("doctor_name", sa.String(100), nullable=False),
        sa.Column("doctor_implant_count", sa.String(20), server_default="500+"),
        sa.Column("address", sa.Text, nullable=False),
        sa.Column("implant_starting_price", sa.String(20), server_default="₹35,000"),
        sa.Column("implant_brand", sa.String(100), server_default="Nobel Biocare"),
        sa.Column("clinic_hours", sa.String(100), server_default="Mon–Sat, 9 AM – 7 PM"),
        sa.Column("emergency_number", sa.String(20)),
        sa.Column("twilio_number", sa.String(20), nullable=False),
        sa.Column("slack_webhook_url", sa.Text, nullable=False),
        sa.Column("slack_channel_id", sa.String(50)),
        sa.Column("available_slots", JSONB, nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()")),
    )

    op.create_table(
        "leads",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("clinic_id", UUID(as_uuid=True), sa.ForeignKey("clinics.id"), nullable=False),
        sa.Column("phone_number", sa.String(20), nullable=False),
        sa.Column("name", sa.String(200)),
        sa.Column("procedure_interest", sa.String(50)),
        sa.Column("has_insurance", sa.Boolean),
        sa.Column("urgency", sa.String(10)),
        sa.Column("funnel_stage", sa.String(30), server_default="inquiry"),
        sa.Column("estimated_value_inr", sa.Integer, server_default="0"),
        sa.Column("conversation_state", sa.String(30), server_default="GREETING"),
        sa.Column("source_channel", sa.String(20), server_default="whatsapp"),
        sa.Column("first_contact_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()")),
        sa.Column("last_message_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()")),
        sa.UniqueConstraint("clinic_id", "phone_number", name="idx_leads_clinic_phone"),
    )

    op.create_table(
        "conversations",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("lead_id", UUID(as_uuid=True), sa.ForeignKey("leads.id"), nullable=False),
        sa.Column("role", sa.String(10), nullable=False),
        sa.Column("content", sa.Text, nullable=False),
        sa.Column("tool_calls", JSONB),
        sa.Column("tool_results", JSONB),
        sa.Column("channel", sa.String(20), server_default="whatsapp"),
        sa.Column("approval_status", sa.String(20), server_default="pending"),
        sa.Column("approved_content", sa.Text),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()")),
    )
    op.create_index("idx_conversations_lead", "conversations", ["lead_id", "created_at"])

    op.create_table(
        "appointments",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("clinic_id", UUID(as_uuid=True), sa.ForeignKey("clinics.id"), nullable=False),
        sa.Column("lead_id", UUID(as_uuid=True), sa.ForeignKey("leads.id"), nullable=False),
        sa.Column("procedure_category", sa.String(50), nullable=False),
        sa.Column("appointment_date", sa.Date, nullable=False),
        sa.Column("appointment_time", sa.Time, nullable=False),
        sa.Column("duration_minutes", sa.Integer, server_default="30"),
        sa.Column("status", sa.String(20), server_default="suggested"),
        sa.Column("confirmed_by_patient", sa.Boolean, server_default="false"),
        sa.Column("reminder_stage", sa.Integer, server_default="0"),
        sa.Column("suggested_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()")),
        sa.Column("confirmed_at", sa.DateTime(timezone=True)),
        sa.Column("hold_expires_at", sa.DateTime(timezone=True)),
        sa.Column("notes", sa.Text),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()")),
    )
    op.create_index("idx_appointments_clinic_date", "appointments", ["clinic_id", "appointment_date", "status"])

    op.create_table(
        "conversation_events",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("clinic_id", UUID(as_uuid=True), sa.ForeignKey("clinics.id"), nullable=False),
        sa.Column("lead_id", UUID(as_uuid=True), sa.ForeignKey("leads.id"), nullable=False),
        sa.Column("event_type", sa.String(30), nullable=False),
        sa.Column("message_content", sa.Text),
        sa.Column("procedure_category", sa.String(50)),
        sa.Column("channel", sa.String(20)),
        sa.Column("hour_of_day", sa.Integer),
        sa.Column("day_of_week", sa.Integer),
        sa.Column("response_time_ms", sa.Integer),
        sa.Column("revenue_attributed_inr", sa.Integer, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()")),
    )
    op.create_index("idx_events_clinic", "conversation_events", ["clinic_id", "created_at"])


def downgrade() -> None:
    op.drop_table("conversation_events")
    op.drop_table("appointments")
    op.drop_table("conversations")
    op.drop_table("leads")
    op.drop_table("clinics")
