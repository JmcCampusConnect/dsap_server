import logging
from typing import Any

from apps.notifications.models import NotificationTemplate
from apps.workflow.constants import DEFAULT_STATUS_MESSAGES

logger = logging.getLogger(__name__)

DEFAULT_TEMPLATE = {
    "name": "Default Email Template",
    "description": (
        "Default layout used for all student email notifications. "
        "The per-action status text is inserted at {status_message}."
    ),
    "channel": "EMAIL",
    "subject": "Application Update - {request_number}",
    "template_body": (
        "<p>Dear {student_name},</p>\n"
        "<p>{status_message}</p>\n"
        "<p>Track your request: "
        "<a href=\"{portal_url}\">{portal_url}</a></p>\n"
        "<p>Regards,<br/>Controller of Examinations</p>"
    ),
    "status_messages": dict(DEFAULT_STATUS_MESSAGES),
}


def run() -> dict[str, Any]:
    """
    Seed ONE default email template.

    - Does nothing if any template already exists.
    - Admin-managed after initial creation.
    - Safe to run repeatedly.
    """

    print("\nSeeding default notification template...\n")

    existing = NotificationTemplate.objects.count()

    if existing:
        print(
            f"  Templates already exist ({existing}); "
            "skipping default seed."
        )
        return {
            "created": 0,
            "existing": existing,
            "skipped": True,
        }

    template = NotificationTemplate.objects.create(**DEFAULT_TEMPLATE)

    print(f"  Created template: {template.name} (id={template.pk})")

    return {
        "created": 1,
        "existing": 0,
        "skipped": False,
    }
