import logging
from typing import Any

from apps.notifications.models import NotificationChannels, NotificationTemplate
from apps.workflow.constants import (
    DEFAULT_STATUS_MESSAGES,
    NotificationContentKeys,
    NotificationTemplateNames,
)

logger = logging.getLogger(__name__)

DEFAULT_BODY = (
    "<p>Dear {student_name},</p>\n"
    "<p>{status_message}</p>\n"
    "<p>Current status: {new_status}</p>\n"
    "<p>Track your request: "
    "<a href=\"{portal_url}\">{portal_url}</a></p>\n"
    "<p>Regards,<br/>Controller of Examinations</p>"
)

DEFAULT_TEMPLATES = (
    {
        "name": NotificationTemplateNames.WORKFLOW,
        "description": "Shared email layout for all workflow status notifications.",
        "subject": "Update on your request {request_number} - {new_status}",
        "content_keys": NotificationContentKeys.all(),
    },
)


def _template_values(template: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": template["name"],
        "description": template["description"],
        "channel": NotificationChannels.EMAIL,
        "subject": template["subject"],
        "template_body": DEFAULT_BODY,
        "status_messages": {
            key: DEFAULT_STATUS_MESSAGES[key] for key in template["content_keys"]
        },
        "is_active": True,
    }


def run() -> dict[str, Any]:
    """Create missing default templates for each canonical unique name."""
    print("\nSeeding notification templates by name...\n")

    created = 0
    for template_data in DEFAULT_TEMPLATES:
        name = template_data["name"]
        if NotificationTemplate.objects.filter(
            channel=NotificationChannels.EMAIL,
            name=name,
        ).exists():
            continue

        template = NotificationTemplate.objects.create(**_template_values(template_data))
        created += 1
        print(f"  Created {template.name} (id={template.pk})")

    existing = NotificationTemplate.objects.count()
    skipped = created == 0
    if skipped:
        print("  All named templates already exist; no changes made.")

    return {
        "created": created,
        "existing": existing,
        "skipped": skipped,
    }
