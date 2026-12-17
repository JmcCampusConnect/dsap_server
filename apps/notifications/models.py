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
    status_messages = models.JSONField(default=dict, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "notification_template"
        ordering = ["name", "id"]

    def __str__(self):
        label = self.name or str(self.id)
        return f"{label} ({self.channel})"