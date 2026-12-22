"""
Event Dispatcher Service.
Sends at most one email per performed action using the active EMAIL
template with the canonical name for that content key.
"""

import logging
import os
from datetime import datetime

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.notifications.models import NotificationChannels, NotificationTemplate
from apps.workflow.constants import (
    CONTENT_KEY_TEMPLATE_NAMES,
    NotificationContentKeys,
)

from .email_dispatcher import send_email
from .recipient_resolver import ResolvedRecipient, resolve_request_recipient
from .template_renderer import (
    WORKFLOW_FOOTER,
    WORKFLOW_GREETING,
    extract_workflow_section,
    render_email,
)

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


def build_event_context(
    request_obj,
    recipient: ResolvedRecipient,
    previous_status: str | None = None,
    remarks: str = "",
    document=None,
    action_at: datetime | None = None,
) -> dict[str, str]:
    """Build the placeholder context for one dispatch."""
    action_at = action_at or timezone.now()
    if timezone.is_naive(action_at):
        action_at = timezone.make_aware(action_at, timezone.get_default_timezone())
    local_action_at = timezone.localtime(action_at, timezone.get_default_timezone())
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
        "request_number": getattr(request_obj, "request_number", "") or "",
        "service_name": service_name,
        "previous_status": str(previous_status or ""),
        "new_status": str(getattr(request_obj, "current_status", "") or ""),
        "remarks": str(remarks or ""),
        "action_date": local_action_at.strftime("%d %b %Y, %H:%M %Z"),
        "document_name": _document_name(document),
        "portal_url": portal_url,
    }


def dispatch_notification(
    request_obj=None,
    content_key: str | None = None,
    remarks: str = "",
    previous_status: str | None = None,
    document=None,
    action_at: datetime | None = None,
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
            logger.warning(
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
            previous_status=previous_status,
            remarks=remarks,
            document=document,
            action_at=action_at,
        )
        try:
            section = extract_workflow_section(
                template.template_body, content_key, require_all=False
            )
        except ValidationError as exc:
            logger.warning(
                "Email skipped: invalid workflow sections request_number=%s content_key=%s error=%s",
                request_number,
                content_key,
                exc,
            )
            return False
        if section is None:
            logger.warning(
                "Email skipped: workflow section is missing request_number=%s content_key=%s template_id=%s",
                request_number,
                content_key,
                template.pk,
            )
            return False
        subject, html_content, text_content = render_email(
            subject_template=section["subject"],
            body_template=(
                f"{WORKFLOW_GREETING}\n"
                f"{section['content']}\n"
                f"{WORKFLOW_FOOTER}"
            ),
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
    action_at: datetime | None = None,
    request=None,
) -> None:
    """
    Register dispatch to run strictly after the current database
    transaction commits. Prevents emails for rolled-back transactions.
    """
    if request_obj is None:
        request_obj = request
    action_at = action_at or timezone.now()
    request_id = request_obj.id if request_obj is not None else None
    document_id = getattr(document, "pk", None) if document is not None else None
    transaction.on_commit(
        lambda: _post_commit_dispatch(
            content_key=content_key,
            request_id=request_id,
            remarks=remarks,
            previous_status=previous_status,
            document_id=document_id,
            action_at=action_at,
        )
    )


def _post_commit_dispatch(
    content_key: str | None,
    request_id: int | None,
    remarks: str = "",
    previous_status: str | None = None,
    document_id: int | None = None,
    action_at: datetime | None = None,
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
            action_at=action_at,
        )
    except Exception:
        logger.exception(
            "Post-commit notification processing failed content_key=%s request_id=%s",
            content_key,
            request_id,
        )
