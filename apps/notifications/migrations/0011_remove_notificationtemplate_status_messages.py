from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("notifications", "0010_update_workflow_notification_template"),
    ]

    operations = [
        migrations.RemoveField(
            model_name="notificationtemplate",
            name="status_messages",
        ),
    ]
