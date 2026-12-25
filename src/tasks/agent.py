"""Celery task for processing inbound WhatsApp messages.

Guarantees:
  - Durable: queued in Redis, survives server crashes
  - Idempotent: job_id checked at task start; completed jobs are no-ops on retry
  - Retryable: max 3 attempts, 60 s apart
  - acks_late=True: message not ACKed until task completes (no loss on worker crash)
  - DLQ: on permanent failure, job is marked dead + Slack alert sent
"""

import asyncio
import logging
import traceback
import uuid
from celery.exceptions import MaxRetriesExceededError

from sqlalchemy import select, update

from src.agent.engine import run_agent
from src.approval.router import should_auto_send
from src.approval.slack import send_draft_for_approval, send_escalation_alert
from src.channels.twilio import send_whatsapp_message
from src.database import get_session, reset_engine
from src.models import clinics, conversations, leads
from src.tasks.celery_app import celery_app
from src.tasks.job_store import get_job, mark_completed, mark_dead, mark_failed, mark_running

logger = logging.getLogger(__name__)

TASK_NAME = "src.tasks.agent.process_inbound_message"


async def _load_clinic(lead_id: uuid.UUID) -> dict:
    async with get_session() as db:
        clinic_id_row = await db.execute(
            select(leads.c.clinic_id).where(leads.c.id == lead_id)
        )
        clinic_id = clinic_id_row.scalar_one()
        clinic_row = await db.execute(
            select(clinics).where(clinics.c.id == clinic_id)
        )
        return dict(clinic_row.mappings().one())


async def _hold_latest_reply(lead_id: uuid.UUID, db) -> None:
    """Flag the newest reply as held: staff never got it, so the patient hasn't either."""
    latest = (
        select(conversations.c.id)
        .where(conversations.c.lead_id == lead_id)
        .where(conversations.c.role == "assistant")
        .order_by(conversations.c.created_at.desc())
        .limit(1)
        .scalar_subquery()
    )
    await db.execute(
        update(conversations).where(conversations.c.id == latest).values(approval_status="held")
    )


async def _async_process(
    job_id: uuid.UUID,
    lead_id: uuid.UUID,
    message_body: str,
    phone_number: str,
    turn_count: int,
) -> None:
    # ------------------------------------------------------------------ #
    # Phase 1: idempotency check + claim the job                         #
    # ------------------------------------------------------------------ #
    async with get_session() as db:
        job = await get_job(job_id, db)
        if job is None:
            # Job row missing (e.g. race at startup) — safe to proceed
            logger.warning("Job %s not found in DB, proceeding anyway", job_id)
        elif job["status"] == "completed":
            logger.info("Job %s already completed — skipping (idempotent retry)", job_id)
            return
        await mark_running(job_id, db)
        await db.commit()

    clinic = await _load_clinic(lead_id)
    trace_id = str(job_id)

    # ------------------------------------------------------------------ #
    # Phase 2: run agent + route response                                #
    # ------------------------------------------------------------------ #
    try:
        async with get_session() as db:
            agent_response = await run_agent(lead_id, message_body, db)

        async with get_session() as db:
            if agent_response.should_escalate:
                try:
                    await send_escalation_alert(
                        clinic=clinic,
                        phone_number=phone_number,
                        agent_text=agent_response.text,
                        lead_id=lead_id,
                        trace_id=trace_id,
                    )
                except Exception:
                    logger.error(
                        "Slack escalation alert failed — reply held",
                        exc_info=True,
                        extra={"extra": {"trace_id": trace_id, "lead_id": str(lead_id)}},
                    )
                    await _hold_latest_reply(lead_id, db)
            else:
                auto_send, _confidence = should_auto_send(
                    response_text=agent_response.text,
                    tool_calls_made=agent_response.tool_calls_made or [],
                    conversation_turn=turn_count + 1,
                )
                if not auto_send:
                    try:
                        await send_draft_for_approval(
                            clinic=clinic,
                            phone_number=phone_number,
                            patient_message=message_body,
                            agent_draft=agent_response.text,
                            lead_id=lead_id,
                            trace_id=trace_id,
                        )
                    except Exception:
                        # Never send an unapproved draft: hold it and flag it on the dashboard
                        logger.error(
                            "Slack draft failed — reply held, not sent",
                            exc_info=True,
                            extra={"extra": {"trace_id": trace_id, "lead_id": str(lead_id)}},
                        )
                        await _hold_latest_reply(lead_id, db)
                else:
                    sid = await send_whatsapp_message(
                        to=phone_number,
                        body=agent_response.text,
                        from_number=clinic["twilio_number"],
                    )
                    logger.info(
                        "whatsapp_sent",
                        extra={"extra": {"trace_id": trace_id, "twilio_sid": sid, "phone": phone_number}},
                    )
                    await db.execute(
                        update(conversations)
                        .where(conversations.c.lead_id == lead_id)
                        .where(conversations.c.role == "assistant")
                        .where(conversations.c.approval_status == "pending")
                        .values(approval_status="auto_sent")
                    )

            await mark_completed(job_id, db)
            await db.commit()

    except Exception:
        error_text = traceback.format_exc()
        async with get_session() as db:
            await mark_failed(job_id, error_text, db)
            await db.commit()
        raise


