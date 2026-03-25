from celery import Celery
from src.config import get_settings


def make_celery() -> Celery:
    settings = get_settings()
    app = Celery(
        "dental_agent",
        broker=settings.redis_url,
        backend=settings.redis_url,
        include=["src.tasks.reminders"],
    )
    app.conf.beat_schedule = {
        "process-reminders": {
            "task": "src.tasks.reminders.process_reminders",
            "schedule": 900.0,
        },
        "expire-holds": {
            "task": "src.tasks.reminders.expire_holds",
            "schedule": 300.0,
        },
    }
    app.conf.timezone = "UTC"
    return app


celery_app = make_celery()
