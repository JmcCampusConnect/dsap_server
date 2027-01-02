from django.db import models


class NotificationChannels(models.TextChoices):
    EMAIL = "EMAIL", "Email"
    SMS = "SMS", "SMS"


class NotificationTemplate(models.Model):

    id = models.BigAutoField(primary_key=True)
    name = models.CharField(max_length=150, unique=True)
    description = models.TextField(blank=True, default="")
    channel = models.CharField(
        max_length=10,
        choices=NotificationChannels.choices,
        default=NotificationChannels.EMAIL,
    )
    subject = models.CharField(max_length=200, blank=True, default="")
    template_body = models.TextField()
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "notification_template"
        ordering = ["name", "id"]

    def __str__(self):
        label = self.name or str(self.id)
        return f"{label} ({self.channel})"


class InAppNotificationCategory(models.TextChoices):
    DIRECT = "DIRECT", "Direct"
    UPDATE = "UPDATE", "Update"


class InAppNotification(models.Model):
    id = models.BigAutoField(primary_key=True)
    recipient_id = models.ForeignKey(
        "accounts.User",
        on_delete=models.CASCADE,
        db_column="recipient_id",
        related_name="in_app_notifications",
    )
    request_id = models.ForeignKey(
        "requests.Request",
        on_delete=models.CASCADE,
        db_column="request_id",
        null=True,
        blank=True,
        related_name="in_app_notifications",
    )
    event_identifier = models.CharField(max_length=100)
    category = models.CharField(
        max_length=10,
        choices=InAppNotificationCategory.choices,
    )
    actor_name = models.CharField(max_length=150)
    verb = models.CharField(max_length=100)
    title = models.CharField(max_length=200)
    status_label = models.CharField(max_length=60, blank=True, default="")
    message = models.TextField(blank=True, default="")
    requires_action = models.BooleanField(default=False)
    read_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "notification_log"
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["recipient_id", "event_identifier"],
                name="uniq_inapp_recipient_event",
            ),
        ]
        indexes = [
            models.Index(
                fields=["recipient_id", "read_at"],
                name="idx_inapp_recipient_read",
            ),
        ]