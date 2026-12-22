"""
Central Registry of Notification Placeholders and Sample Context.
"""

from apps.workflow.constants import NotificationContentKeys


FALLBACK_STATUS_MESSAGE = (
    "Your request {request_number} for {service_name} "
    "has been updated on {action_date}."
)

STATUS_MESSAGE_TEMPLATES = {
    NotificationContentKeys.SUBMITTED: (
        "Your request {request_number} for {service_name} has been submitted "
        "successfully on {action_date}."
    ),
    NotificationContentKeys.PAYMENT_PENDING: (
        "Your request {request_number} for {service_name} has been submitted on "
        "{action_date} and is awaiting payment verification. Please complete "
        "the payment and submit the challan to the department office."
    ),
    NotificationContentKeys.PAYMENT_VERIFIED: (
        "Payment for your request {request_number} ({service_name}) has been "
        "verified on {action_date}."
    ),
    NotificationContentKeys.PAYMENT_ISSUE: (
        "There is an issue with the payment for your request {request_number} "
        "({service_name}). Please contact the department office."
    ),
    NotificationContentKeys.DOCUMENT_REJECTED: (
        "Your document {document_name} for request {request_number} "
        "({service_name}) requires correction. Please update the document on "
        "the student portal."
    ),
    NotificationContentKeys.DOCUMENT_VERIFIED: (
        "Your document {document_name} for request {request_number} "
        "({service_name}) has been verified."
    ),
    NotificationContentKeys.RESUBMITTED: (
        "Your request {request_number} for {service_name} has been resubmitted "
        "on {action_date}."
    ),
    NotificationContentKeys.RETURNED: (
        "Your request {request_number} for {service_name} has been returned "
        "for correction. Please update the details on the student portal."
    ),
    NotificationContentKeys.VERIFIED: (
        "Your request {request_number} for {service_name} has been verified "
        "on {action_date}."
    ),
    NotificationContentKeys.PROCESSING: (
        "Your request {request_number} for {service_name} is now being "
        "processed since {action_date}."
    ),
    NotificationContentKeys.COMPLETED: (
        "Your request {request_number} for {service_name} has been completed. "
        "Your document will be available on the portal."
    ),
    NotificationContentKeys.ISSUED: (
        "The document for your request {request_number} ({service_name}) "
        "has been issued."
    ),
}


def get_status_message(content_key: str, context: dict[str, str]) -> str:
    template = STATUS_MESSAGE_TEMPLATES.get(content_key, FALLBACK_STATUS_MESSAGE)
    return template.format_map(context)


SUPPORTED_PLACEHOLDERS = {
    "student_name": {
        "description": "Student's full registered name",
        "sample": "Mohamed Jainul Haneef M I",
        "required": False,
    },
    "request_number": {
        "description": "Unique service request tracking number",
        "sample": "REQ-2026-0001",
        "required": True,
    },
    "service_name": {
        "description": "Name of the requested service",
        "sample": "Transcript Certificate",
        "required": False,
    },
    "action_date": {
        "description": "Date and time of the event / workflow action",
        "sample": "18 Dec 2026, 19:01 UTC",
        "required": False,
    },
    "new_status": {
        "description": "Application status after the current transition",
        "sample": "Payment Pending",
        "required": False,
    },

    "status_message": {
        "description": "Automatically filled from the request status",
        "sample": "Your request REQ-2026-0001 for Transcript Certificate has been submitted successfully on 18 Dec 2026, 19:01 UTC.",
        "required": True,
    },
    "previous_status": {
        "description": "Application status before the current transition",
        "sample": "Submitted",
        "required": False,
    },
    "document_name": {
        "description": "Name of the document being verified or rejected (blank for other actions)",
        "sample": "Community Certificate",
        "required": False,
    },
    "remarks": {
        "description": "Staff remarks, comments, or reason for return/rejection",
        "sample": "All required documents verified successfully.",
        "required": False,
    },
    "portal_url": {
        "description": "Direct link to view request on the student portal",
        "sample": "http://localhost:5173/requests/my/1",
        "required": False,
    },
}


def get_sample_context() -> dict[str, str]:
    """Return dictionary of sample values for template preview and testing."""
    return {k: v["sample"] for k, v in SUPPORTED_PLACEHOLDERS.items()}
