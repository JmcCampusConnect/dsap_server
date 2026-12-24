import re

from django.db import migrations


WORKFLOW_TEMPLATE_NAME = "Workflow Notifications"
WORKFLOW_BODY = (
    "<p>Dear {student_name},</p>\n"
    "<p>[[SUBMITTED]]</p>\n"
    "<p>Subject: Application received - {request_number}</p>\n"
    "<p>Your request {request_number} for {service_name} has been submitted successfully on {action_date}.</p>\n"
    "<p>[[PAYMENT_PENDING]]</p>\n"
    "<p>Subject: Payment pending - {request_number}</p>\n"
    "<p>Your request {request_number} for {service_name} has been submitted on {action_date} and is awaiting payment verification. Please complete the payment and submit the challan to the department office.</p>\n"
    "<p>[[PAYMENT_VERIFIED]]</p>\n"
    "<p>Subject: Payment verified - {request_number}</p>\n"
    "<p>Payment for your request {request_number} ({service_name}) has been verified on {action_date}.</p>\n"
    "<p>[[PAYMENT_ISSUE]]</p>\n"
    "<p>Subject: Payment issue - {request_number}</p>\n"
    "<p>There is an issue with the payment for your request {request_number} ({service_name}). Please contact the department office.</p>\n"
    "<p>[[DOCUMENT_REJECTED]]</p>\n"
    "<p>Subject: Document correction required - {request_number}</p>\n"
    "<p>Your document {document_name} for request {request_number} ({service_name}) requires correction. Please update the document on the student portal.</p>\n"
    "<p>[[DOCUMENT_VERIFIED]]</p>\n"
    "<p>Subject: Document verified - {request_number}</p>\n"
    "<p>Your document {document_name} for request {request_number} ({service_name}) has been verified.</p>\n"
    "<p>[[RESUBMITTED]]</p>\n"
    "<p>Subject: Application resubmitted - {request_number}</p>\n"
    "<p>Your request {request_number} for {service_name} has been resubmitted on {action_date}.</p>\n"
    "<p>[[RETURNED]]</p>\n"
    "<p>Subject: Application returned - {request_number}</p>\n"
    "<p>Your request {request_number} for {service_name} has been returned for correction. Please update the details on the student portal.</p>\n"
    "<p>[[VERIFIED]]</p>\n"
    "<p>Subject: Request verified - {request_number}</p>\n"
    "<p>Your request {request_number} for {service_name} has been verified on {action_date}.</p>\n"
    "<p>[[PROCESSING]]</p>\n"
    "<p>Subject: Request processing - {request_number}</p>\n"
    "<p>Your request {request_number} for {service_name} is now being processed since {action_date}.</p>\n"
    "<p>[[COMPLETED]]</p>\n"
    "<p>Subject: Request completed - {request_number}</p>\n"
    "<p>Your request {request_number} for {service_name} has been completed. Your document will be available on the portal.</p>\n"
    "<p>[[ISSUED]]</p>\n"
    "<p>Subject: Document issued - {request_number}</p>\n"
    "<p>The document for your request {request_number} ({service_name}) has been issued.</p>\n"
    "<p>Remarks: {remarks}</p>\n"
    "<p>Current status: {new_status}</p>\n"
    "<p>Track your request: <a href=\"{portal_url}\">{portal_url}</a></p>\n"
    "<p>Regards,<br/>Controller of Examinations</p>"
)


def upgrade_workflow_template(apps, schema_editor):
    template_model = apps.get_model("notifications", "NotificationTemplate")
    templates = template_model.objects.using(schema_editor.connection.alias)
    template = templates.filter(name=WORKFLOW_TEMPLATE_NAME).first()
    if template is not None and not re.search(
        r"\[\[[A-Z_]+\]\]", template.template_body
    ):
        templates.filter(pk=template.pk).update(template_body=WORKFLOW_BODY)


class Migration(migrations.Migration):
    dependencies = [
        ("notifications", "0012_update_workflow_notification_template_body"),
    ]

    operations = [
        migrations.RunPython(upgrade_workflow_template, migrations.RunPython.noop),
    ]
