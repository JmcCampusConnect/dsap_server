"""
Views for Notification Templates.
Protected with IsAuthenticated and IsSystemAdmin permissions.
Audit logging integrated for all administrative modifications.
"""

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.accounts.permissions import IsSystemAdmin
from apps.audit.models import AuditLog
from apps.workflow.constants import (
    DEFAULT_STATUS_MESSAGES,
    NotificationContentKeys,
    NotificationTemplateNames,
)
from common.pagination import StandardPagination

from .models import NotificationChannels, NotificationTemplate
from .serializers import (
    NotificationTemplatePreviewSerializer,
    NotificationTemplateSerializer,
)
from .services import SUPPORTED_PLACEHOLDERS, get_sample_context, preview_template


def _placeholder_entries():
    return [
        {
            "key": key,
            "token": f"{{{key}}}",
            "description": info["description"],
            "sample": info["sample"],
            "required": info["required"],
        }
        for key, info in SUPPORTED_PLACEHOLDERS.items()
    ]


def _content_key_entries():
    return [
        {"key": key, "label": NotificationContentKeys.label_for(key)}
        for key in NotificationContentKeys.all()
    ]


class NotificationTemplateViewSet(viewsets.ModelViewSet):
    """
    Full CRUD for administrator-managed email templates.
    Strictly protected for SYSTEM_ADMIN role.
    """

    queryset = NotificationTemplate.objects.all().order_by("name", "id")
    serializer_class = NotificationTemplateSerializer
    permission_classes = [IsAuthenticated, IsSystemAdmin]
    pagination_class = StandardPagination
    search_fields = ["name", "subject", "description"]
    ordering_fields = ["name", "created_at", "updated_at"]
    ordering = ["name", "id"]

    def get_queryset(self):
        return super().get_queryset().order_by("name", "id")

    @action(detail=False, methods=["get"], url_path="options")
    def options(self, request):
        return Response(
            {
                "content_keys": _content_key_entries(),
                "template_names": list(NotificationTemplateNames.all()),
                "placeholders": _placeholder_entries(),
                "sample_context": get_sample_context(),
                "default_status_messages": dict(DEFAULT_STATUS_MESSAGES),
            }
        )

    @action(detail=False, methods=["get"], url_path="placeholders")
    def placeholders(self, request):
        """List supported placeholders, sample data, and content keys."""
        return Response(
            {
                "placeholders": _placeholder_entries(),
                "sample_context": get_sample_context(),
                "content_keys": _content_key_entries(),
                "template_names": list(NotificationTemplateNames.all()),
                "default_status_messages": dict(DEFAULT_STATUS_MESSAGES),
            },
            status=status.HTTP_200_OK,
        )

    def perform_create(self, serializer):
        instance = serializer.save(channel=NotificationChannels.EMAIL)
        AuditLog.log(
            request=self.request,
            action="CREATE",
            obj=instance,
            object_repr=f"NotificationTemplate {instance.name or instance.id}",
            changes={
                "name": instance.name,
                "channel": instance.channel,
                "subject": instance.subject,
                "is_active": instance.is_active,
            },
        )

    def perform_update(self, serializer):
        old_instance = self.get_object()
        tracked = (
            "name",
            "description",
            "subject",
            "template_body",
            "status_messages",
            "is_active",
        )
        old_values = {k: getattr(old_instance, k) for k in tracked}
        instance = serializer.save(channel=NotificationChannels.EMAIL)
        diff = {
            k: {"old": old_values[k], "new": getattr(instance, k)}
            for k in tracked
            if old_values[k] != getattr(instance, k)
        }
        AuditLog.log(
            request=self.request,
            action="UPDATE",
            obj=instance,
            object_repr=f"NotificationTemplate {instance.name or instance.id}",
            changes=diff,
        )

    def perform_destroy(self, instance):
        AuditLog.log(
            request=self.request,
            action="DELETE",
            obj=instance,
            object_repr=f"NotificationTemplate {instance.name or instance.id}",
            changes={
                "name": instance.name,
                "subject": instance.subject,
                "is_active": instance.is_active,
            },
        )
        instance.delete()

    @action(detail=True, methods=["post"], url_path="preview")
    def preview(self, request, pk=None):
        """Preview rendered subject/HTML/text with sample data.

        Accepts unsaved subject/template_body/status_messages and a
        `status_key` selecting the status text. Sends nothing.
        """
        template = self.get_object()
        serializer = NotificationTemplatePreviewSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        custom_context = serializer.validated_data.get("context", {})
        subject = serializer.validated_data.get("subject", template.subject)
        body = serializer.validated_data.get("template_body", template.template_body)
        status_messages = serializer.validated_data.get(
            "status_messages", template.status_messages or {}
        )
        status_key = serializer.validated_data.get("status_key")

        try:
            rendered = preview_template(
                subject_template=subject,
                body_template=body,
                custom_context=custom_context,
                status_messages=status_messages,
                status_key=status_key,
            )
            return Response(rendered, status=status.HTTP_200_OK)
        except DjangoValidationError as exc:
            raise ValidationError(detail=str(exc))
