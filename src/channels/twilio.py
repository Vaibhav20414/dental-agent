"""Twilio WhatsApp message sender and signature validation."""

from twilio.rest import Client
from twilio.request_validator import RequestValidator

from src.config import get_settings

_client: Client | None = None
_validator: RequestValidator | None = None


def get_twilio_client() -> Client:
    global _client
    if _client is None:
        s = get_settings()
        _client = Client(s.twilio_account_sid, s.twilio_auth_token)
    return _client


def get_validator() -> RequestValidator:
    global _validator
    if _validator is None:
        _validator = RequestValidator(get_settings().twilio_auth_token)
    return _validator


def validate_twilio_signature(url: str, params: dict, signature: str) -> bool:
    return get_validator().validate(url, params, signature)


async def send_whatsapp_message(to: str, body: str, from_number: str) -> str:
    """Send a WhatsApp message via Twilio. Returns the message SID."""
    client = get_twilio_client()
    message = client.messages.create(
        body=body,
        from_=f"whatsapp:{from_number}",
        to=f"whatsapp:{to}",
    )
    return message.sid
