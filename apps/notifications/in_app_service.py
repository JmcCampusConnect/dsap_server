import logging

from django.db import transaction
from django.utils import timezone

from apps.accounts.role_constants import Roles
from apps.accounts.models import User

from .models import InAppNotification, InAppNotificationCategory

logger = logging.getLogger(__name__)


_STUDENT_EVENT_CONTENT = {
    "PAYMENT_VERIFIED": (
        "Under verification",
        "Payment verified",
        "verified your payment",
        InAppNotificationCategory.UPDATE,
        False,
    ),
    "VERIFIED": (
        "Under verification",
        "Request under verification",
        "moved your request into verification",
        InAppNotificationCategory.UPDATE,
        False,
    ),
    "DOCUMENT_VERIFIED": (
        "Under verification",
        "Document verified",
        "verified a document for your request",
        InAppNotificationCategory.UPDATE,
        False,
    ),
    "PROCESSING": (
        "Processing",
        "Request processing",
        "started processing your request",
        InAppNotificationCategory.UPDATE,
        False,
    ),
    "RETURNED": (
        "Returned for correction",
        "Correction required",
        "returned your request for correction",
        InAppNotificationCategory.DIRECT,
        True,
    ),
    "DOCUMENT_REJECTED": (
        "Returned for correction",
        "Document correction required",
        "requested a document correction",
        InAppNotificationCategory.DIRECT,
        True,
    ),
    "PAYMENT_ISSUE": (
        "Payment rejected",
        "Payment rejected",
        "rejected your payment",
        InAppNotificationCategory.DIRECT,
        True,
    ),
    "COMPLETED": (
        "Completed",
        "Request completed",
        "completed your request",
        InAppNotificationCategory.UPDATE,
        False,
    ),
    "ISSUED": (
        "Issued",
        "Document issued",
        "issued your document",
        InAppNotificationCategory.UPDATE,
        False,
    ),
}


def _persist_notifications(recipient_ids, payload):
    try:
        InAppNotification.objects.bulk_create(
            [
                InAppNotification(
                    recipient_id_id=recipient_id,
                    **payload,
                )
                for recipient_id in recipient_ids
            ],
            ignore_conflicts=True,
        )
    except Exception:
        logger.exception(
            "Failed to persist in-app notification event %s",
            payload["event_identifier"],
        )


def _schedule_notifications(recipient_ids, payload):
    recipient_ids = tuple(set(recipient_ids))
    if not recipient_ids:
        return
    transaction.on_commit(
        lambda: _persist_notifications(recipient_ids, payload)
    )


def _event_identifier(content_key, history_obj, request_obj):
    source_id = (
        f"workflow:{history_obj.pk}"
        if history_obj is not None and history_obj.pk is not None
        else f"request:{request_obj.pk}:{request_obj.updated_at.isoformat()}"
    )
    return f"{source_id}:{content_key}"[:100]


def _status_text(request_obj):
    return request_obj.current_status.replace("_", " ").title()


