"""
Department Queue — Notification Service
Bridges performed workflow/payment actions with the central email system.
Enforces transaction safety (on_commit) via schedule_notification_dispatch.
"""

import logging

from apps.notifications.services import schedule_notification_dispatch
from apps.workflow.constants import NotificationContentKeys
from apps.workflow.models import WorkflowHistory

logger = logging.getLogger(__name__)


def send_workflow_notification(
    request_obj,
    content_key: str,
    history_obj: WorkflowHistory | None = None,
    previous_status: str | None = None,
    remarks: str = "",
    document=None,
) -> None:
    """
    Schedule exactly one email for a performed action.
    - `content_key` selects the status-message text (see NotificationContentKeys).
    - `document` is the Document being verified/rejected, when applicable.
    - Dispatch runs strictly after transaction commit.
    - Safe against exceptions (never breaks the workflow transition).
    """
    if content_key not in NotificationContentKeys.all():
        logger.error(
            "send_workflow_notification: unknown content_key=%s for request %s",
            content_key,
            getattr(request_obj, "id", None),
        )
        return

    try:
        schedule_notification_dispatch(
            request_obj=request_obj,
            content_key=content_key,
            remarks=remarks or "",
            previous_status=previous_status,
            document=document,
            action_at=history_obj.action_at if history_obj else None,
        )
    except Exception as exc:
        logger.exception(
            "send_workflow_notification: failed to schedule notification for request %s, content_key %s: %s",
            getattr(request_obj, "id", None),
            content_key,
            exc,
        )
