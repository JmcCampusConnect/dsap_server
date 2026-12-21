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
    """Content keys selecting the notification template for one performed action."""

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