def schedule_in_app_workflow_notification(
    request_obj,
    content_key,
    *,
    history_obj=None,
):
    """Schedule an idempotent inbox item independently of email template delivery."""
    event_identifier = _event_identifier(content_key, history_obj, request_obj)
    service_name = request_obj.service_id.name
    department_name = request_obj.service_id.service_department_id.name
    student = request_obj.student_id
    student_name = student.name or student.user_id.username

    if content_key in {"PAYMENT_PENDING", "SUBMITTED", "RESUBMITTED"}:
        department_users = User.objects.filter(
            service_department_id_id=request_obj.service_id.service_department_id_id,
            role_id__name__in=[
                Roles.SERVICE_DEPT_ADMIN,
                Roles.SERVICE_DEPT_STAFF,
            ],
            is_active=True,
        ).values_list("id", flat=True)
        action = "resubmitted" if content_key == "RESUBMITTED" else "submitted"
        _schedule_notifications(
            department_users,
            {
                "request_id_id": request_obj.pk,
                "event_identifier": event_identifier,
                "category": InAppNotificationCategory.DIRECT,
                "actor_name": student_name[:150],
                "verb": f"{action} a request",
                "title": "Request submitted",
                "status_label": _status_text(request_obj)[:60],
                "message": (
                    f"A {service_name} request ({request_obj.request_number}) "
                    f"was {action} by {student_name}."
                ),
                "requires_action": False,
            },
        )

    if content_key == "SUBMITTED":
        _schedule_student_status(
            request_obj,
            event_identifier,
            department_name,
            "Under verification",
            "Request under verification",
            "submitted your request for verification",
            InAppNotificationCategory.UPDATE,
            False,
        )
        return

    content = _STUDENT_EVENT_CONTENT.get(content_key)
    if content is None:
        return
    status_label, title, verb, category, requires_action = content
    if content_key == "DOCUMENT_REJECTED" and request_obj.current_status != "RETURNED":
        requires_action = False
        category = InAppNotificationCategory.UPDATE

    actor = history_obj.action_by_user_id.username if history_obj else department_name
    remarks = (history_obj.remarks or "").strip() if history_obj else ""
    request_number = request_obj.request_number
    messages = {
        "PAYMENT_VERIFIED": (
            f"Your {service_name} request ({request_number}) is now under "
            f"verification after payment was verified by {actor}."
        ),
        "VERIFIED": (
            f"Your {service_name} request ({request_number}) is now under "
            f"verification by {actor}."
        ),
        "DOCUMENT_VERIFIED": (
            f"Your {service_name} request ({request_number}) is under "
            f"verification after a document was verified by {actor}."
        ),
        "PROCESSING": (
            f"Your {service_name} request ({request_number}) is now being "
            f"processed by {actor}."
        ),
        "RETURNED": (
            f"Your {service_name} request ({request_number}) was returned "
            f"for correction by {actor}."
        ),
        "DOCUMENT_REJECTED": (
            f"A document for your {service_name} request ({request_number}) "
            f"needs correction, as noted by {actor}."
        ),
        "PAYMENT_ISSUE": (
            f"Payment for your {service_name} request ({request_number}) "
            f"was rejected by {actor}."
        ),
        "COMPLETED": (
            f"Your {service_name} request ({request_number}) has been "
            f"completed by {actor}."
        ),
        "ISSUED": (
            f"Your {service_name} request ({request_number}) has been "
            f"issued by {actor}."
        ),
    }
    message = messages[content_key]
    if (
        remarks
        and remarks.casefold() != "offline payment verified."
    ):
        message = f"{message} Reason: {remarks}"

    _schedule_notifications(
        [student.user_id_id],
        {
            "request_id_id": request_obj.pk,
            "event_identifier": event_identifier,
            "category": category,
            "actor_name": actor[:150],
            "verb": verb,
            "title": title,
            "status_label": status_label[:60],
            "message": message,
            "requires_action": requires_action,
        },
    )


def _schedule_student_status(
    request_obj,
    event_identifier,
    actor_name,
    status_label,
    title,
    verb,
    category,
    requires_action,
):
    _schedule_notifications(
        [request_obj.student_id.user_id_id],
        {
            "request_id_id": request_obj.pk,
            "event_identifier": event_identifier,
            "category": category,
            "actor_name": actor_name[:150],
            "verb": verb,
            "title": title,
            "status_label": status_label[:60],
            "message": (
                f"Your {request_obj.service_id.name} request "
                f"({request_obj.request_number}) is now under verification "
                f"by {actor_name}."
            ),
            "requires_action": requires_action,
        },
    )


def mark_request_action_notifications_read(request_obj, *, at=None):
    return InAppNotification.objects.filter(
        recipient_id_id=request_obj.student_id.user_id_id,
        request_id_id=request_obj.pk,
        requires_action=True,
        read_at__isnull=True,
    ).update(read_at=at or timezone.now())
