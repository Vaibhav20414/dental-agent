"""Normalizes channel-specific payloads to an internal format."""

from dataclasses import dataclass


@dataclass
class InboundMessage:
    phone_number: str  # E.164 format, e.g. +919876543210
    body: str
    clinic_twilio_number: str  # The Twilio number that received the message
    channel: str = "whatsapp"


def parse_twilio_payload(form_data: dict) -> InboundMessage:
    """Parse a Twilio webhook form payload into an InboundMessage."""
    raw_from = form_data.get("From", "")
    raw_to = form_data.get("To", "")
    body = form_data.get("Body", "").strip()

    # Twilio WhatsApp numbers come as "whatsapp:+919876543210"
    phone = raw_from.replace("whatsapp:", "")
    twilio_number = raw_to.replace("whatsapp:", "")

    return InboundMessage(
        phone_number=phone,
        body=body,
        clinic_twilio_number=twilio_number,
        channel="whatsapp",
    )
