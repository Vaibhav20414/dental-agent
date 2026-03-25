"""Tool definitions (Anthropic format) and execution handlers."""

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update, and_
from sqlalchemy.ext.asyncio import AsyncSession

from src.models import leads, appointments, conversation_events
from src.scheduling.calendar import find_available_slots

# ---------------------------------------------------------------------------
# Anthropic tool-use schema definitions
# ---------------------------------------------------------------------------

SCORE_LEAD_TOOL = {
    "name": "score_lead",
    "description": (
        "Score and classify a lead based on gathered information. "
        "MUST call immediately after identifying procedure interest (NEED_ID state), "
        "and again after INSURANCE_CHECK if reached."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "procedure_interest": {
                "type": "string",
                "enum": ["implant", "bridge", "denture", "cleaning", "cosmetic", "emergency", "other"],
            },
            "has_insurance": {"type": ["boolean", "null"]},
            "urgency": {"type": "string", "enum": ["high", "medium", "low"]},
            "estimated_value_inr": {"type": "integer"},
        },
        "required": ["procedure_interest", "urgency", "estimated_value_inr"],
    },
}

SUGGEST_APPOINTMENT_TOOL = {
    "name": "suggest_appointment",
    "description": (
        "Find available consultation slots for a patient. "
        "Call when the patient is ready to discuss booking. Returns 2-3 available time slots."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "preferred_day": {"type": ["string", "null"], "description": "e.g. 'monday', 'thursday'"},
            "preferred_time_of_day": {
                "type": ["string", "null"],
                "enum": ["morning", "afternoon", "evening", None],
            },
        },
        "required": [],
    },
}

CONFIRM_APPOINTMENT_TOOL = {
    "name": "confirm_appointment",
    "description": "Confirm a patient's chosen appointment slot after they pick a specific time.",
    "input_schema": {
        "type": "object",
        "properties": {
            "slot_id": {"type": "string", "description": "The slot_id returned by suggest_appointment"},
            "notes": {"type": ["string", "null"], "description": "Anything the patient wants the doctor to know"},
        },
        "required": ["slot_id"],
    },
}

ESCALATE_TOOL = {
    "name": "escalate",
    "description": (
        "Hand the conversation to a human staff member. "
        "Call when you cannot handle the request: pricing beyond objection library, "
        "clinical questions outside your knowledge, frustrated patient, or patient requests a human."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "reason": {
                "type": "string",
                "enum": [
                    "pricing_detail",
                    "clinical_question",
                    "patient_frustrated",
                    "human_requested",
                    "scheduling_failed",
                    "out_of_scope",
                ],
            },
            "context_summary": {
                "type": "string",
                "description": "2-3 sentence summary of the conversation and why escalation is needed",
            },
        },
        "required": ["reason", "context_summary"],
    },
}

ALL_TOOLS = [SCORE_LEAD_TOOL, SUGGEST_APPOINTMENT_TOOL, CONFIRM_APPOINTMENT_TOOL, ESCALATE_TOOL]


# ---------------------------------------------------------------------------
# Tool execution handlers
# ---------------------------------------------------------------------------


async def execute_tool(
    tool_name: str,
    tool_input: dict,
    lead_id: uuid.UUID,
    clinic_id: uuid.UUID,
    clinic: dict,
    db: AsyncSession,
) -> dict:
    """Route a tool call to the correct handler and return the result dict."""
    handlers = {
        "score_lead": _handle_score_lead,
        "suggest_appointment": _handle_suggest_appointment,
        "confirm_appointment": _handle_confirm_appointment,
        "escalate": _handle_escalate,
    }
    handler = handlers.get(tool_name)
    if not handler:
        return {"error": f"Unknown tool: {tool_name}"}
    return await handler(tool_input, lead_id, clinic_id, clinic, db)


async def _handle_score_lead(
    inp: dict, lead_id: uuid.UUID, clinic_id: uuid.UUID, clinic: dict, db: AsyncSession
) -> dict:
    values = {
        "procedure_interest": inp["procedure_interest"],
        "urgency": inp["urgency"],
        "estimated_value_inr": inp.get("estimated_value_inr", 0),
        "funnel_stage": "qualified",
    }
    if inp.get("has_insurance") is not None:
        values["has_insurance"] = inp["has_insurance"]

    await db.execute(update(leads).where(leads.c.id == lead_id).values(**values))
    await _log_event(db, clinic_id, lead_id, "lead_scored", procedure_category=inp["procedure_interest"])
    await db.commit()
    return {"status": "scored", "lead_id": str(lead_id)}


