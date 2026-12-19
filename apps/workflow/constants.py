"""
Workflow constants and system-wide choices for DASP.
Single Source of Truth for action types and workflow allowed actions.
"""

class WorkflowStepKinds:
    PAYMENT_VERIFY = "PAYMENT_VERIFY"
    VERIFICATION = "VERIFICATION"
    PROCESSING = "PROCESSING"
    COMPLETION = "COMPLETION"
    ISSUANCE = "ISSUANCE"
    CUSTOM = "CUSTOM"

    @classmethod
    def all(cls):
        return [
            cls.PAYMENT_VERIFY,
            cls.VERIFICATION,
            cls.PROCESSING,
            cls.COMPLETION,
            cls.ISSUANCE,
            cls.CUSTOM,
        ]


class AllowedActions:
    PAYMENT_VERIFY = "PAYMENT_VERIFY"
    CONFIRM_PAYMENT = "CONFIRM_PAYMENT"
    REJECT_PAYMENT = "REJECT_PAYMENT"
    RETURN = "RETURN"
    FORWARD = "FORWARD"
    COMPLETE = "COMPLETE"
    ISSUE = "ISSUE"

    @classmethod
    def all(cls):
        return [
            cls.CONFIRM_PAYMENT,
            cls.REJECT_PAYMENT,
            cls.RETURN,
            cls.FORWARD,
            cls.COMPLETE,
            cls.ISSUE,
        ]


ALLOWED_ACTION_CHOICES = [
    (AllowedActions.CONFIRM_PAYMENT, "Confirm Payment"),
    (AllowedActions.REJECT_PAYMENT, "Reject Payment"),
    (AllowedActions.RETURN, "Return for Revision"),
    (AllowedActions.FORWARD, "Forward to Next Step"),
    (AllowedActions.COMPLETE, "Mark as Completed"),
    (AllowedActions.ISSUE, "Issue"),
]


def configure_role_action(
    role_name,
    actions,
    step_name=None,
    step_order=None,
    total_steps=None,
    step_kind=None,
):
    """Keep valid actions and enforce the final stages by their workflow position."""
    valid_actions = []
    for action in actions or []:
        if action in AllowedActions.all() and action not in valid_actions:
            valid_actions.append(action)

    normalized_name = (step_name or "").strip().casefold()
    normalized_kind = (step_kind or "").strip().upper()
    if normalized_kind == WorkflowStepKinds.PAYMENT_VERIFY:
        return [AllowedActions.CONFIRM_PAYMENT, AllowedActions.REJECT_PAYMENT]
    if normalized_kind == WorkflowStepKinds.ISSUANCE or normalized_name == "document issuance & delivery" or (
        total_steps is not None and total_steps >= 4 and step_order == total_steps
    ):
        return [AllowedActions.ISSUE]
    if normalized_kind == WorkflowStepKinds.COMPLETION or normalized_name == "service completion" or (
        total_steps is not None and total_steps >= 4 and step_order == total_steps - 1
    ):
        return [AllowedActions.COMPLETE]
    if normalized_kind == WorkflowStepKinds.VERIFICATION or normalized_name in {
        "document & record verification",
        "document verification",
    }:
        return [
            AllowedActions.RETURN,
            AllowedActions.FORWARD,
        ]

    valid_actions = [
        action for action in valid_actions
        if action not in {AllowedActions.COMPLETE, AllowedActions.ISSUE}
    ]
    if role_name == "SERVICE_DEPT_STAFF" and AllowedActions.FORWARD not in valid_actions:
        valid_actions.append(AllowedActions.FORWARD)
    return valid_actions


class RequestStatuses:
    DRAFT = "DRAFT"
    PAYMENT_PENDING = "PAYMENT_PENDING"
    PAYMENT_ISSUE = "PAYMENT_ISSUE"
    SUBMITTED = "SUBMITTED"
    VERIFIED = "VERIFIED"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    ISSUED = "ISSUED"
    RETURNED = "RETURNED"


