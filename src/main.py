"""FastAPI app, lifespan, router includes."""

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from src.webhooks.twilio_webhook import router as twilio_router
from src.webhooks.slack_webhook import router as slack_router
from src.scheduling.reminders import run_reminder_loop

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Start background reminder loop
    reminder_task = asyncio.create_task(run_reminder_loop())
    logger.info("Reminder background loop started")
    yield
    # Shutdown
    reminder_task.cancel()
    try:
        await reminder_task
    except asyncio.CancelledError:
        pass


app = FastAPI(
    title="Dental Implant Consultation Agent",
    version="1.0.0",
    lifespan=lifespan,
)

app.include_router(twilio_router)
app.include_router(slack_router)


@app.get("/health")
async def health():
    return {"status": "ok"}
