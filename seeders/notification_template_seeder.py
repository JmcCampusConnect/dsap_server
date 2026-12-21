import logging
from typing import Any

from apps.notifications.models import NotificationChannels, NotificationTemplate
from apps.workflow.constants import NotificationTemplateNames

logger = logging.getLogger(__name__)

DEFAULT_BODY = (
    "<p>Dear {student_name},</p>\n"
    "<p>Your request {request_number} for {service_name} was updated on {action_date}.</p>\n"
    "<p>Current status: {new_status}</p>\n"
    "<p>Previous status: {previous_status}</p>\n"
    "<p>Document: {document_name}</p>\n"
    "<p>Remarks: {remarks}</p>\n"
    "<p>Track your request: <a href=\"{portal_url}\">{portal_url}</a></p>\n"
    "<p>Regards,<br/>Controller of Examinations</p>"
)

DEFAULT_TEMPLATES = (
    {
        "name": NotificationTemplateNames.STUDENT_SUBMISSION,
        "description": "Sent when a student submits an application or payment becomes pending.",
        "subject": "Application received - {request_number}",
    },
    {
        "name": NotificationTemplateNames.PAYMENT_VERIFICATION,
        "description": "Sent after staff verify and confirm an offline payment.",
        "subject": "Payment verified - {request_number}",
    },
    {
        "name": NotificationTemplateNames.PAYMENT_RECORD_ISSUE,
        "description": "Sent when staff identify an issue with a payment record.",
        "subject": "Payment issue - {request_number}",
    },
    {
        "name": NotificationTemplateNames.DOCUMENT_REJECTION,
        "description": "Sent when a submitted document is rejected and needs correction.",
        "subject": "Document correction required - {request_number}",
    },
    {
        "name": NotificationTemplateNames.STUDENT_RESUBMISSION,
        "description": "Sent when a student resubmits an application after making corrections.",
        "subject": "Application resubmitted - {request_number}",
    },
    {
        "name": NotificationTemplateNames.DEPARTMENT_FORM_RETURN,
        "description": "Sent when the department returns an application for correction.",
        "subject": "Application returned - {request_number}",
    },
    {
        "name": NotificationTemplateNames.WORKFLOW,
        "description": "Shared email layout for document verification and later workflow stages.",
        "subject": "Update on your request {request_number} - {new_status}",
    },
)


def _template_values(template: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": template["name"],
        "description": template["description"],
        "channel": NotificationChannels.EMAIL,
        "subject": template["subject"],
        "template_body": DEFAULT_BODY,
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