class NotificationContentKeys:
    """Content keys selecting the status-message text for one performed action."""

    PAYMENT_PENDING = "PAYMENT_PENDING"
    PAYMENT_VERIFIED = "PAYMENT_VERIFIED"
    PAYMENT_ISSUE = "PAYMENT_ISSUE"
    SUBMITTED = "SUBMITTED"
    RESUBMITTED = "RESUBMITTED"
    DOCUMENT_VERIFIED = "DOCUMENT_VERIFIED"
    DOCUMENT_REJECTED = "DOCUMENT_REJECTED"
    RETURNED = "RETURNED"
    VERIFIED = "VERIFIED"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    ISSUED = "ISSUED"

    LABELS = {
        PAYMENT_PENDING: "Payment pending",
        PAYMENT_VERIFIED: "Payment verified",
        PAYMENT_ISSUE: "Payment issue",
        SUBMITTED: "Submitted",
        RESUBMITTED: "Resubmitted",
        DOCUMENT_VERIFIED: "Document verified",
        DOCUMENT_REJECTED: "Document rejected",
        RETURNED: "Returned for correction",
        VERIFIED: "Verified",
        PROCESSING: "Processing",
        COMPLETED: "Completed",
        ISSUED: "Issued",
    }

    @classmethod
    def all(cls):
        return (
            cls.PAYMENT_PENDING,
            cls.PAYMENT_VERIFIED,
            cls.PAYMENT_ISSUE,
            cls.SUBMITTED,
            cls.RESUBMITTED,
            cls.DOCUMENT_VERIFIED,
            cls.DOCUMENT_REJECTED,
            cls.RETURNED,
            cls.VERIFIED,
            cls.PROCESSING,
            cls.COMPLETED,
            cls.ISSUED,
        )

    @classmethod
    def choices(cls):
        return [(key, cls.LABELS[key]) for key in cls.all()]

    @classmethod
    def label_for(cls, key):
        return cls.LABELS.get(key, key)


class NotificationTemplateNames:
    """Canonical unique template names used to route notification content keys."""

    STUDENT_SUBMISSION = "Student Submission / Payment Pending"
    PAYMENT_VERIFICATION = "Payment Verification"
    PAYMENT_RECORD_ISSUE = "Payment Record Issue"
    DOCUMENT_REJECTION = "Document Rejection"
    STUDENT_RESUBMISSION = "Student Correction and Resubmission"
    DEPARTMENT_FORM_RETURN = "Department Form Return"
    WORKFLOW = "Workflow Notifications"

    @classmethod
    def all(cls):
        return (
            cls.STUDENT_SUBMISSION,
            cls.PAYMENT_VERIFICATION,
            cls.PAYMENT_RECORD_ISSUE,
            cls.DOCUMENT_REJECTION,
            cls.STUDENT_RESUBMISSION,
            cls.DEPARTMENT_FORM_RETURN,
            cls.WORKFLOW,
        )


CONTENT_KEY_TEMPLATE_NAMES = {
    NotificationContentKeys.PAYMENT_PENDING: NotificationTemplateNames.STUDENT_SUBMISSION,
    NotificationContentKeys.SUBMITTED: NotificationTemplateNames.STUDENT_SUBMISSION,
    NotificationContentKeys.PAYMENT_VERIFIED: NotificationTemplateNames.PAYMENT_VERIFICATION,
    NotificationContentKeys.PAYMENT_ISSUE: NotificationTemplateNames.PAYMENT_RECORD_ISSUE,
    NotificationContentKeys.DOCUMENT_REJECTED: NotificationTemplateNames.DOCUMENT_REJECTION,
    NotificationContentKeys.RESUBMITTED: NotificationTemplateNames.STUDENT_RESUBMISSION,
    NotificationContentKeys.RETURNED: NotificationTemplateNames.DEPARTMENT_FORM_RETURN,
    NotificationContentKeys.DOCUMENT_VERIFIED: NotificationTemplateNames.WORKFLOW,
    NotificationContentKeys.VERIFIED: NotificationTemplateNames.WORKFLOW,
    NotificationContentKeys.PROCESSING: NotificationTemplateNames.WORKFLOW,
    NotificationContentKeys.COMPLETED: NotificationTemplateNames.WORKFLOW,
    NotificationContentKeys.ISSUED: NotificationTemplateNames.WORKFLOW,
}