async def _handle_suggest_appointment(
    inp: dict, lead_id: uuid.UUID, clinic_id: uuid.UUID, clinic: dict, db: AsyncSession
) -> dict:
    preferred_day = inp.get("preferred_day")
    preferred_time = inp.get("preferred_time_of_day")

    # Get lead's procedure interest for the appointment record
    result = await db.execute(select(leads.c.procedure_interest).where(leads.c.id == lead_id))
    procedure = result.scalar_one_or_none() or "implant"

    # Use with_for_update(skip_locked=True) inside find_available_slots to prevent double-booking races
    available = await find_available_slots(
        clinic_id=clinic_id,
        clinic_slots=clinic.get("available_slots", {}),
        preferred_day=preferred_day,
        preferred_time=preferred_time,
        db=db,
        skip_locked=True,
    )

    if not available:
        return {"status": "no_slots", "slots": []}

    slot_records = []
    now = datetime.now(timezone.utc)
    for slot in available[:3]:
        appt_id = uuid.uuid4()
        await db.execute(
            appointments.insert().values(
                id=appt_id,
                clinic_id=clinic_id,
                lead_id=lead_id,
                procedure_category=procedure,
                appointment_date=slot["date"],
                appointment_time=slot["time"],
                status="suggested",
                hold_expires_at=now + timedelta(hours=2),
            )
        )
        slot_records.append({
            "slot_id": str(appt_id),
            "date": slot["date"].isoformat(),
            "time": slot["time"].strftime("%H:%M"),
            "display": slot["display"],
        })

    await db.execute(update(leads).where(leads.c.id == lead_id).values(funnel_stage="appointment_suggested"))
    await _log_event(db, clinic_id, lead_id, "appointment_suggested", procedure_category=procedure)
    await db.commit()
    return {"status": "slots_found", "slots": slot_records}


async def _handle_confirm_appointment(
    inp: dict, lead_id: uuid.UUID, clinic_id: uuid.UUID, clinic: dict, db: AsyncSession
) -> dict:
    slot_id = uuid.UUID(inp["slot_id"])
    notes = inp.get("notes")
    now = datetime.now(timezone.utc)

    # Atomically check the slot is still in "suggested" status using SELECT FOR UPDATE
    slot_result = await db.execute(
        select(
            appointments.c.id,
            appointments.c.status,
            appointments.c.appointment_date,
            appointments.c.appointment_time,
        )
        .where(appointments.c.id == slot_id)
        .with_for_update()
    )
    slot_row = slot_result.one_or_none()

    if slot_row is None:
        return {"status": "error", "reason": "slot_not_found"}

    if slot_row.status != "suggested":
        await db.rollback()
        return {"status": "error", "reason": "slot_already_taken", "slot_status": slot_row.status}

    # Confirm the chosen slot
    await db.execute(
        update(appointments)
        .where(appointments.c.id == slot_id)
        .values(status="confirmed", confirmed_by_patient=True, confirmed_at=now, notes=notes)
    )

    # Cancel other suggested holds for this lead
    await db.execute(
        update(appointments)
        .where(
            and_(
                appointments.c.lead_id == lead_id,
                appointments.c.status == "suggested",
                appointments.c.id != slot_id,
            )
        )
        .values(status="cancelled")
    )

    # Update lead
    await db.execute(
        update(leads).where(leads.c.id == lead_id).values(
            funnel_stage="booked",
            conversation_state="CONFIRM_BOOKING",
        )
    )

    # Get lead's estimated value for revenue attribution
    lead_result = await db.execute(select(leads.c.estimated_value_inr).where(leads.c.id == lead_id))
    revenue = lead_result.scalar_one_or_none() or 0

    await _log_event(
        db, clinic_id, lead_id, "booked",
        procedure_category=None,
        revenue=revenue,
    )
    await db.commit()

    return {
        "status": "confirmed",
        "date": slot_row.appointment_date.isoformat(),
        "time": slot_row.appointment_time.strftime("%H:%M"),
        "address": clinic["address"],
    }


async def _handle_escalate(
    inp: dict, lead_id: uuid.UUID, clinic_id: uuid.UUID, clinic: dict, db: AsyncSession
) -> dict:
    reason = inp["reason"]
    summary = inp["context_summary"]

    await db.execute(
        update(leads).where(leads.c.id == lead_id).values(conversation_state="ESCALATE")
    )
    await _log_event(db, clinic_id, lead_id, "escalated")
    await db.commit()
    return {"status": "escalated", "reason": reason, "summary": summary}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

async def _log_event(
    db: AsyncSession,
    clinic_id: uuid.UUID,
    lead_id: uuid.UUID,
    event_type: str,
    procedure_category: str | None = None,
    revenue: int = 0,
) -> None:
    now = datetime.now(timezone.utc)
    await db.execute(
        conversation_events.insert().values(
            id=uuid.uuid4(),
            clinic_id=clinic_id,
            lead_id=lead_id,
            event_type=event_type,
            procedure_category=procedure_category,
            channel="whatsapp",
            hour_of_day=now.hour,
            day_of_week=now.weekday(),
            revenue_attributed_inr=revenue,
        )
    )
