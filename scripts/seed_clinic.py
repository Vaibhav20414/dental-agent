"""Seed script to insert a test clinic with available slots."""

import asyncio
import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker

DATABASE_URL = "postgresql+asyncpg://user:pass@localhost:5432/dental_agent"


async def seed():
    engine = create_async_engine(DATABASE_URL)
    async with engine.begin() as conn:
        clinic_id = uuid.uuid4()
        available_slots = {
            "monday": ["09:00", "10:00", "11:00", "12:00", "14:00", "15:00", "16:00", "17:00"],
            "tuesday": ["09:00", "10:00", "11:00", "12:00", "14:00", "15:00", "16:00", "17:00"],
            "wednesday": ["09:00", "10:00", "11:00", "12:00", "14:00", "15:00", "16:00", "17:00"],
            "thursday": ["09:00", "10:00", "11:00", "12:00", "14:00", "15:00", "16:00", "17:00"],
            "friday": ["09:00", "10:00", "11:00", "12:00", "14:00", "15:00", "16:00", "17:00"],
            "saturday": ["09:00", "10:00", "11:00", "12:00", "14:00", "15:00", "16:00", "17:00"],
        }

        import json
        await conn.execute(
            text("""
                INSERT INTO clinics (id, name, agent_name, doctor_name, doctor_implant_count,
                    address, implant_starting_price, implant_brand, clinic_hours,
                    emergency_number, twilio_number, slack_webhook_url, slack_channel_id, available_slots)
                VALUES (:id, :name, :agent_name, :doctor_name, :doctor_implant_count,
                    :address, :implant_starting_price, :implant_brand, :clinic_hours,
                    :emergency_number, :twilio_number, :slack_webhook_url, :slack_channel_id,
                    :available_slots::jsonb)
                ON CONFLICT DO NOTHING
            """),
            {
                "id": str(clinic_id),
                "name": "SmileCraft Dental",
                "agent_name": "Priya",
                "doctor_name": "Dr. Mehta",
                "doctor_implant_count": "500+",
                "address": "123, 4th Cross, Koramangala, Bengaluru 560034",
                "implant_starting_price": "₹35,000",
                "implant_brand": "Nobel Biocare",
                "clinic_hours": "Mon–Sat, 9 AM – 7 PM",
                "emergency_number": "+919800000000",
                "twilio_number": "+911234567890",
                "slack_webhook_url": "https://hooks.slack.com/services/PLACEHOLDER",
                "slack_channel_id": "C0000000000",
                "available_slots": json.dumps(available_slots),
            },
        )
        print(f"Seeded clinic: SmileCraft Dental (id={clinic_id})")

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(seed())