# Single source for the fallback status text used when a template has no
# (or an empty) entry for a content key, and for the seeded default template.
DEFAULT_STATUS_MESSAGES = {
    NotificationContentKeys.PAYMENT_PENDING: (
        "Dear {student_name}, your request {request_number} for {service_name} "
        "has been submitted on {action_date} and is awaiting payment verification. "
        "Current status: {new_status}. Please complete the payment and submit the "
        "challan to the department office. Track your request: {portal_url}"
    ),
    NotificationContentKeys.PAYMENT_VERIFIED: (
        "Dear {student_name}, payment for your request {request_number} "
        "({service_name}) has been verified on {action_date}. "
        "Current status: {new_status}. Track your request: {portal_url}"
    ),
    NotificationContentKeys.PAYMENT_ISSUE: (
        "Dear {student_name}, there is an issue with the payment for your request "
        "{request_number} ({service_name}). Current status: {new_status}. "
        "Remarks: {remarks} Please contact the department office. "
        "Track your request: {portal_url}"
    ),
    NotificationContentKeys.SUBMITTED: (
        "Dear {student_name}, your request {request_number} for {service_name} "
        "has been submitted successfully on {action_date}. "
        "Current status: {new_status}. Track your request: {portal_url}"
    ),
    NotificationContentKeys.RESUBMITTED: (
        "Dear {student_name}, your request {request_number} for {service_name} "
        "has been resubmitted on {action_date}. Current status: {new_status}. "
        "Track your request: {portal_url}"
    ),
    NotificationContentKeys.DOCUMENT_VERIFIED: (
        "Dear {student_name}, your document {document_name} for request "
        "{request_number} ({service_name}) has been verified. "
        "Current status: {new_status}. Track your request: {portal_url}"
    ),
    NotificationContentKeys.DOCUMENT_REJECTED: (
        "Dear {student_name}, your document {document_name} for request "
        "{request_number} ({service_name}) requires correction. "
        "Remarks: {remarks} Current status: {new_status}. "
        "Please update the document on the student portal: {portal_url}"
    ),
    NotificationContentKeys.RETURNED: (
        "Dear {student_name}, your request {request_number} for {service_name} "
        "has been returned for correction. Current status: {new_status}. "
        "Remarks: {remarks} Please update the details on the student portal: {portal_url}"
    ),
    NotificationContentKeys.VERIFIED: (
        "Dear {student_name}, your request {request_number} for {service_name} "
        "has been verified. Status changed from {previous_status} to {new_status} "
        "on {action_date}. Track your request: {portal_url}"
    ),
    NotificationContentKeys.PROCESSING: (
        "Dear {student_name}, your request {request_number} for {service_name} "
        "is now being processed. Status changed from {previous_status} to "
        "{new_status} on {action_date}. Remarks: {remarks} "
        "Track your request: {portal_url}"
    ),
    NotificationContentKeys.COMPLETED: (
        "Dear {student_name}, your request {request_number} for {service_name} "
        "has been completed. Current status: {new_status}. "
        "Your document will be available on the portal: {portal_url}"
    ),
    NotificationContentKeys.ISSUED: (
        "Dear {student_name}, the document for your request {request_number} "
        "({service_name}) has been issued. Current status: {new_status}. "
        "View your application: {portal_url}"
    ),
}
