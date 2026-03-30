"""FastAPI app, lifespan, router includes."""

import logging
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.staticfiles import StaticFiles

from src.observability.logging import setup_logging, get_logger
from src.webhooks.twilio_webhook import router as twilio_router
from src.webhooks.slack_webhook import router as slack_router
from src.webhooks.metrics_webhook import router as metrics_router
from src.webhooks.debug_webhook import router as debug_router
from src.dashboard.router import router as dashboard_router

# Initialise structured JSON logging before anything else
setup_logging()
logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # DB initialisation happens lazily on first request via get_db()
    logger.info("Dental Agent starting up")
    # NOTE: Reminders and slot-hold expiry are handled by the Celery worker.
    # Start the worker with:  celery -A src.tasks.celery_app.celery_app worker --beat -l info
    yield
    logger.info("Dental Agent shutting down")


app = FastAPI(
    title="Dental Implant Consultation Agent",
    version="2.0.0",
    lifespan=lifespan,
)


# ---------------------------------------------------------------------------
# Request logging middleware
# ---------------------------------------------------------------------------

@app.middleware("http")
async def log_requests(request: Request, call_next) -> Response:
    start = time.time()
    response = await call_next(request)
    duration_ms = round((time.time() - start) * 1000, 2)
    req_logger = get_logger("http")
    req_logger.info(
        "request",
        extra={
            "extra": {
                "method": request.method,
                "path": request.url.path,
                "status_code": response.status_code,
                "duration_ms": duration_ms,
            }
        },
    )
    return response


# ---------------------------------------------------------------------------
# Router includes
# ---------------------------------------------------------------------------

app.include_router(twilio_router)
app.include_router(slack_router)
app.include_router(metrics_router)
app.include_router(debug_router)
app.include_router(dashboard_router)


@app.get("/health")
async def health():
    return {"status": "ok"}
