from celery import Celery
from kombu import Exchange, Queue

from src.config import get_settings


def make_celery() -> Celery:
    settings = get_settings()
    app = Celery(
        "dental_agent",
        broker=settings.redis_url,
        backend=settings.redis_url,
        include=["src.tasks.reminders", "src.tasks.agent"],
    )

    # Queues: default for live tasks, dead_letter for permanently failed ones
    default_exchange = Exchange("default", type="direct")
    dlq_exchange = Exchange("dead_letter", type="direct")
    app.conf.task_queues = (
        Queue("default", default_exchange, routing_key="default"),
        Queue("dead_letter", dlq_exchange, routing_key="dead_letter"),
    )
    app.conf.task_default_queue = "default"
    app.conf.task_default_exchange = "default"
    app.conf.task_default_routing_key = "default"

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

    # Reject (not ack) on worker hard crash so broker re-queues the message
    app.conf.task_reject_on_worker_lost = True

    return app


celery_app = make_celery()
