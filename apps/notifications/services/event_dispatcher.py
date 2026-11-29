"""
Event Dispatcher Service.
Coordinates template lookup, recipient resolution, rendering, database idempotency,
transaction-safe email dispatch, failure recording, and manual retries.
"""

import logging
import re
from typing import Any

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.audit.models import AuditLog
from apps.notifications.models import (
    Notification,
    NotificationChannels,
    NotificationStatuses,
    NotificationTemplate,
)
from apps.workflow.constants import MANDATORY_EVENT_CODES
from .email_dispatcher import send_email
from .recipient_resolver import (
    ResolvedRecipient,
    resolve_request_recipient,
    resolve_test_recipient,
)
from .template_renderer import html_to_plain_text, render_template

logger = logging.getLogger(__name__)

MAX_RETRIES = 3


def build_event_context(
    request_obj,
    recipient: ResolvedRecipient,
    extra_context: dict[str, Any] | None = None,
) -> dict[str, str]:
    """Build approved context dictionary for template rendering."""
    extra = extra_context or {}
    now = timezone.now()
    action_date_str = now.strftime("%Y-%m-%d %H:%M UTC")

    frontend_base = getattr(settings, "FRONTEND_URL", "http://localhost:5173").rstrip("/")
    if request_obj and getattr(request_obj, "id", None):
        portal_url = f"{frontend_base}/requests/my/{request_obj.id}"
    else:
        portal_url = frontend_base

    service_name = ""
    if request_obj and getattr(request_obj, "service_id", None):
        service_name = getattr(request_obj.service_id, "name", "")

    req_num = getattr(request_obj, "request_number", "") if request_obj else "TEST-REQ"
    current_status = getattr(request_obj, "current_status", "") if request_obj else "ACTIVE"

    return {
        "student_name": recipient.student_name or "",
        "register_number": recipient.register_number or "",
        "request_number": req_num,
        "service_name": service_name,
        "previous_status": str(extra.get("previous_status", "")),
        "new_status": str(extra.get("new_status", current_status)),
        "remarks": str(extra.get("remarks", "")),
        "action_date": str(extra.get("action_date", action_date_str)),
        "portal_url": portal_url,
    }


