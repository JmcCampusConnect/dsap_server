from django.db import migrations


WORKFLOW_TEMPLATE_NAME = "Workflow Notifications"
WORKFLOW_SUBJECT = "Update on your request {request_number} - {new_status}"
WORKFLOW_BODY = (
    "<p>Dear {student_name},</p>\n"
    "<p>{status_message}</p>\n"
    "<p>Remarks: {remarks}</p>\n"
    "<p>Current status: {new_status}</p>\n"
    "<p>Track your request: <a href=\"{portal_url}\">{portal_url}</a></p>\n"
    "<p>Regards,<br/>Controller of Examinations</p>"
)


def update_workflow_template(apps, schema_editor):
    template_model = apps.get_model("notifications", "NotificationTemplate")
    template_model.objects.filter(name=WORKFLOW_TEMPLATE_NAME).update(
        subject=WORKFLOW_SUBJECT,
        template_body=WORKFLOW_BODY,
    )


class Migration(migrations.Migration):

    dependencies = [
        ("notifications", "0011_remove_notificationtemplate_status_messages"),
    ]

    operations = [
        migrations.RunPython(update_workflow_template, migrations.RunPython.noop),
    ]
