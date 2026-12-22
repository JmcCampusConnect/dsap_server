"""
Views for Notification Templates.
Protected with IsAuthenticated and IsSystemAdmin permissions.
Audit logging integrated for all administrative modifications.
"""

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.accounts.permissions import IsSystemAdmin
from apps.audit.models import AuditLog
from apps.workflow.constants import NotificationTemplateNames
from common.pagination import StandardPagination

from .models import NotificationChannels, NotificationTemplate
from .serializers import (
    NotificationTemplatePreviewSerializer,
    NotificationTemplateSerializer,
)
from .services import SUPPORTED_PLACEHOLDERS, get_sample_context, preview_template


def _placeholder_entries():
    sample_context = get_sample_context()
    visible_placeholders = (
        "student_name",
        "request_number",
        "service_name",
        "action_date",
        "new_status",
        "previous_status",
        "document_name",
        "remarks",
        "portal_url",
    )
    entries = []
    for key in visible_placeholders:
        info = SUPPORTED_PLACEHOLDERS.get(key)
        if info is not None:
            entries.append(
                {
                    "key": key,
                    "token": f"{{{key}}}",
                    "description": info["description"],
                    "sample": sample_context.get(key, info["sample"]),
                    "required": info["required"],
                }
            )
    return entries


class NotificationTemplateViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    """
    Read, update, and delete administrator-managed email templates.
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
                "template_names": list(NotificationTemplateNames.all()),
                "placeholders": _placeholder_entries(),
                "sample_context": get_sample_context(),
            }
        )

    @action(detail=False, methods=["get"], url_path="placeholders")
    def placeholders(self, request):
        """List supported placeholders and sample data."""
        return Response(
            {
                "placeholders": _placeholder_entries(),
                "sample_context": get_sample_context(),
                "template_names": list(NotificationTemplateNames.all()),
            },
            status=status.HTTP_200_OK,
        )

    def perform_update(self, serializer):
        old_instance = self.get_object()
        tracked = (
            "name",
            "description",
            "subject",
            "template_body",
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

        Accepts unsaved subject/template_body and optional placeholder
        overrides. Sends nothing.
        """
        template = self.get_object()
        serializer = NotificationTemplatePreviewSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        custom_context = serializer.validated_data.get("context", {})
        subject = serializer.validated_data.get("subject", template.subject)
        body = serializer.validated_data.get("template_body", template.template_body)
        try:
            rendered = preview_template(
                subject_template=subject,
                body_template=body,
                custom_context=custom_context,
                workflow=template.name == NotificationTemplateNames.WORKFLOW,
            )
            return Response(rendered, status=status.HTTP_200_OK)
        except DjangoValidationError as exc:
            raise ValidationError(detail=str(exc))
