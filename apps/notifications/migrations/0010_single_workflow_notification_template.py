from django.db import migrations


WORKFLOW_NAME = "Workflow Notifications"
OLD_TEMPLATE_NAMES = (
    "Student Submission / Payment Pending",
    "Payment Verification",
    "Payment Record Issue",
    "Document Rejection",
    "Student Correction and Resubmission",
    "Department Form Return",
)

TEMPLATE_BODY = (
    "<p>Dear {student_name},</p>\n"
    "<p>{status_message}</p>\n"
    "<p>Current status: {new_status}</p>\n"
    "<p>Track your request: "
    '<a href="{portal_url}">{portal_url}</a></p>\n'
    "<p>Regards,<br/>Controller of Examinations</p>"
)

STATUS_MESSAGES = {
    "SUBMITTED": (
        "Your request {request_number} for {service_name} has been submitted "
        "successfully on {action_date}."
    ),
    "PAYMENT_PENDING": (
        "Your request {request_number} for {service_name} has been submitted on "
        "{action_date} and is awaiting payment verification. Please complete the "
        "payment and submit the challan to the department office."
    ),
    "PAYMENT_VERIFIED": (
        "Payment for your request {request_number} ({service_name}) has been "
        "verified on {action_date}."
    ),
    "PAYMENT_ISSUE": (
        "There is an issue with the payment for your request {request_number} "
        "({service_name}). Remarks: {remarks}. Please contact the department office."
    ),
    "DOCUMENT_REJECTED": (
        "Your document {document_name} for request {request_number} "
        "({service_name}) requires correction. Remarks: {remarks}. Please update "
        "the document on the student portal."
    ),
    "DOCUMENT_VERIFIED": (
        "Your document {document_name} for request {request_number} "
        "({service_name}) has been verified."
    ),
    "RESUBMITTED": (
        "Your request {request_number} for {service_name} has been resubmitted "
        "on {action_date}."
    ),
    "RETURNED": (
        "Your request {request_number} for {service_name} has been returned for "
        "correction. Remarks: {remarks}. Please update the details on the student portal."
    ),
    "VERIFIED": (
        "Your request {request_number} for {service_name} has been verified on "
        "{action_date}. Previous status: {previous_status}."
    ),
    "PROCESSING": (
        "Your request {request_number} for {service_name} is now being processed "
        "since {action_date}. Previous status: {previous_status}. Remarks: {remarks}."
    ),
    "COMPLETED": (
        "Your request {request_number} for {service_name} has been completed. "
        "Your document will be available on the portal."
    ),
    "ISSUED": (
        "The document for your request {request_number} ({service_name}) has been issued."
    ),
}


def consolidate_templates(apps, schema_editor):
    template_model = apps.get_model("notifications", "NotificationTemplate")
    defaults = {
        "description": "Shared email layout for all workflow status notifications.",
        "channel": "EMAIL",
        "subject": "Update on your request {request_number} - {new_status}",
        "template_body": TEMPLATE_BODY,
        "status_messages": STATUS_MESSAGES,
    }
    template, created = template_model.objects.get_or_create(
        name=WORKFLOW_NAME,
        defaults=defaults,
    )
    if not created:
        for field, value in defaults.items():
            setattr(template, field, value)
        template.save()

    template_model.objects.filter(
        channel="EMAIL",
        name__in=OLD_TEMPLATE_NAMES,
    ).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("notifications", "0009_notificationtemplate_name_unique_remove_scenario"),
    ]

    operations = [
        migrations.RunPython(consolidate_templates, migrations.RunPython.noop),
    ]
