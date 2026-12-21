"""
Serializers for Notification Templates.
"""

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from apps.workflow.constants import NotificationContentKeys, NotificationTemplateNames

from .models import NotificationTemplate
from .services import (
    SUPPORTED_PLACEHOLDERS,
    sanitize_html,
    validate_placeholders,
    validate_status_messages,
    validate_subject,
    validate_template_content,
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
            "status_messages",
            "is_active",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def validate_subject(self, value):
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
        validate_placeholders(value, field_name="template_body")
        return sanitize_html(value)

    def validate(self, attrs):
        # channel is forced to EMAIL regardless of client input.
        attrs["channel"] = "EMAIL"

        subject = attrs.get("subject", getattr(self.instance, "subject", ""))
        body = attrs.get("template_body", getattr(self.instance, "template_body", ""))
        status_messages = attrs.get(
            "status_messages", getattr(self.instance, "status_messages", {})
        )
        try:
            validate_template_content(subject, body)
            validate_status_messages(status_messages or {})
        except DjangoValidationError as exc:
            _raise_serializer_validation(exc)
        return attrs


class NotificationTemplatePreviewSerializer(serializers.Serializer):
    subject = serializers.CharField(required=False, allow_blank=False, max_length=200)
    template_body = serializers.CharField(required=False, allow_blank=False)
    status_messages = serializers.DictField(
        child=serializers.CharField(allow_blank=True, allow_null=True),
        required=False,
    )
    status_key = serializers.ChoiceField(
        choices=NotificationContentKeys.choices(),
        required=False,
    )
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

    def validate(self, attrs):
        status_messages = attrs.get("status_messages")
        if status_messages is not None:
            try:
                validate_status_messages(status_messages)
            except DjangoValidationError as exc:
                _raise_serializer_validation(exc)
        return attrs
