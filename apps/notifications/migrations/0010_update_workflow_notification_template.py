from django.db import migrations


WORKFLOW_TEMPLATE_NAME = "Workflow Notifications"
WORKFLOW_SUBJECT = "Update on your request {request_number} - {new_status}"
WORKFLOW_BODY = (
    "<p>Dear {student_name},</p>\n"
    "<p>Your request {request_number} for {service_name} was updated on {action_date}.</p>\n"
    "<p>Current status: {new_status}</p>\n"
    "<p>Previous status: {previous_status}</p>\n"
    "<p>Document: {document_name}</p>\n"
    "<p>Remarks: {remarks}</p>\n"
    "<p>Track your request: <a href=\"{portal_url}\">{portal_url}</a></p>\n"
    "<p>Regards,<br/>Controller of Examinations</p>"
)


def update_notification_templates(apps, schema_editor):
    template_model = apps.get_model("notifications", "NotificationTemplate")
    template_model.objects.filter(template_body__contains="{status_message}").update(
        template_body=WORKFLOW_BODY
    )
    template_model.objects.filter(name=WORKFLOW_TEMPLATE_NAME).update(
        subject=WORKFLOW_SUBJECT,
        template_body=WORKFLOW_BODY,
    )


class Migration(migrations.Migration):

    dependencies = [
        ("notifications", "0009_notificationtemplate_name_unique_remove_scenario"),
    ]

    operations = [
        migrations.RunPython(update_notification_templates, migrations.RunPython.noop),
    ]
