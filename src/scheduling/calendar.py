"""Slot availability — JSON-based MVP, no Google API yet."""

import uuid
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import select, and_, or_
from sqlalchemy.ext.asyncio import AsyncSession

from src.models import appointments

DAY_NAMES = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]

TIME_RANGES = {
    "morning": (time(9, 0), time(12, 0)),
    "afternoon": (time(12, 0), time(16, 0)),
    "evening": (time(16, 0), time(19, 0)),
}


async def find_available_slots(
    clinic_id: uuid.UUID,
    clinic_slots: dict,
    preferred_day: str | None,
    preferred_time: str | None,
    db: AsyncSession,
    days_ahead: int = 7,
    skip_locked: bool = False,
) -> list[dict]:
    """
    Find available appointment slots for the next `days_ahead` days.

    Returns a list of dicts: {"date": date, "time": time, "display": str}
    sorted by date then time, preferred slots first.
    """
    today = date.today()
    now = datetime.now(timezone.utc)

    # 1. Collect all candidate slots from clinic config
    candidates = []
    for offset in range(1, days_ahead + 1):
        d = today + timedelta(days=offset)
        day_name = DAY_NAMES[d.weekday()]
        times_for_day = clinic_slots.get(day_name, [])
        for t_str in times_for_day:
            h, m = map(int, t_str.split(":"))
            t = time(h, m)
            candidates.append({"date": d, "time": t, "day_name": day_name})

    if not candidates:
        return []

    # 2. Load existing appointments (confirmed or suggested with active hold)
    start_date = today + timedelta(days=1)
    end_date = today + timedelta(days=days_ahead)

    taken_query = (
        select(appointments.c.appointment_date, appointments.c.appointment_time).where(
            and_(
                appointments.c.clinic_id == clinic_id,
                appointments.c.appointment_date >= start_date,
                appointments.c.appointment_date <= end_date,
                or_(
                    appointments.c.status == "confirmed",
                    and_(
                        appointments.c.status == "suggested",
                        appointments.c.hold_expires_at > now,
                    ),
                ),
            )
        )
    )

    if skip_locked:
        taken_query = taken_query.with_for_update(skip_locked=True)

    result = await db.execute(taken_query)
    taken = {(row.appointment_date, row.appointment_time) for row in result.all()}

    # 3. Filter out taken slots
    available = [c for c in candidates if (c["date"], c["time"]) not in taken]

    # 4. Apply preference scoring
    def score(slot: dict) -> tuple:
        pref_day_match = 0 if preferred_day and slot["day_name"] == preferred_day.lower() else 1
        pref_time_match = 0
        if preferred_time and preferred_time in TIME_RANGES:
            lo, hi = TIME_RANGES[preferred_time]
            if lo <= slot["time"] < hi:
                pref_time_match = 0
            else:
                pref_time_match = 1
        return (pref_day_match, pref_time_match, slot["date"], slot["time"])

    available.sort(key=score)

    # 5. Format top results
    results = []
    for slot in available[:3]:
        d = slot["date"]
        t = slot["time"]
        am_pm = "AM" if t.hour < 12 else "PM"
        hour_12 = t.hour % 12 or 12
        display = f"{d.strftime('%A %B %d')} at {hour_12}:{t.minute:02d} {am_pm}"
        results.append({"date": d, "time": t, "display": display})

    return results
