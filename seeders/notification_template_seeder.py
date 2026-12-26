import logging
import re
from typing import Any

from apps.notifications.models import NotificationChannels, NotificationTemplate
from apps.workflow.constants import NotificationTemplateNames

logger = logging.getLogger(__name__)

STUDENT_SUBMISSION_BODY = (
    "<p>Dear {student_name},</p>\n"
    "<p>Your request {request_number} for {service_name} has been received on {action_date}.</p>\n"
    "<p>Please visit {dept_office} to collect the payment challan and complete the payment. Your application will be processed once the payment is completed and verified.</p>\n"
    "<p>Remarks: {remarks}</p>\n"
    "<p>Current Status: {new_status}</p>\n"
    "<p>Track your request: <a href=\"{portal_url}\">{portal_url}</a></p>\n"
    "<p>Regards,<br/>Controller of Examinations</p>"
)

PAYMENT_VERIFICATION_BODY = (
    "<p>Dear {student_name},</p>\n"
    "<p>The payment for your request {request_number} for {service_name} has been verified on {action_date}.</p>\n"
    "<p>Remarks: {remarks}</p>\n"
    "<p>Current Status: {new_status}</p>\n"
    "<p>Track your request: <a href=\"{portal_url}\">{portal_url}</a></p>\n"
    "<p>Regards,<br/>Controller of Examinations</p>"
)

PAYMENT_RECORD_ISSUE_BODY = (
    "<p>Dear {student_name},</p>\n"
    "<p>We could not verify the payment for your request {request_number} for {service_name} on {action_date}.</p>\n"
    "<p>Reason: {remarks}</p>\n"
    "<p>Please contact the department office to resolve this payment issue.</p>\n"
    "<p>Current Status: {new_status}</p>\n"
    "<p>Track your request: <a href=\"{portal_url}\">{portal_url}</a></p>\n"
    "<p>Regards,<br/>Controller of Examinations</p>"
)

DOCUMENT_REJECTION_BODY = (
    "<p>Dear {student_name},</p>\n"
    "<p>The document {document_name} submitted for your request {request_number} ({service_name}) requires correction.</p>\n"
    "<p>Reason: {remarks}</p>\n"
    "<p>Please update the document on the student portal and resubmit your application.</p>\n"
    "<p>Current Status: {new_status}</p>\n"
    "<p>Track your request: <a href=\"{portal_url}\">{portal_url}</a></p>\n"
    "<p>Regards,<br/>Controller of Examinations</p>"
)

STUDENT_RESUBMISSION_BODY = (
    "<p>Dear {student_name},</p>\n"
    "<p>Your request {request_number} for {service_name} has been resubmitted on {action_date} and is now back in the verification queue.</p>\n"
    "<p>Remarks: {remarks}</p>\n"
    "<p>Current Status: {new_status}</p>\n"
    "<p>Track your request: <a href=\"{portal_url}\">{portal_url}</a></p>\n"
    "<p>Regards,<br/>Controller of Examinations</p>"
)

DEPARTMENT_FORM_RETURN_BODY = (
    "<p>Dear {student_name},</p>\n"
    "<p>Your request {request_number} for {service_name} has been returned for correction.</p>\n"
    "<p>Reason: {remarks}</p>\n"
    "<p>Please update the details on the student portal and resubmit your application.</p>\n"
    "<p>Current Status: {new_status}</p>\n"
    "<p>Track your request: <a href=\"{portal_url}\">{portal_url}</a></p>\n"
    "<p>Regards,<br/>Controller of Examinations</p>"
)

