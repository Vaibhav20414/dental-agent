"""Celery tasks for appointment reminders and slot hold expiry."""

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine, select, update, and_
from sqlalchemy.orm import sessionmaker, Session

from src.config import get_settings
from src.models import appointments, leads, clinics
from src.tasks.celery_app import celery_app

logger = logging.getLogger(__name__)

# Appointment dates/times are stored as clinic wall-clock time (India, no DST)
IST = timezone(timedelta(hours=5, minutes=30))


def _get_sync_session() -> Session:
    """Create a synchronous SQLAlchemy session for Celery tasks."""
    settings = get_settings()
    # Replace async driver with psycopg2 for synchronous Celery compatibility
    sync_url = settings.database_url.replace("+asyncpg", "+psycopg2")
    engine = create_engine(sync_url, pool_pre_ping=True)
    SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    return SessionLocal()


def _reminder_text(row, stage: str) -> str:
    date_str = row.appointment_date.strftime("%A, %B %d")
    time_str = row.appointment_time.strftime("%I:%M %p").lstrip("0") + " IST"
    if stage == "48h":
        return f"Hi! Quick reminder — your dental consultation is on {date_str} at {time_str}. See you then!"
    elif stage == "24h":
        return f"Just a reminder: your appointment is tomorrow at {time_str}. Message us if you need to reschedule."
    else:
        return f"Your consultation is in 2 hours ({time_str}). We look forward to seeing you!"


def _send_whatsapp_sync(to: str, body: str, from_number: str) -> None:
    """Synchronous Twilio send for Celery context."""
    from twilio.rest import Client
    settings = get_settings()
    client = Client(settings.twilio_account_sid, settings.twilio_auth_token)
    client.messages.create(
        body=body,
        from_=f"whatsapp:{from_number}",
        to=f"whatsapp:{to}",
    )


@celery_app.task(name="src.tasks.reminders.process_reminders")
def process_reminders() -> dict:
    """Send 48h/24h/2h reminders for confirmed appointments."""
    db = _get_sync_session()
    sent_count = 0
    try:
        now = datetime.now(timezone.utc)

        rows = db.execute(
            select(
                appointments.c.id,
                appointments.c.appointment_date,
                appointments.c.appointment_time,
                appointments.c.reminder_stage,
                appointments.c.lead_id,
                appointments.c.clinic_id,
            ).where(
                and_(
                    appointments.c.status == "confirmed",
                    appointments.c.reminder_stage < 3,
                )
            )
        ).all()

        for row in rows:
            appt_dt = datetime.combine(
                row.appointment_date, row.appointment_time, tzinfo=IST
            )
            hours_until = (appt_dt - now).total_seconds() / 3600
            if hours_until <= 0:
                continue  # never remind about an appointment that has passed

            new_stage = None
            msg = None
            if hours_until <= 2 and row.reminder_stage == 2:
                new_stage = 3
                msg = _reminder_text(row, "2h")
            elif hours_until <= 24 and row.reminder_stage == 1:
                new_stage = 2
                msg = _reminder_text(row, "24h")
            elif hours_until <= 48 and row.reminder_stage == 0:
                new_stage = 1
                msg = _reminder_text(row, "48h")

            if new_stage is not None and msg is not None:
                phone_row = db.execute(
                    select(leads.c.phone_number).where(leads.c.id == row.lead_id)
                ).scalar_one_or_none()
                twilio_num = db.execute(
                    select(clinics.c.twilio_number).where(clinics.c.id == row.clinic_id)
                ).scalar_one_or_none()

                if phone_row and twilio_num:
                    try:
                        _send_whatsapp_sync(to=phone_row, body=msg, from_number=twilio_num)
                        sent_count += 1
                    except Exception:
                        logger.exception("Failed to send reminder to %s", phone_row)

                db.execute(
                    update(appointments)
                    .where(appointments.c.id == row.id)
                    .values(reminder_stage=new_stage)
                )

        db.commit()
        logger.info("process_reminders complete: sent %d reminders", sent_count)
        return {"sent": sent_count}
    except Exception:
        db.rollback()
        logger.exception("process_reminders failed")
        raise
    finally:
        db.close()


@celery_app.task(name="src.tasks.reminders.expire_holds")
def expire_holds() -> dict:
    """Cancel suggested appointments whose hold has expired."""
    db = _get_sync_session()
    try:
        now = datetime.now(timezone.utc)
        result = db.execute(
            update(appointments)
            .where(
                and_(
                    appointments.c.status == "suggested",
                    appointments.c.hold_expires_at < now,
                )
            )
            .values(status="cancelled")
        )
        db.commit()
        expired = result.rowcount
        logger.info("expire_holds: expired %d holds", expired)
        return {"expired": expired}
    except Exception:
        db.rollback()
        logger.exception("expire_holds failed")
        raise
    finally:
        db.close()
