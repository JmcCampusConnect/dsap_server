"""
Serializers for Notification Templates.
"""

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from apps.workflow.constants import NotificationTemplateNames

from .models import NotificationTemplate
from .services import (
    SUPPORTED_PLACEHOLDERS,
    validate_placeholders,
    validate_subject,
    validate_template_tags,
    validate_template_content,
    validate_workflow_template,
)


def _raise_serializer_validation(exc: DjangoValidationError):
    messages = getattr(exc, "messages", [str(exc)])
    raise serializers.ValidationError(messages)


class NotificationTemplateSerializer(serializers.ModelSerializer):
    """Serializer for reading and updating templates; channel is forced to EMAIL."""

    class Meta:
        model = NotificationTemplate
        fields = [
            "id",
            "name",
            "description",
            "channel",
            "subject",
            "template_body",
            "is_active",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def validate_subject(self, value):
        if (
            getattr(self.instance, "name", "")
            == NotificationTemplateNames.WORKFLOW
            or self.initial_data.get("name") == NotificationTemplateNames.WORKFLOW
        ):
            return value
        validate_subject(value)
        return value

    def validate_name(self, value):
        if (
            self.instance is not None
            and value not in NotificationTemplateNames.all()
            and value != self.instance.name
        ):
            raise serializers.ValidationError(
                "Choose one of the supported unique notification template names."
            )
        return value

    def validate_template_body(self, value):
        try:
            validate_placeholders(value, field_name="template_body")
            validate_template_tags(value)
        except DjangoValidationError as exc:
            _raise_serializer_validation(exc)
        return value

    def validate(self, attrs):
        # channel is forced to EMAIL regardless of client input.
        attrs["channel"] = "EMAIL"

        subject = attrs.get("subject", getattr(self.instance, "subject", ""))
        body = attrs.get("template_body", getattr(self.instance, "template_body", ""))
        template_name = attrs.get("name", getattr(self.instance, "name", ""))
        is_workflow = (
            template_name == NotificationTemplateNames.WORKFLOW
            or getattr(self.instance, "name", "")
            == NotificationTemplateNames.WORKFLOW
        )
        try:
            if is_workflow:
                if not body or not body.strip():
                    raise DjangoValidationError("Template body cannot be empty.")
                validate_placeholders(body, field_name="template_body")
                validate_template_tags(body)
                validate_workflow_template(body)
            else:
                validate_template_content(subject, body)
        except DjangoValidationError as exc:
            _raise_serializer_validation(exc)
        return attrs


class NotificationTemplatePreviewSerializer(serializers.Serializer):
    subject = serializers.CharField(required=False, allow_blank=True, max_length=200)
    template_body = serializers.CharField(required=False, allow_blank=False)
    context = serializers.DictField(
        child=serializers.CharField(allow_blank=True),
        required=False,
        default=dict,
    )

    def validate_context(self, value):
        unknown = set(value) - set(SUPPORTED_PLACEHOLDERS)
        if unknown:
            raise serializers.ValidationError(
                f"Unsupported preview placeholders: {', '.join(sorted(unknown))}."
            )
        return value

