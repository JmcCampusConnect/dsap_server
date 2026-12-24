from django.db import migrations


OLD_DEFAULT_BODY = (
    "<p>Dear {student_name},</p>\n"
    "<p>Your request {request_number} for {service_name} was updated on {action_date}.</p>\n"
    "<p>Remarks: {remarks}</p>\n"
    "<p>Current status: {new_status}</p>\n"
    "<p>Track your request: <a href=\"{portal_url}\">{portal_url}</a></p>\n"
    "<p>Regards,<br/>Controller of Examinations</p>"
)

STUDENT_SUBMISSION_BODY = (
    "<p>Dear {student_name},</p>\n"
    "<p>Your request {request_number} for {service_name} has been received on {action_date}.</p>\n"
    "<p>If a payment is applicable, your request is now pending payment verification. Please complete the payment and submit the challan to the department office.</p>\n"
    "<p>Remarks: {remarks}</p>\n"
    "<p>Current status: {new_status}</p>\n"
    "<p>Track your request: <a href=\"{portal_url}\">{portal_url}</a></p>\n"
    "<p>Regards,<br/>Controller of Examinations</p>"
)

PAYMENT_VERIFICATION_BODY = (
    "<p>Dear {student_name},</p>\n"
    "<p>The payment for your request {request_number} for {service_name} has been verified on {action_date}.</p>\n"
    "<p>Remarks: {remarks}</p>\n"
    "<p>Current status: {new_status}</p>\n"
    "<p>Track your request: <a href=\"{portal_url}\">{portal_url}</a></p>\n"
    "<p>Regards,<br/>Controller of Examinations</p>"
)

PAYMENT_RECORD_ISSUE_BODY = (
    "<p>Dear {student_name},</p>\n"
    "<p>We could not verify the payment for your request {request_number} for {service_name} on {action_date}.</p>\n"
    "<p>Reason: {remarks}</p>\n"
    "<p>Please contact the department office to resolve this payment issue.</p>\n"
    "<p>Current status: {new_status}</p>\n"
    "<p>Track your request: <a href=\"{portal_url}\">{portal_url}</a></p>\n"
    "<p>Regards,<br/>Controller of Examinations</p>"
)

DOCUMENT_REJECTION_BODY = (
    "<p>Dear {student_name},</p>\n"
    "<p>The document {document_name} submitted for your request {request_number} ({service_name}) requires correction.</p>\n"
    "<p>Reason: {remarks}</p>\n"
    "<p>Please update the document on the student portal and resubmit your application.</p>\n"
    "<p>Current status: {new_status}</p>\n"
    "<p>Track your request: <a href=\"{portal_url}\">{portal_url}</a></p>\n"
    "<p>Regards,<br/>Controller of Examinations</p>"
)

STUDENT_RESUBMISSION_BODY = (
    "<p>Dear {student_name},</p>\n"
    "<p>Your request {request_number} for {service_name} has been resubmitted on {action_date} and is now back in the verification queue.</p>\n"
    "<p>Remarks: {remarks}</p>\n"
    "<p>Current status: {new_status}</p>\n"
    "<p>Track your request: <a href=\"{portal_url}\">{portal_url}</a></p>\n"
    "<p>Regards,<br/>Controller of Examinations</p>"
)

DEPARTMENT_FORM_RETURN_BODY = (
    "<p>Dear {student_name},</p>\n"
    "<p>Your request {request_number} for {service_name} has been returned for correction.</p>\n"
    "<p>Reason: {remarks}</p>\n"
    "<p>Please update the details on the student portal and resubmit your application.</p>\n"
    "<p>Current status: {new_status}</p>\n"
    "<p>Track your request: <a href=\"{portal_url}\">{portal_url}</a></p>\n"
    "<p>Regards,<br/>Controller of Examinations</p>"
)

NAME_TO_NEW_BODY = (
    ("Student Submission / Payment Pending", STUDENT_SUBMISSION_BODY),
    ("Payment Verification", PAYMENT_VERIFICATION_BODY),
    ("Payment Record Issue", PAYMENT_RECORD_ISSUE_BODY),
    ("Document Rejection", DOCUMENT_REJECTION_BODY),
    ("Student Correction and Resubmission", STUDENT_RESUBMISSION_BODY),
    ("Department Form Return", DEPARTMENT_FORM_RETURN_BODY),
)


def update_default_template_bodies(apps, schema_editor):
    template_model = apps.get_model("notifications", "NotificationTemplate")
    templates = template_model.objects.using(schema_editor.connection.alias)
    for name, new_body in NAME_TO_NEW_BODY:
        templates.filter(name=name, template_body=OLD_DEFAULT_BODY).update(
            template_body=new_body
        )


class Migration(migrations.Migration):

    dependencies = [
        ("notifications", "0013_workflow_status_sections"),
    ]

    operations = [
        migrations.RunPython(update_default_template_bodies, migrations.RunPython.noop),
    ]
