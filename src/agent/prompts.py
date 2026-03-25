"""System prompt loader with clinic-specific variable injection."""

from pathlib import Path


TEMPLATE_PATH = Path(__file__).resolve().parent.parent.parent / "prompts" / "system_prompt.md"


def load_system_prompt(clinic: dict) -> str:
    """Load system_prompt.md and inject clinic-specific variables."""
    template = TEMPLATE_PATH.read_text(encoding="utf-8")
    variables = {
        "clinic_name": clinic["name"],
        "agent_name": clinic["agent_name"],
        "doctor_name": clinic["doctor_name"],
        "doctor_implant_count": clinic.get("doctor_implant_count", "500+"),
        "clinic_address": clinic["address"],
        "implant_starting_price": clinic.get("implant_starting_price", "₹35,000"),
        "implant_brand": clinic.get("implant_brand", "Nobel Biocare"),
        "clinic_hours": clinic.get("clinic_hours", "Mon–Sat, 9 AM – 7 PM"),
        "emergency_number": clinic.get("emergency_number", ""),
    }
    for key, value in variables.items():
        template = template.replace("{{" + key + "}}", str(value))
    return template