def dispatch_notification(
    event_code: str,
    request_obj=None,
    event_identifier: str | None = None,
    extra_context: dict[str, Any] | None = None,
    is_test: bool = False,
    test_recipient_email: str | None = None,
    admin_user=None,
) -> Notification | None:
    """
    Core notification dispatch routine.
    Idempotent by event_identifier + channel.
    """
    event_id = event_identifier if not is_test else None

    if not is_test and event_identifier:
        existing = Notification.objects.filter(
            event_identifier=event_identifier,
            channel=NotificationChannels.EMAIL,
        ).first()
        if existing:
            logger.info(
                "Duplicate notification skipped for event_identifier=%s (status=%s).",
                event_identifier,
                existing.status,
            )
            return existing

    template = NotificationTemplate.objects.filter(
        event_code=event_code,
        channel=NotificationChannels.EMAIL,
    ).first()
    is_mandatory = event_code in MANDATORY_EVENT_CODES

    recipient = (
        resolve_test_recipient(test_recipient_email or "", admin_user)
        if is_test
        else resolve_request_recipient(request_obj)
    )

    # A mandatory event must never be silently skipped. If its template is missing
    # or inactive, record a FAILED notification so the gap is visible and retryable.
    # The subject/message are intentionally left blank: the template was never
    # rendered, so there is no valid snapshot to store. A retry re-renders from the
    # current active template (see retry_notification).
    if not template or not template.is_active:
        label = "mandatory event" if is_mandatory else "event"
        if not template:
            reason = f"No notification template is configured for {label} '{event_code}'."
        else:
            reason = f"The notification template for {label} '{event_code}' is inactive."
        if is_mandatory and not is_test:
            logger.error(
                "%s Recording a FAILED notification for request %s.",
                reason,
                getattr(request_obj, "id", None),
            )
            return _create_idempotent_notification(
                {
                    "request_id": request_obj,
                    "user_id": recipient.user,
                    "channel": NotificationChannels.EMAIL,
                    "template_id": template,
                    "recipient_email": recipient.email,
                    "event_identifier": event_id,
                    "event_code": event_code,
                    "request_number_snapshot": getattr(request_obj, "request_number", ""),
                    "is_test": is_test,
                    "last_attempt_at": timezone.now(),
                    "subject": "",
                    "message": "",
                    "status": NotificationStatuses.FAILED,
                    "delivery_error": reason,
                },
                event_identifier=event_id,
            )[0]
        logger.warning(
            "Skipping notification for event_code=%s request=%s: %s",
            event_code,
            getattr(request_obj, "id", None),
            reason,
        )
        return None

    base_record = {
        "request_id": request_obj,
        "user_id": recipient.user,
        "channel": NotificationChannels.EMAIL,
        "template_id": template,
        "recipient_email": recipient.email,
        "event_identifier": event_id,
        "event_code": event_code,
        "request_number_snapshot": getattr(request_obj, "request_number", ""),
        "is_test": is_test,
        "last_attempt_at": timezone.now(),
    }

    if not recipient.is_valid:
        logger.error(
            "Cannot dispatch event_code=%s: %s",
            event_code,
            recipient.error_message,
        )
        return _create_idempotent_notification(
            {
                **base_record,
                "subject": template.subject or "Notification",
                "message": template.template_body or "",
                "status": NotificationStatuses.FAILED,
                "delivery_error": recipient.error_message,
            },
            event_identifier=event_id,
        )[0]

    context = build_event_context(request_obj, recipient, extra_context)
    try:
        rendered_subject, rendered_html, rendered_text = render_template(
            subject_template=template.subject,
            body_template=template.template_body,
            context=context,
            sanitize=True,
        )
        if is_test:
            # Mark test emails clearly in the subject; re-strip newlines so the
            # CRLF/header-injection guard still holds after prefixing.
            rendered_subject = re.sub(
                r"[\r\n]+", " ", f"[TEST] {rendered_subject}"
            ).strip()
    except ValidationError as exc:
        logger.error("Invalid notification template for event %s: %s", event_code, exc)
        return _create_idempotent_notification(
            {
                **base_record,
                "subject": template.subject,
                "message": template.template_body,
                "status": NotificationStatuses.FAILED,
                "delivery_error": f"Template validation failed: {exc}",
            },
            event_identifier=event_id,
        )[0]

    notification, created = _create_idempotent_notification(
        {
            **base_record,
            "subject": rendered_subject,
            "message": rendered_html,
            "status": NotificationStatuses.SENDING,
        },
        event_identifier=event_id,
    )
    if not created:
        return notification

    accepted, provider_message_id, error_message, uncertain = send_email(
        to_email=recipient.email,
        subject=rendered_subject,
        html_content=rendered_html,
        text_content=rendered_text,
    )
    now = timezone.now()
    if accepted:
        notification.status = NotificationStatuses.SENT
    elif uncertain:
        notification.status = NotificationStatuses.UNCERTAIN
    else:
        notification.status = NotificationStatuses.FAILED
    notification.sent_at = now if accepted else None
    notification.last_attempt_at = now
    notification.provider_message_id = provider_message_id
    notification.delivery_error = "" if accepted else error_message
    notification.save(
        update_fields=[
            "status",
            "sent_at",
            "last_attempt_at",
            "provider_message_id",
            "delivery_error",
            "updated_at",
        ]
    )
    return notification


def _create_idempotent_notification(
    values: dict[str, Any],
    event_identifier: str | None,
) -> tuple[Notification, bool]:
    try:
        with transaction.atomic():
            return Notification.objects.create(**values), True
    except IntegrityError:
        if not event_identifier:
            raise
        existing = Notification.objects.filter(
            event_identifier=event_identifier,
            channel=NotificationChannels.EMAIL,
        ).first()
        if existing:
            logger.info(
                "Concurrent duplicate skipped for event_identifier=%s.",
                event_identifier,
            )
            return existing, False
        raise


def schedule_notification_dispatch(
    event_code: str,
    request_obj,
    event_identifier: str | None = None,
    extra_context: dict[str, Any] | None = None,
) -> None:
    """
    Registers dispatch to run strictly after the current database transaction commits.
    Prevents emails being sent for transactions that subsequently roll back.
    """
    request_id = request_obj.id if request_obj else None
    transaction.on_commit(
        lambda: _post_commit_dispatch(
            event_code=event_code,
            request_id=request_id,
            event_identifier=event_identifier,
            extra_context=extra_context,
        )
    )


def _post_commit_dispatch(
    event_code: str,
    request_id: int | None,
    event_identifier: str | None,
    extra_context: dict[str, Any] | None,
) -> None:
    """Invoked by transaction.on_commit to load fresh request data and dispatch."""
    from apps.requests.models import Request

    request_obj = None
    if request_id:
        request_obj = (
            Request.objects.select_related("student_id__user_id", "service_id")
            .filter(pk=request_id)
            .first()
        )
        if not request_obj:
            logger.warning("Post-commit dispatch skipped: Request %s not found.", request_id)
            return

    try:
        dispatch_notification(
            event_code=event_code,
            request_obj=request_obj,
            event_identifier=event_identifier,
            extra_context=extra_context,
        )
    except Exception:
        logger.exception(
            "Post-commit notification processing failed for event_code=%s, request_id=%s.",
            event_code,
            request_id,
        )