WORKFLOW_BODY = (
    "<p>Dear {student_name},</p>\n"
    "<p>[[SUBMITTED]]</p>\n"
    "<p>Subject: Application received - {request_number}</p>\n"
    "<p>Your request {request_number} for {service_name} has been submitted successfully on {action_date}.</p>\n"
    "<p>[[PAYMENT_PENDING]]</p>\n"
    "<p>Subject: Payment pending - {request_number}</p>\n"
    "<p>Your request {request_number} for {service_name} has been submitted on {action_date} and is awaiting payment verification. Please complete the payment and submit the challan to the department office.</p>\n"
    "<p>[[PAYMENT_VERIFIED]]</p>\n"
    "<p>Subject: Payment verified - {request_number}</p>\n"
    "<p>Payment for your request {request_number} ({service_name}) has been verified on {action_date}.</p>\n"
    "<p>[[PAYMENT_ISSUE]]</p>\n"
    "<p>Subject: Payment issue - {request_number}</p>\n"
    "<p>There is an issue with the payment for your request {request_number} ({service_name}). Please contact the department office.</p>\n"
    "<p>[[DOCUMENT_REJECTED]]</p>\n"
    "<p>Subject: Document correction required - {request_number}</p>\n"
    "<p>Your document {document_name} for request {request_number} ({service_name}) requires correction. Please update the document on the student portal.</p>\n"
    "<p>[[DOCUMENT_VERIFIED]]</p>\n"
    "<p>Subject: Document verified - {request_number}</p>\n"
    "<p>Your document {document_name} for request {request_number} ({service_name}) has been verified.</p>\n"
    "<p>[[RESUBMITTED]]</p>\n"
    "<p>Subject: Application resubmitted - {request_number}</p>\n"
    "<p>Your request {request_number} for {service_name} has been resubmitted on {action_date}.</p>\n"
    "<p>[[RETURNED]]</p>\n"
    "<p>Subject: Application returned - {request_number}</p>\n"
    "<p>Your request {request_number} for {service_name} has been returned for correction. Please update the details on the student portal.</p>\n"
    "<p>[[VERIFIED]]</p>\n"
    "<p>Subject: Request verified - {request_number}</p>\n"
    "<p>Your request {request_number} for {service_name} has been verified on {action_date}.</p>\n"
    "<p>[[PROCESSING]]</p>\n"
    "<p>Subject: Request processing - {request_number}</p>\n"
    "<p>Your request {request_number} for {service_name} is now being processed since {action_date}.</p>\n"
    "<p>[[COMPLETED]]</p>\n"
    "<p>Subject: Request completed - {request_number}</p>\n"
    "<p>Your request {request_number} for {service_name} has been completed successfully. Please visit the Controller of Examinations Office to collect your document.</p>\n"    "<p>[[ISSUED]]</p>\n"
    "<p>Subject: Document issued - {request_number}</p>\n"
    "<p>The document for your request {request_number} ({service_name}) has been issued.</p>\n"
    "<p>Remarks: {remarks}</p>\n"
    "<p>Current Status: {new_status}</p>\n"
    "<p>Track your request: <a href=\"{portal_url}\">{portal_url}</a></p>\n"
    "<p>Regards,<br/>Controller of Examinations</p>"
)

DEFAULT_TEMPLATES = (
    {
        "name": NotificationTemplateNames.STUDENT_SUBMISSION,
        "description": "Sent when a student submits an application or payment becomes pending.",
        "subject": "Application Received - {request_number}",
        "template_body": STUDENT_SUBMISSION_BODY,
    },
    {
        "name": NotificationTemplateNames.PAYMENT_VERIFICATION,
        "description": "Sent after staff verify and confirm an offline payment.",
        "subject": "Payment Verified - {request_number}",
        "template_body": PAYMENT_VERIFICATION_BODY,
    },
    {
        "name": NotificationTemplateNames.PAYMENT_RECORD_ISSUE,
        "description": "Sent when staff identify an issue with a payment record.",
        "subject": "Payment Issue - {request_number}",
        "template_body": PAYMENT_RECORD_ISSUE_BODY,
    },
    {
        "name": NotificationTemplateNames.DOCUMENT_REJECTION,
        "description": "Sent when a submitted document is rejected and needs correction.",
        "subject": "Document Correction Required - {request_number}",
        "template_body": DOCUMENT_REJECTION_BODY,
    },
    {
        "name": NotificationTemplateNames.STUDENT_RESUBMISSION,
        "description": "Sent when a student resubmits an application after making corrections.",
        "subject": "Application Resubmitted - {request_number}",
        "template_body": STUDENT_RESUBMISSION_BODY,
    },
    {
        "name": NotificationTemplateNames.DEPARTMENT_FORM_RETURN,
        "description": "Sent when the department returns an application for correction.",
        "subject": "Application Returned - {request_number}",
        "template_body": DEPARTMENT_FORM_RETURN_BODY,
    },
    {
        "name": NotificationTemplateNames.WORKFLOW,
        "description": "Shared email layout for workflow Status notifications.",
        "subject": "Update On Your Request {request_number} - {new_status}",
        "template_body": WORKFLOW_BODY,
    },
)

def _template_values(template: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": template["name"],
        "description": template["description"],
        "channel": NotificationChannels.EMAIL,
        "subject": template["subject"],
        "template_body": template["template_body"],
        "is_active": True,
    }


def run() -> dict[str, Any]:

    """Create missing default templates for each canonical unique name."""
    print("\nSeeding notification templates by name...\n")

    created = 0
    for template_data in DEFAULT_TEMPLATES:
        name = template_data["name"]
        existing_template = NotificationTemplate.objects.filter(
            channel=NotificationChannels.EMAIL,
            name=name,
        ).first()
        if existing_template:
            if (
                name == NotificationTemplateNames.WORKFLOW
                and "{status_message}" in existing_template.template_body
                and not re.search(
                    r"\[\[[A-Z_]+\]\]", existing_template.template_body
                )
            ):
                existing_template.template_body = WORKFLOW_BODY
                existing_template.save(update_fields=["template_body"])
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
