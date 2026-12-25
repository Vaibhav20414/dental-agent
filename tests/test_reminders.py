"""Test the Celery reminder task with a mocked DB session."""

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from src.tasks.reminders import process_reminders

IST = timezone(timedelta(hours=5, minutes=30))


def _run(hours_from_now: float, reminder_stage: int):
    appt = datetime.now(IST) + timedelta(hours=hours_from_now)
    row = SimpleNamespace(
        id=uuid.uuid4(),
        appointment_date=appt.date(),
        appointment_time=appt.time(),
        reminder_stage=reminder_stage,
        lead_id=uuid.uuid4(),
        clinic_id=uuid.uuid4(),
    )
    db = MagicMock()
    db.execute.return_value.all.return_value = [row]
    db.execute.return_value.scalar_one_or_none.return_value = "+910000000000"
    with patch("src.tasks.reminders._get_sync_session", return_value=db), patch(
        "src.tasks.reminders._send_whatsapp_sync"
    ) as send:
        process_reminders()
    return send


def test_no_reminder_for_past_appointment():
    for stage in (0, 1, 2):
        _run(hours_from_now=-24, reminder_stage=stage).assert_not_called()


def test_two_hour_reminder_uses_india_time():
    _run(hours_from_now=3, reminder_stage=2).assert_not_called()
    send = _run(hours_from_now=1.5, reminder_stage=2)
    send.assert_called_once()
    assert "IST" in send.call_args.kwargs["body"]


def test_reminder_sent_for_upcoming_appointment():
    _run(hours_from_now=40, reminder_stage=0).assert_called_once()
