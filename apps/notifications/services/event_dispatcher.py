"""
Event Dispatcher Service.
Sends at most one email per performed action using the active EMAIL
template with the canonical name for that content key.
"""

import logging
import os
from typing import Any

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.notifications.models import NotificationChannels, NotificationTemplate
from apps.workflow.constants import (
    CONTENT_KEY_TEMPLATE_NAMES,
    DEFAULT_STATUS_MESSAGES,
    NotificationContentKeys,
)

from .email_dispatcher import send_email
from .recipient_resolver import ResolvedRecipient, resolve_request_recipient
from .template_renderer import render_email, validate_status_messages

logger = logging.getLogger(__name__)


def get_workflow_template(content_key: str):
    """Return the active EMAIL template whose unique name matches a content key.

    This is the single place defining template selection; change the rule
    here to change which template is sent.
    """
    template_name = CONTENT_KEY_TEMPLATE_NAMES.get(content_key)
    if template_name is None:
        return None

    return NotificationTemplate.objects.filter(
        channel=NotificationChannels.EMAIL,
        name=template_name,
        is_active=True,
    ).first()


def _document_name(document) -> str:
    if document is None:
        return ""
    direct = getattr(document, "document_name", "")
    if isinstance(direct, str) and direct.strip():
        return direct.strip()
    for attr in ("service_document_id", "service_document"):
        related = getattr(document, attr, None)
        name = getattr(related, "document_name", "")
        if isinstance(name, str) and name.strip():
            return name.strip()
    file_path = getattr(document, "file_path", "")
    if isinstance(file_path, str) and file_path:
        return os.path.basename(file_path)
    return ""


def _status_label(status_value: str | None) -> str:
    return " ".join(part.capitalize() for part in str(status_value or "").split("_"))


def build_event_context(
    request_obj,
    recipient: ResolvedRecipient,
    content_key: str | None = None,
    previous_status: str | None = None,
    remarks: str = "",
    document=None,
) -> dict[str, str]:
    """Build the placeholder context for one dispatch."""
    now = timezone.now()
    frontend_base = getattr(settings, "FRONTEND_URL", "http://localhost:5173").rstrip("/")
    if request_obj is not None and getattr(request_obj, "id", None):
        portal_url = f"{frontend_base}/requests/my/{request_obj.id}"
    else:
        portal_url = frontend_base

    service_name = ""
    if request_obj is not None and getattr(request_obj, "service_id", None):
        service_name = getattr(request_obj.service_id, "name", "") or ""

    return {
        "student_name": recipient.student_name or "",
        "register_number": recipient.register_number or "",
        "request_number": getattr(request_obj, "request_number", "") or "",
        "service_name": service_name,
        "previous_status": _status_label(previous_status),
        "new_status": _status_label(
            content_key or getattr(request_obj, "current_status", "")
        ),
        "remarks": str(remarks or ""),
        "action_date": now.strftime("%d %b %Y, %H:%M UTC"),
        "document_name": _document_name(document),
        "portal_url": portal_url,
    }


def resolve_status_text(template, content_key: str) -> str:
    """Template override for the key, else the DEFAULT_STATUS_MESSAGES fallback."""
    messages = getattr(template, "status_messages", None) or {}
    if isinstance(messages, dict):
        text = messages.get(content_key)
        if isinstance(text, str) and text.strip():
            return text
    return DEFAULT_STATUS_MESSAGES[content_key]


def dispatch_notification(
    request_obj=None,
    content_key: str | None = None,
    remarks: str = "",
    previous_status: str | None = None,
    document=None,
    request=None,
) -> bool:
    """
    Send one email for a performed action. Never raises.
    Returns True when the mail backend accepted the message.
    (`request` is accepted as an alias for `request_obj`.)
    """
    if request_obj is None:
        request_obj = request
    request_number = getattr(request_obj, "request_number", "") or ""

    try:
        if content_key not in NotificationContentKeys.all():
            logger.error(
                "Email skipped: unknown content_key=%s request_number=%s",
                content_key,
                request_number,
            )
            return False

        template = get_workflow_template(content_key)
        if template is None:
            logger.error(
                "Email skipped: no active EMAIL template exists request_number=%s content_key=%s template_name=%s",
                request_number,
                content_key,
                CONTENT_KEY_TEMPLATE_NAMES.get(content_key),
            )
            return False

        recipient = resolve_request_recipient(request_obj)
        if not recipient.is_valid:
            logger.error(
                "Email failed: invalid recipient request_number=%s content_key=%s error=%s",
                request_number,
                content_key,
                recipient.error_message,
            )
            return False

        context = build_event_context(
            request_obj,
            recipient,
            content_key=content_key,
            previous_status=previous_status,
            remarks=remarks,
            document=document,
        )
        status_text = resolve_status_text(template, content_key)
        validate_status_messages(template.status_messages or {})
        subject, html_content, text_content = render_email(
            subject_template=template.subject,
            body_template=template.template_body,
            status_text=status_text,
            context=context,
        )

        accepted, error_message = send_email(
            to_email=recipient.email,
            subject=subject,
            html_content=html_content,
            text_content=text_content,
        )
        if accepted:
            logger.info(
                "Email sent request_number=%s content_key=%s recipient=%s",
                request_number,
                content_key,
                recipient.email,
            )
            return True

        logger.error(
            "Email failed request_number=%s content_key=%s error=%s",
            request_number,
            content_key,
            error_message,
        )
        return False

    except ValidationError as exc:
        logger.error(
            "Email failed: template validation request_number=%s content_key=%s error=%s",
            request_number,
            content_key,
            exc,
        )
        return False
    except Exception:
        logger.exception(
            "Email dispatch failed request_number=%s content_key=%s",
            request_number,
            content_key,
        )
        return False


def schedule_notification_dispatch(
    request_obj=None,
    content_key: str | None = None,
    remarks: str = "",
    previous_status: str | None = None,
    document=None,
    request=None,
) -> None:
    """
    Register dispatch to run strictly after the current database
    transaction commits. Prevents emails for rolled-back transactions.
    """
    if request_obj is None:
        request_obj = request
    request_id = request_obj.id if request_obj is not None else None
    document_id = getattr(document, "pk", None) if document is not None else None
    transaction.on_commit(
        lambda: _post_commit_dispatch(
            content_key=content_key,
            request_id=request_id,
            remarks=remarks,
            previous_status=previous_status,
            document_id=document_id,
        )
    )


def _post_commit_dispatch(
    content_key: str | None,
    request_id: int | None,
    remarks: str = "",
    previous_status: str | None = None,
    document_id: int | None = None,
) -> None:
    """Invoked by transaction.on_commit to load fresh data and dispatch."""
    from apps.documents.models import Document
    from apps.requests.models import Request

    request_obj = None
    if request_id:
        request_obj = (
            Request.objects.select_related("student_id__user_id", "service_id")
            .filter(pk=request_id)
            .first()
        )
        if not request_obj:
            logger.warning(
                "Post-commit dispatch skipped: request id=%s not found content_key=%s",
                request_id,
                content_key,
            )
            return

    document_obj = None
    if document_id:
        document_obj = (
            Document.objects.select_related("service_document_id")
            .filter(pk=document_id)
            .first()
        )

    try:
        dispatch_notification(
            request_obj=request_obj,
            content_key=content_key,
            remarks=remarks,
            previous_status=previous_status,
            document=document_obj,
        )
    except Exception:
        logger.exception(
            "Post-commit notification processing failed content_key=%s request_id=%s",
            content_key,
            request_id,
        )
