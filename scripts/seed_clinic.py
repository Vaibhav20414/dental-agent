"""Seed script to insert a test clinic with available slots."""

import asyncio
import sys
import uuid

from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.dialects.postgresql import insert as pg_insert

sys.path.insert(0, ".")
from src.models import clinics

DATABASE_URL = "postgresql+asyncpg://postgres:postgres@localhost:5432/dental_agent"

AVAILABLE_SLOTS = {
    "monday":    ["09:00", "10:00", "11:00", "12:00", "14:00", "15:00", "16:00", "17:00"],
    "tuesday":   ["09:00", "10:00", "11:00", "12:00", "14:00", "15:00", "16:00", "17:00"],
    "wednesday": ["09:00", "10:00", "11:00", "12:00", "14:00", "15:00", "16:00", "17:00"],
    "thursday":  ["09:00", "10:00", "11:00", "12:00", "14:00", "15:00", "16:00", "17:00"],
    "friday":    ["09:00", "10:00", "11:00", "12:00", "14:00", "15:00", "16:00", "17:00"],
    "saturday":  ["09:00", "10:00", "11:00", "12:00", "14:00", "15:00", "16:00", "17:00"],
}


async def seed():
    engine = create_async_engine(DATABASE_URL)
    clinic_id = uuid.uuid4()

    async with engine.begin() as conn:
        stmt = pg_insert(clinics).values(
            id=clinic_id,
            name="SmileCraft Dental",
            agent_name="Priya",
            doctor_name="Dr. Mehta",
            doctor_implant_count="500+",
            address="123, 4th Cross, Koramangala, Bengaluru 560034",
            implant_starting_price="35,000",
            implant_brand="Nobel Biocare",
            clinic_hours="Mon-Sat, 9 AM - 7 PM",
            emergency_number="+919800000000",
            twilio_number="+14155238886",
            slack_webhook_url="https://httpbin.org/post",
            slack_channel_id=None,
            available_slots=AVAILABLE_SLOTS,
        ).on_conflict_do_nothing()
        await conn.execute(stmt)

    print(f"Seeded clinic: SmileCraft Dental (id={clinic_id})")
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(seed())