async def _handle_dead(job_id: uuid.UUID, error_text: str) -> None:
    """Mark job permanently dead and send Slack DLQ alert."""
    await mark_dead(job_id, error_text)

    # Slack alert — best-effort, don't let this block or raise
    try:
        from src.tasks.job_store import get_job
        from src.approval.slack import send_escalation_alert
        from src.config import get_settings

        async with get_session() as db:
            job = await get_job(job_id, db)

        if job and job.get("lead_id"):
            async with get_session() as db:
                clinic_id_row = await db.execute(
                    select(leads.c.clinic_id).where(leads.c.id == job["lead_id"])
                )
                clinic_id = clinic_id_row.scalar_one_or_none()
                if clinic_id:
                    clinic_row = await db.execute(
                        select(clinics).where(clinics.c.id == clinic_id)
                    )
                    clinic = dict(clinic_row.mappings().one())
                    await send_escalation_alert(
                        clinic=clinic,
                        phone_number=job.get("payload", {}).get("phone_number", "unknown"),
                        agent_text=(
                            f"⚠️ Dead job {job_id}\n"
                            f"Lead: {job['lead_id']}\n"
                            f"Error: {error_text[-500:]}"
                        ),
                        lead_id=job["lead_id"],
                    )
    except Exception:
        logger.exception("Failed to send DLQ Slack alert for job %s", job_id)


@celery_app.task(
    name=TASK_NAME,
    bind=True,
    max_retries=3,
    default_retry_delay=60,
    acks_late=True,
)
def process_inbound_message(
    self,
    job_id_str: str,
    lead_id_str: str,
    message_body: str,
    phone_number: str,
    turn_count: int,
) -> None:
    """Process one inbound WhatsApp message end-to-end."""
    job_id = uuid.UUID(job_id_str)
    lead_id = uuid.UUID(lead_id_str)
    logger.info(
        "task_start",
        extra={"extra": {"trace_id": job_id_str, "lead_id": lead_id_str, "attempt": self.request.retries + 1}},
    )
    reset_engine()  # ensure fresh asyncpg engine + event loop on every task invocation
    try:
        asyncio.run(_async_process(job_id, lead_id, message_body, phone_number, turn_count))
    except Exception as exc:
        logger.exception(
            "process_inbound_message failed (attempt %d) for job %s",
            self.request.retries + 1,
            job_id_str,
            extra={"extra": {"trace_id": job_id_str}},
        )
        try:
            raise self.retry(exc=exc)
        except MaxRetriesExceededError:
            logger.error("Job %s exhausted all retries — sending to DLQ", job_id_str)
            reset_engine()
            asyncio.run(_handle_dead(job_id, traceback.format_exc()))
