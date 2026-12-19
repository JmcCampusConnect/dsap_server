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
    """Canonical notification template name used for all workflow content keys."""

    WORKFLOW = "Workflow Notifications"

    @classmethod
    def all(cls):
        return (cls.WORKFLOW,)


CONTENT_KEY_TEMPLATE_NAMES = {
    NotificationContentKeys.PAYMENT_PENDING: NotificationTemplateNames.WORKFLOW,
    NotificationContentKeys.SUBMITTED: NotificationTemplateNames.WORKFLOW,
    NotificationContentKeys.PAYMENT_VERIFIED: NotificationTemplateNames.WORKFLOW,
    NotificationContentKeys.PAYMENT_ISSUE: NotificationTemplateNames.WORKFLOW,
    NotificationContentKeys.DOCUMENT_REJECTED: NotificationTemplateNames.WORKFLOW,
    NotificationContentKeys.RESUBMITTED: NotificationTemplateNames.WORKFLOW,
    NotificationContentKeys.RETURNED: NotificationTemplateNames.WORKFLOW,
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
        "Your request {request_number} for {service_name} has been submitted on "
        "{action_date} and is awaiting payment verification. Please complete the "
        "payment and submit the challan to the department office."
    ),
    NotificationContentKeys.PAYMENT_VERIFIED: (
        "Payment for your request {request_number} ({service_name}) has been "
        "verified on {action_date}."
    ),
    NotificationContentKeys.PAYMENT_ISSUE: (
        "There is an issue with the payment for your request {request_number} "
        "({service_name}). Remarks: {remarks}. Please contact the department office."
    ),
    NotificationContentKeys.SUBMITTED: (
        "Your request {request_number} for {service_name} has been submitted "
        "successfully on {action_date}."
    ),
    NotificationContentKeys.RESUBMITTED: (
        "Your request {request_number} for {service_name} has been resubmitted "
        "on {action_date}."
    ),
    NotificationContentKeys.DOCUMENT_VERIFIED: (
        "Your document {document_name} for request {request_number} "
        "({service_name}) has been verified."
    ),
    NotificationContentKeys.DOCUMENT_REJECTED: (
        "Your document {document_name} for request {request_number} "
        "({service_name}) requires correction. Remarks: {remarks}. Please update "
        "the document on the student portal."
    ),
    NotificationContentKeys.RETURNED: (
        "Your request {request_number} for {service_name} has been returned for "
        "correction. Remarks: {remarks}. Please update the details on the student portal."
    ),
    NotificationContentKeys.VERIFIED: (
        "Your request {request_number} for {service_name} has been verified on "
        "{action_date}. Previous status: {previous_status}."
    ),
    NotificationContentKeys.PROCESSING: (
        "Your request {request_number} for {service_name} is now being processed "
        "since {action_date}. Previous status: {previous_status}. Remarks: {remarks}."
    ),
    NotificationContentKeys.COMPLETED: (
        "Your request {request_number} for {service_name} has been completed. "
        "Your document will be available on the portal."
    ),
    NotificationContentKeys.ISSUED: (
        "The document for your request {request_number} ({service_name}) has been issued."
    ),
}
