import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    Time,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID

metadata = MetaData()

clinics = Table(
    "clinics",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    Column("name", String(200), nullable=False),
    Column("agent_name", String(50), nullable=False),
    Column("doctor_name", String(100), nullable=False),
    Column("doctor_implant_count", String(20), server_default="500+"),
    Column("address", Text, nullable=False),
    Column("implant_starting_price", String(20), server_default="₹35,000"),
    Column("implant_brand", String(100), server_default="Nobel Biocare"),
    Column("clinic_hours", String(100), server_default="Mon–Sat, 9 AM – 7 PM"),
    Column("emergency_number", String(20)),
    Column("twilio_number", String(20), nullable=False),
    Column("slack_webhook_url", Text, nullable=False),
    Column("slack_channel_id", String(50)),
    Column("available_slots", JSONB, nullable=False, server_default="{}"),
    Column("created_at", DateTime(timezone=True), default=datetime.utcnow),
)

leads = Table(
    "leads",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    Column("clinic_id", UUID(as_uuid=True), ForeignKey("clinics.id"), nullable=False),
    Column("phone_number", String(20), nullable=False),
    Column("name", String(200)),
    Column("procedure_interest", String(50)),
    Column("has_insurance", Boolean),
    Column("urgency", String(10)),
    Column("funnel_stage", String(30), server_default="inquiry"),
    Column("estimated_value_inr", Integer, server_default="0"),
    Column("conversation_state", String(30), server_default="GREETING"),
    Column("source_channel", String(20), server_default="whatsapp"),
    Column("first_contact_at", DateTime(timezone=True), default=datetime.utcnow),
    Column("last_message_at", DateTime(timezone=True), default=datetime.utcnow),
    Column("created_at", DateTime(timezone=True), default=datetime.utcnow),
    UniqueConstraint("clinic_id", "phone_number", name="idx_leads_clinic_phone"),
)

conversations = Table(
    "conversations",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    Column("lead_id", UUID(as_uuid=True), ForeignKey("leads.id"), nullable=False),
    Column("role", String(10), nullable=False),
    Column("content", Text, nullable=False),
    Column("tool_calls", JSONB),
    Column("tool_results", JSONB),
    Column("channel", String(20), server_default="whatsapp"),
    Column("approval_status", String(20), server_default="pending"),
    Column("approved_content", Text),
    Column("confidence_score", Float, nullable=True),
    Column("created_at", DateTime(timezone=True), default=datetime.utcnow),
    Index("idx_conversations_lead", "lead_id", "created_at"),
)

appointments = Table(
    "appointments",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    Column("clinic_id", UUID(as_uuid=True), ForeignKey("clinics.id"), nullable=False),
    Column("lead_id", UUID(as_uuid=True), ForeignKey("leads.id"), nullable=False),
    Column("procedure_category", String(50), nullable=False),
    Column("appointment_date", Date, nullable=False),
    Column("appointment_time", Time, nullable=False),
    Column("duration_minutes", Integer, server_default="30"),
    Column("status", String(20), server_default="suggested"),
    Column("confirmed_by_patient", Boolean, server_default="false"),
    Column("reminder_stage", Integer, server_default="0"),
    Column("suggested_at", DateTime(timezone=True), default=datetime.utcnow),
    Column("confirmed_at", DateTime(timezone=True)),
    Column("hold_expires_at", DateTime(timezone=True)),
    Column("notes", Text),
    Column("created_at", DateTime(timezone=True), default=datetime.utcnow),
    Index("idx_appointments_clinic_date", "clinic_id", "appointment_date", "status"),
)

conversation_events = Table(
    "conversation_events",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    Column("clinic_id", UUID(as_uuid=True), ForeignKey("clinics.id"), nullable=False),
    Column("lead_id", UUID(as_uuid=True), ForeignKey("leads.id"), nullable=False),
    Column("event_type", String(30), nullable=False),
    Column("message_content", Text),
    Column("procedure_category", String(50)),
    Column("channel", String(20)),
    Column("hour_of_day", Integer),
    Column("day_of_week", Integer),
    Column("response_time_ms", Integer),
    Column("revenue_attributed_inr", Integer, server_default="0"),
    Column("created_at", DateTime(timezone=True), default=datetime.utcnow),
    Index("idx_events_clinic", "clinic_id", "created_at"),
    Index("idx_events_clinic_created", "clinic_id", "created_at"),
)

processed_message_ids = Table(
    "processed_message_ids",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("message_sid", String(64), unique=True, nullable=False),
    Column("created_at", DateTime(timezone=True), default=datetime.utcnow),
)

celery_jobs = Table(
    "celery_jobs",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),   # job_id, set at dispatch time
    Column("task_name", String(100), nullable=False),
    Column("lead_id", UUID(as_uuid=True), ForeignKey("leads.id"), nullable=True),
    Column("message_sid", String(64), nullable=True),
    # pending → running → completed  (or → failed → dead)
    Column("status", String(20), server_default="pending", nullable=False),
    Column("attempt", Integer, server_default="0", nullable=False),
    Column("max_attempts", Integer, server_default="3", nullable=False),
    Column("payload", JSONB),          # args snapshot for debugging / manual re-trigger
    Column("error", Text),             # last exception traceback
    Column("enqueued_at", DateTime(timezone=True), default=datetime.utcnow),
    Column("started_at", DateTime(timezone=True), nullable=True),
    Column("completed_at", DateTime(timezone=True), nullable=True),
    Index("idx_celery_jobs_lead", "lead_id"),
    Index("idx_celery_jobs_status", "status"),
)
