"""Background reminder jobs — 48h/24h/2h before appointment."""

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update, and_
from sqlalchemy.ext.asyncio import AsyncSession

from src.database import async_session
from src.models import appointments, leads, clinics
from src.channels.twilio import send_whatsapp_message

logger = logging.getLogger(__name__)

REMINDER_INTERVAL_SECONDS = 15 * 60  # 15 minutes


async def run_reminder_loop() -> None:
    """Long-running loop that checks for due reminders every 15 minutes."""
    while True:
        try:
            async with async_session() as db:
                await _process_reminders(db)
                await _expire_holds(db)
        except Exception:
            logger.exception("Reminder loop error")
        await asyncio.sleep(REMINDER_INTERVAL_SECONDS)


async def _process_reminders(db: AsyncSession) -> None:
    now = datetime.now(timezone.utc)

    result = await db.execute(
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
    )

    for row in result.all():
        appt_dt = datetime.combine(row.appointment_date, row.appointment_time, tzinfo=timezone.utc)
        hours_until = (appt_dt - now).total_seconds() / 3600

        new_stage = None
        if hours_until <= 2 and row.reminder_stage == 2:
            new_stage = 3
            msg = _reminder_text(row, "2h")
        elif hours_until <= 24 and row.reminder_stage == 1:
            new_stage = 2
            msg = _reminder_text(row, "24h")
        elif hours_until <= 48 and row.reminder_stage == 0:
            new_stage = 1
            msg = _reminder_text(row, "48h")

        if new_stage is not None:
            # Load lead phone and clinic twilio number
            lead_result = await db.execute(select(leads.c.phone_number).where(leads.c.id == row.lead_id))
            phone = lead_result.scalar_one_or_none()
            clinic_result = await db.execute(select(clinics.c.twilio_number).where(clinics.c.id == row.clinic_id))
            twilio_num = clinic_result.scalar_one_or_none()

            if phone and twilio_num:
                try:
                    await send_whatsapp_message(to=phone, body=msg, from_number=twilio_num)
                except Exception:
                    logger.exception("Failed to send reminder to %s", phone)

            await db.execute(
                update(appointments).where(appointments.c.id == row.id).values(reminder_stage=new_stage)
            )

    await db.commit()


async def _expire_holds(db: AsyncSession) -> None:
    """Cancel suggested appointments whose hold has expired."""
    now = datetime.now(timezone.utc)
    await db.execute(
        update(appointments)
        .where(
            and_(
                appointments.c.status == "suggested",
                appointments.c.hold_expires_at < now,
            )
        )
        .values(status="cancelled")
    )
    await db.commit()


def _reminder_text(row, stage: str) -> str:
    date_str = row.appointment_date.strftime("%A, %B %d")
    t = row.appointment_time
    am_pm = "AM" if t.hour < 12 else "PM"
    hour_12 = t.hour % 12 or 12
    time_str = f"{hour_12}:{t.minute:02d} {am_pm}"
    if stage == "48h":
        return f"Hi! Quick reminder — your dental consultation is on {date_str} at {time_str}. See you then!"
    elif stage == "24h":
        return f"Just a reminder: your appointment is tomorrow at {time_str}. Message us if you need to reschedule."
    else:
        return f"Your consultation is in 2 hours ({time_str}). We look forward to seeing you!"