def retry_notification(notification_id: int, admin_user=None) -> Notification:
    """
    Retry sending an eligible failed notification record.
    Reuses original event identity, respects MAX_RETRIES, and records audit trail.

    Snapshot semantics:
    - A normal retry re-sends the stored snapshot (``notification.subject`` /
      ``notification.message``) captured at the first attempt; later template edits
      are intentionally not applied.
    - A FAILED record created because a mandatory template was missing/inactive has
      a blank subject/message (it was never rendered). Such a record is re-rendered
      from the *current active* template on retry. If no active template exists, the
      retry fails cleanly with a clear error and no email is sent.
    """
    rerender_error: str | None = None
    with transaction.atomic():
        notification = (
            Notification.objects.select_for_update()
            .filter(pk=notification_id)
            .first()
        )
        if not notification:
            raise ValidationError("Notification record not found.")

        if notification.is_test:
            raise ValidationError("Test notifications must be sent again from the template page.")
        if notification.status != NotificationStatuses.FAILED:
            raise ValidationError(
                f"Only failed notifications can be retried (current status: {notification.status})."
            )
        if notification.retry_count >= MAX_RETRIES:
            raise ValidationError(
                f"Maximum retry limit ({MAX_RETRIES}) reached for this notification."
            )
        if not notification.recipient_email:
            raise ValidationError("Cannot retry: No recipient email address recorded.")

        subject = notification.subject or ""
        message = notification.message or ""
        needs_rerender = not subject.strip() or not message.strip()

        rendered_subject = subject
        rendered_html = message
        rendered_text = None

        if needs_rerender:
            template = (
                NotificationTemplate.objects.filter(
                    event_code=notification.event_code,
                    channel=NotificationChannels.EMAIL,
                    is_active=True,
                )
                .order_by("id")
                .first()
            )
            if not template:
                rerender_error = (
                    "Cannot retry: no active notification template is configured for "
                    f"event '{notification.event_code or 'unknown'}'. Create or activate "
                    "the template before retrying."
                )
            else:
                try:
                    recipient = resolve_request_recipient(notification.request_id)
                    context = build_event_context(notification.request_id, recipient)
                    rendered_subject, rendered_html, rendered_text = render_template(
                        subject_template=template.subject,
                        body_template=template.template_body,
                        context=context,
                        sanitize=True,
                    )
                    notification.template_id = template
                except ValidationError as exc:
                    rerender_error = (
                        "Cannot retry: the active template failed validation: "
                        f"{exc}"
                    )

        notification.retry_count += 1
        notification.last_attempt_at = timezone.now()
        if rerender_error:
            notification.status = NotificationStatuses.FAILED
            notification.delivery_error = rerender_error
            notification.save(
                update_fields=[
                    "retry_count",
                    "status",
                    "last_attempt_at",
                    "delivery_error",
                    "updated_at",
                ]
            )
        else:
            notification.status = NotificationStatuses.SENDING
            if needs_rerender:
                notification.subject = rendered_subject
                notification.message = rendered_html
            notification.save(
                update_fields=[
                    "retry_count",
                    "status",
                    "last_attempt_at",
                    "subject",
                    "message",
                    "template_id",
                    "updated_at",
                ]
            )

    if rerender_error:
        AuditLog.log(
            request=None,
            action="UPDATE",
            obj=notification,
            object_repr=f"Notification #{notification.id} Retry (Attempt {notification.retry_count})",
            changes={
                "action": "RETRY_EMAIL",
                "retry_count": notification.retry_count,
                "status": notification.status,
                "success": False,
                "error": rerender_error,
            },
            user=admin_user,
        )
        raise ValidationError(rerender_error)

    # Re-dispatch email
    plain_text = (
        rendered_text
        if rendered_text is not None
        else html_to_plain_text(notification.message)
    )

    accepted, provider_message_id, error_message, uncertain = send_email(
        to_email=notification.recipient_email,
        subject=notification.subject,
        html_content=notification.message,
        text_content=plain_text,
    )

    now = timezone.now()
    notification.last_attempt_at = now
    notification.provider_message_id = provider_message_id

    if accepted:
        notification.status = NotificationStatuses.SENT
        notification.sent_at = now
        notification.delivery_error = ""
    elif uncertain:
        notification.status = NotificationStatuses.UNCERTAIN
        notification.delivery_error = error_message
    else:
        notification.status = NotificationStatuses.FAILED
        notification.delivery_error = error_message

    notification.save(
        update_fields=[
            "status",
            "sent_at",
            "last_attempt_at",
            "provider_message_id",
            "delivery_error",
            "updated_at",
        ]
    )

    # Record AuditLog
    AuditLog.log(
        request=None,
        action="UPDATE",
        obj=notification,
        object_repr=f"Notification #{notification.id} Retry (Attempt {notification.retry_count})",
        changes={
            "action": "RETRY_EMAIL",
            "retry_count": notification.retry_count,
            "status": notification.status,
            "success": accepted,
        },
        user=admin_user,
    )

    return notification
