"""Tests for name-routed notification templates and email delivery."""

from datetime import datetime
from decimal import Decimal

from django.core import mail
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from apps.accounts.models import Role, User
from apps.accounts.role_constants import Roles
from apps.audit.models import AuditLog
from apps.departments.models import AcademicDepartment, ServiceDepartment
from apps.documents.models import Document
from apps.notifications.models import NotificationTemplate
from apps.notifications.services import (
    dispatch_notification,
    get_workflow_template,
    html_to_plain_text,
    preview_template,
    render_email,
    sanitize_html,
    validate_placeholders,
    validate_subject,
    validate_template_content,
)
from apps.payments.models import Payment, PaymentStatuses
from apps.payments.services import confirm_payment, reject_payment, submit_request
from apps.requests.models import Request
from apps.services.models import Service, ServiceDocument
from apps.students.models import Student
from apps.workflow.constants import (
    AllowedActions,
    NotificationContentKeys,
    NotificationTemplateNames,
    RequestStatuses,
    WorkflowStepKinds,
)
from apps.workflow.models import WorkflowStep
from seeders.notification_template_seeder import (
    WORKFLOW_BODY,
    run as seed_notification_templates,
)

LAYOUT = (
    "<p>Dear {student_name},</p>"
    "<p>Remarks: {remarks}</p>"
    "<p>Current status: {new_status}</p>"
    '<p>Track your request: <a href="{portal_url}">{portal_url}</a></p>'
)


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class EmailNotificationTests(TestCase):
    def setUp(self):
        mail.outbox = []

        self.admin_role = Role.objects.create(name=Roles.SYSTEM_ADMIN)
        self.staff_role = Role.objects.create(name=Roles.SERVICE_DEPT_STAFF)
        self.student_role = Role.objects.create(name=Roles.STUDENT)

        self.department = ServiceDepartment.objects.create(
            code="EMAIL-COE", name="Controller of Examinations"
        )
        self.academic_department = AcademicDepartment.objects.create(
            code="EMAIL-MCA", stream="SFM", degree="PG", branch="Computer Applications"
        )
        self.admin_user = User.objects.create(
            username="email-admin", email="admin@college.edu", role_id=self.admin_role
        )
        self.staff_user = User.objects.create(
            username="email-staff",
            email="staff@college.edu",
            role_id=self.staff_role,
            service_department_id=self.department,
        )
        self.student_user = User.objects.create(
            username="email-student",
            email="student@college.edu",
            role_id=self.student_role,
        )
        self.student = Student.objects.create(
            register_number="24MCA001",
            name="Ahmad Test Student",
            user_id=self.student_user,
            academic_department_id=self.academic_department,
            mobile_number="9876543210",
        )

        # Paid service with a full step chain.
        self.service = Service.objects.create(
            code="EMAIL-PAID",
            name="Transcript Certificate",
            service_department_id=self.department,
            base_fee=Decimal("125.00"),
        )
        self.payment_step = WorkflowStep.objects.create(
            service_id=self.service, step_order=1, step_name="Payment Verification",
            step_kind=WorkflowStepKinds.PAYMENT_VERIFY,
            responsible_role_id=self.staff_role,
            allowed_actions=[AllowedActions.CONFIRM_PAYMENT, AllowedActions.REJECT_PAYMENT],
        )
        self.verification_step = WorkflowStep.objects.create(
            service_id=self.service, step_order=2, step_name="Document Verification",
            step_kind=WorkflowStepKinds.VERIFICATION,
            responsible_role_id=self.staff_role,
            allowed_actions=[AllowedActions.FORWARD, AllowedActions.RETURN],
        )
        self.processing_step = WorkflowStep.objects.create(
            service_id=self.service, step_order=3, step_name="Processing",
            step_kind=WorkflowStepKinds.PROCESSING,
            responsible_role_id=self.staff_role,
            allowed_actions=[AllowedActions.FORWARD, AllowedActions.COMPLETE],
        )
        self.completion_step = WorkflowStep.objects.create(
            service_id=self.service, step_order=4, step_name="Service Completion",
            step_kind=WorkflowStepKinds.COMPLETION,
            responsible_role_id=self.staff_role,
            allowed_actions=[AllowedActions.ISSUE],
        )
        self.issuance_step = WorkflowStep.objects.create(
            service_id=self.service, step_order=5, step_name="Document Issuance",
            step_kind=WorkflowStepKinds.ISSUANCE,
            responsible_role_id=self.staff_role,
            allowed_actions=[AllowedActions.ISSUE],
        )

        # Free service (verification step only via its own chain).
        self.free_service = Service.objects.create(
            code="EMAIL-FREE",
            name="Free Certificate",
            service_department_id=self.department,
            base_fee=Decimal("0.00"),
        )
        WorkflowStep.objects.create(
            service_id=self.free_service, step_order=1, step_name="Document Verification",
            step_kind=WorkflowStepKinds.VERIFICATION,
            responsible_role_id=self.staff_role,
            allowed_actions=[AllowedActions.FORWARD, AllowedActions.RETURN],
        )

        self.mandatory_doc_type = ServiceDocument.objects.create(
            service_id=self.service, document_name="Community Certificate", is_mandatory=True
        )
        self.optional_doc_type = ServiceDocument.objects.create(
            service_id=self.service, document_name="Extra Supporting Document", is_mandatory=False
        )

        self.template = NotificationTemplate.objects.create(
            name=NotificationTemplateNames.WORKFLOW,
            description="Main",
            channel="EMAIL",
            subject="Update for {request_number}: {new_status}",
            template_body=WORKFLOW_BODY,
        )
        seed_notification_templates()

        self.client_admin = APIClient()
        self.client_admin.force_authenticate(user=self.admin_user)
        self.client_staff = APIClient()
        self.client_staff.force_authenticate(user=self.staff_user)
        self.client_student = APIClient()
        self.client_student.force_authenticate(user=self.student_user)
        self.client_anon = APIClient()

    # -- helpers -------------------------------------------------------------
    def make_request(self, number, status_value, step, service=None):
        return Request.objects.create(
            request_number=number,
            student_id=self.student,
            service_id=service or self.service,
            current_status=status_value,
            current_step_id=step,
            submitted_at=timezone.now(),
        )

    def make_document(self, request_obj, doc_type, verification_status="PENDING", name="doc.pdf"):
        return Document.objects.create(
            request_id=request_obj,
            service_document_id=doc_type,
            file_path=f"email-tests/{name}",
            file_hash="a" * 64,
            verification_status=verification_status,
        )

    def assert_one_email(self, *fragments):
        self.assertEqual(len(mail.outbox), 1, f"expected exactly 1 email, got {len(mail.outbox)}")
        message = mail.outbox[0]
        self.assertEqual(message.to, ["student@college.edu"])
        combined = f"{message.subject}\n{message.body}"
        for fragment in fragments:
            self.assertIn(fragment, combined)
        return message

    # -- renderer / validation ----------------------------------------------
    def test_placeholder_validation_allows_valid_and_rejects_unknown(self):
        validate_placeholders(
            "Hi {student_name} {request_number} {new_status} {document_name} "
            "{previous_status}"
        )
        with self.assertRaises(ValidationError):
            validate_placeholders("Hi {status_message}")
        with self.assertRaises(ValidationError):
            validate_placeholders("Hi {unknown_token}")

    def test_subject_validation_rejects_crlf(self):
        with self.assertRaises(ValidationError):
            validate_subject("Hello\r\nBcc: victim@example.test")

    def test_html_sanitization_removes_scripts(self):
        cleaned = sanitize_html("<p>ok</p><script>alert(1)</script>")
        self.assertNotIn("<script>", cleaned)
        self.assertIn("ok", cleaned)

    def test_render_escapes_dynamic_values_and_formats_status_label(self):
        subject, html, _text = render_email(
            "Request {request_number}",
            "<p>Dear {student_name}</p><p>Status {new_status}: {remarks}</p>",
            {
                "student_name": "Asha <b>Test</b>",
                "request_number": "REQ-1",
                "new_status": "PAYMENT_PENDING",
                "remarks": "<script>alert(1)</script>",
            },
        )
        self.assertEqual(subject, "Request REQ-1")
        self.assertIn("&lt;b&gt;Test&lt;/b&gt;", html)
        self.assertNotIn("<script>", html)
        self.assertIn("Status Payment Pending:", html)
        self.assertNotIn("&amp;lt;", html)  # no double-escaping

    def test_render_drops_optional_paragraphs_when_values_are_missing(self):
        _subject, html, text = render_email(
            "Hi {request_number}",
            "<p>Document: {document_name}</p><p>Remarks: {remarks}</p>"
            "<p>Request: {request_number}</p>",
            {},
        )
        self.assertNotIn("Document:", html)
        self.assertNotIn("Remarks:", html)
        self.assertIn("Request:", html)
        self.assertNotIn("Document:", text)
        self.assertNotIn("Remarks:", text)

    def test_preview_uses_sample_values_and_plain_text_matches_html_blocks(self):
        portal_url = "https://portal.example/requests/1"
        _subject, _html, text = render_email(
            "Update {request_number}",
            "<p>Dear {student_name},</p><p>Current status: {new_status}</p>"
            '<p>Track: <a href="{portal_url}">{portal_url}</a></p>',
            {
                "student_name": "Asha",
                "new_status": "SUBMITTED",
                "portal_url": portal_url,
            },
        )
        self.assertEqual(
            text,
            f"Dear Asha,\n\nCurrent status: Submitted\n\nTrack: {portal_url}",
        )
        self.assertEqual(text.count(portal_url), 1)

        preview = preview_template(
            "Update {request_number}",
            "<p>Current status: {new_status}</p><p>Date: {action_date}</p>",
        )
        self.assertIn("Current status: Payment Pending", preview["text"])
        self.assertRegex(preview["text"], r"Date: \d{2} [A-Z][a-z]{2} \d{4}, \d{2}:\d{2}")

    def test_dynamic_link_value_cannot_inject_unsafe_scheme(self):
        _subject, html, _text = render_email(
            "Link",
            '<p><a href="{portal_url}">track</a></p>',
            {"portal_url": "javascript:alert(1)"},
        )
        self.assertNotIn("javascript:", html)

    def test_html_to_plain_text_converts(self):
        self.assertIn("hello", html_to_plain_text("<p>hello</p>"))

    def test_template_body_does_not_require_a_status_placeholder(self):
        validate_template_content("Subject", "<p>Request {request_number}</p>")

    # -- admin API CRUD -------------------------------------------------------
    def test_anonymous_and_non_admin_cannot_access_templates(self):
        self.assertIn(
            self.client_anon.get("/api/notifications/templates/").status_code, (401, 403)
        )
        self.assertEqual(
            self.client_staff.get("/api/notifications/templates/").status_code, 403
        )

    def test_create_is_not_allowed(self):
        response = self.client_admin.post(
            "/api/notifications/templates/",
            {"name": NotificationTemplateNames.PAYMENT_VERIFICATION},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)

    def test_list_retrieve_update_delete_and_audit(self):
        listing = self.client_admin.get("/api/notifications/templates/")
        self.assertEqual(listing.status_code, 200)
        self.assertGreaterEqual(listing.data["count"], len(NotificationTemplateNames.all()))

        detail = self.client_admin.get(f"/api/notifications/templates/{self.template.id}/")
        self.assertEqual(detail.status_code, 200)
        self.assertNotIn("status_messages", detail.data)

        updated = self.client_admin.patch(
            f"/api/notifications/templates/{self.template.id}/",
            {"description": "Updated description"},
            format="json",
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.data["description"], "Updated description")

        deleted = self.client_admin.delete(f"/api/notifications/templates/{self.template.id}/")
        self.assertEqual(deleted.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(NotificationTemplate.objects.filter(pk=self.template.id).exists())
        self.assertTrue(
            AuditLog.objects.filter(action="DELETE", object_id=str(self.template.id)).exists()
        )
        self.assertEqual(
            self.client_admin.get(f"/api/notifications/templates/{self.template.id}/").status_code,
            404,
        )

    def test_options_and_placeholders_only_include_supported_placeholders(self):
        resp = self.client_admin.get("/api/notifications/templates/options/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["template_names"], list(NotificationTemplateNames.all()))
        self.assertNotIn("default_status_messages", resp.data)
        self.assertNotIn("content_keys", resp.data)

        resp = self.client_admin.get("/api/notifications/templates/placeholders/")
        self.assertEqual(resp.status_code, 200)
        placeholder_keys = {entry["key"] for entry in resp.data["placeholders"]}
        self.assertEqual(
            placeholder_keys,
            {
                "student_name",
                "request_number",
                "service_name",
                "action_date",
                "new_status",
                "previous_status",
                "document_name",
                "remarks",
                "portal_url",
            },
        )
        self.assertNotIn("status_messages", resp.data)
        self.assertNotIn("content_keys", resp.data)

    def test_preview_renders_unsaved_template_content_and_sends_nothing(self):
        resp = self.client_admin.post(
            f"/api/notifications/templates/{self.template.id}/preview/",
            {
                "subject": "Preview {request_number}",
                "template_body": WORKFLOW_BODY,
                "context": {
                    "new_status": "PAYMENT_PENDING",
                    "remarks": "Blurry scan",
                },
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["subject"], "Payment pending - REQ-2026-0001")
        self.assertIn("awaiting payment verification", resp.data["html"])
        self.assertIn("Remarks: Blurry scan", resp.data["html"])
        self.assertEqual(len(mail.outbox), 0)

    # -- dispatch core ---------------------------------------------------------
    def test_dispatch_renders_status_and_remarks_from_event_context(self):
        request_obj = self.make_request("REQ-DISPATCH-1", RequestStatuses.SUBMITTED, self.verification_step)
        self.assertTrue(
            dispatch_notification(
                request_obj,
                NotificationContentKeys.SUBMITTED,
                remarks="Documents received",
            )
        )
        self.assert_one_email("Current status: Submitted", "Remarks: Documents received")
        self.assertIn(
            "Your request REQ-DISPATCH-1 for Transcript Certificate has been submitted "
            "successfully on ",
            mail.outbox[0].body,
        )

    def test_dispatch_uses_workflow_action_timestamp_in_configured_timezone(self):
        request_obj = self.make_request(
            "REQ-ACTION-TIME", RequestStatuses.SUBMITTED, self.verification_step
        )
        action_at = timezone.make_aware(
            datetime(2026, 12, 21, 15, 30),
            timezone.get_default_timezone(),
        )
        self.assertTrue(
            dispatch_notification(
                request_obj,
                NotificationContentKeys.SUBMITTED,
                action_at=action_at,
            )
        )
        self.assertIn("21 Dec 2026, 15:30 UTC", mail.outbox[0].body)

    def test_dispatch_renders_status_from_workflow_context(self):
        request_obj = self.make_request("REQ-DISPATCH-2", RequestStatuses.COMPLETED, self.issuance_step)
        self.assertTrue(dispatch_notification(request_obj, NotificationContentKeys.COMPLETED))
        self.assert_one_email("Current status: Completed")

    def test_dispatch_selects_template_by_canonical_name_not_creation_order(self):
        unrelated = NotificationTemplate.objects.create(
            name="Newest",
            channel="EMAIL",
            subject="NEWEST SUBJECT {request_number}",
            template_body=LAYOUT,
        )
        self.assertNotEqual(
            get_workflow_template(NotificationContentKeys.SUBMITTED).id,
            unrelated.id,
        )
        request_obj = self.make_request("REQ-DISPATCH-3", RequestStatuses.SUBMITTED, self.verification_step)
        self.assertTrue(dispatch_notification(request_obj, NotificationContentKeys.SUBMITTED))
        self.assertEqual(mail.outbox[0].subject, "Application received - REQ-DISPATCH-3")

    def test_no_template_logs_and_skips_without_raising(self):
        NotificationTemplate.objects.all().delete()
        request_obj = self.make_request("REQ-NOTPL", RequestStatuses.SUBMITTED, self.verification_step)
        with self.assertLogs("apps.notifications.services.event_dispatcher", level="WARNING"):
            result = dispatch_notification(request_obj, NotificationContentKeys.SUBMITTED)
        self.assertFalse(result)
        self.assertEqual(len(mail.outbox), 0)

    def test_inactive_named_template_is_not_dispatched(self):
        workflow_template = NotificationTemplate.objects.get(
            name=NotificationTemplateNames.WORKFLOW
        )
        workflow_template.is_active = False
        workflow_template.save(update_fields=["is_active"])
        request_obj = self.make_request(
            "REQ-INACTIVE", RequestStatuses.SUBMITTED, self.verification_step
        )
        with self.assertLogs("apps.notifications.services.event_dispatcher", level="WARNING"):
            result = dispatch_notification(request_obj, NotificationContentKeys.SUBMITTED)
        self.assertFalse(result)
        self.assertEqual(len(mail.outbox), 0)

    def test_content_keys_select_templates_by_unique_name(self):
        workflow_template = get_workflow_template(NotificationContentKeys.PAYMENT_PENDING)
        self.assertEqual(workflow_template.name, NotificationTemplateNames.WORKFLOW)
        for key in (
            NotificationContentKeys.SUBMITTED,
            NotificationContentKeys.PAYMENT_VERIFIED,
            NotificationContentKeys.PAYMENT_ISSUE,
            NotificationContentKeys.DOCUMENT_REJECTED,
            NotificationContentKeys.RESUBMITTED,
            NotificationContentKeys.RETURNED,
            NotificationContentKeys.DOCUMENT_VERIFIED,
            NotificationContentKeys.VERIFIED,
            NotificationContentKeys.PROCESSING,
            NotificationContentKeys.COMPLETED,
            NotificationContentKeys.ISSUED,
        ):
            self.assertEqual(workflow_template.id, get_workflow_template(key).id)

    def test_named_seeder_creates_missing_templates_idempotently(self):
        NotificationTemplate.objects.all().delete()
        first_run = seed_notification_templates()
        second_run = seed_notification_templates()
        self.assertEqual(first_run["created"], len(NotificationTemplateNames.all()))
        self.assertEqual(second_run["created"], 0)
        self.assertEqual(
            set(NotificationTemplate.objects.values_list("name", flat=True)),
            set(NotificationTemplateNames.all()),
        )

    def test_named_seeder_preserves_existing_custom_template(self):
        body = self.template.template_body
        subject = self.template.subject
        result = seed_notification_templates()
        self.template.refresh_from_db()
        self.assertEqual(result["created"], 0)
        self.assertEqual(self.template.template_body, body)
        self.assertEqual(self.template.subject, subject)

    def test_dispatch_student_without_email_fails_cleanly(self):
        self.student_user.email = ""
        self.student_user.save(update_fields=["email"])
        request_obj = self.make_request("REQ-NOEMAIL", RequestStatuses.SUBMITTED, self.verification_step)
        self.assertFalse(dispatch_notification(request_obj, NotificationContentKeys.SUBMITTED))
        self.assertEqual(len(mail.outbox), 0)

    def test_dispatch_unknown_content_key_fails_cleanly(self):
        request_obj = self.make_request("REQ-BADKEY", RequestStatuses.SUBMITTED, self.verification_step)
        self.assertFalse(dispatch_notification(request_obj, "NOPE"))
        self.assertEqual(len(mail.outbox), 0)

    # -- trigger mapping: payments ---------------------------------------------
    def test_paid_submit_sends_payment_pending(self):
        request_obj = self.make_request("REQ-PAID-SUBMIT", RequestStatuses.DRAFT, self.payment_step)
        payment = Payment.objects.create(
            request_id=request_obj, amount=Decimal("125.00"),
            payment_status=PaymentStatuses.PENDING,
        )
        with self.captureOnCommitCallbacks(execute=True):
            submit_request(request_obj, submitted_by=self.student_user, offline_payment_acknowledged=True)
        self.assert_one_email("Current status: Payment Pending")

    def test_free_submit_sends_submitted(self):
        request_obj = self.make_request(
            "REQ-FREE-SUBMIT", RequestStatuses.DRAFT, None, service=self.free_service
        )
        with self.captureOnCommitCallbacks(execute=True):
            submit_request(request_obj, submitted_by=self.student_user)
        self.assert_one_email("Current status: Submitted")

    def _payment_stage_request(self, number):
        request_obj = self.make_request(number, RequestStatuses.PAYMENT_PENDING, self.payment_step)
        payment = Payment.objects.create(
            request_id=request_obj, amount=Decimal("125.00"),
            payment_status=PaymentStatuses.PENDING,
        )
        return request_obj, payment

    def test_confirm_payment_sends_payment_verification_template(self):
        _request_obj, payment = self._payment_stage_request("REQ-CONFIRM")
        with self.captureOnCommitCallbacks(execute=True):
            confirm_payment(
                payment, self.staff_user,
                {
                    "amount_received": Decimal("125.00"),
                    "payment_date": timezone.localdate(),
                    "receipt_number": "CH-1",
                    "remarks": "Verified",
                },
            )
        message = self.assert_one_email("Payment verified", "REQ-CONFIRM")
        self.assertEqual(message.subject, "Payment verified - REQ-CONFIRM")

    def test_reject_payment_sends_payment_issue_with_reason(self):
        _request_obj, payment = self._payment_stage_request("REQ-REJECTPAY")
        with self.captureOnCommitCallbacks(execute=True):
            reject_payment(payment, self.staff_user, "Amount mismatch on challan", {})
        self.assert_one_email("Amount mismatch on challan")

    # -- trigger mapping: department queue --------------------------------------
    def _submitted_with_docs(self, number="REQ-DOCS"):
        request_obj = self.make_request(number, RequestStatuses.SUBMITTED, self.verification_step)
        mandatory = self.make_document(request_obj, self.mandatory_doc_type, name="mandatory.pdf")
        optional = self.make_document(request_obj, self.optional_doc_type, name="optional.pdf")
        return request_obj, mandatory, optional

    def test_verify_document_sends_document_verified_even_when_status_unchanged(self):
        request_obj, mandatory, _optional = self._submitted_with_docs("REQ-VERIFYDOC")
        with self.captureOnCommitCallbacks(execute=True):
            resp = self.client_staff.patch(
                f"/api/department-queue/{request_obj.id}/documents/{mandatory.id}/",
                {"verification_status": "VERIFIED"}, format="json", HTTP_HOST="localhost",
            )
        self.assertEqual(resp.status_code, 200)
        self.assert_one_email("Community Certificate", "Current status: Submitted")

    def test_reject_optional_document_sends_document_rejected_once(self):
        request_obj, _mandatory, optional = self._submitted_with_docs("REQ-REJOPTDOC")
        with self.captureOnCommitCallbacks(execute=True):
            resp = self.client_staff.patch(
                f"/api/department-queue/{request_obj.id}/documents/{optional.id}/",
                {"verification_status": "REJECTED", "rejection_remarks": "Unreadable copy"},
                format="json", HTTP_HOST="localhost",
            )
        self.assertEqual(resp.status_code, 200)
        request_obj.refresh_from_db()
        self.assertEqual(request_obj.current_status, RequestStatuses.SUBMITTED)
        self.assert_one_email("Extra Supporting Document", "Unreadable copy")

    def test_reject_mandatory_document_sends_exactly_one_document_rejected(self):
        request_obj, mandatory, _optional = self._submitted_with_docs("REQ-REJMANDOC")
        with self.captureOnCommitCallbacks(execute=True):
            resp = self.client_staff.patch(
                f"/api/department-queue/{request_obj.id}/documents/{mandatory.id}/",
                {"verification_status": "REJECTED", "rejection_remarks": "Wrong certificate"},
                format="json", HTTP_HOST="localhost",
            )
        self.assertEqual(resp.status_code, 200)
        request_obj.refresh_from_db()
        self.assertEqual(request_obj.current_status, RequestStatuses.RETURNED)
        self.assert_one_email(
            "Community Certificate",
            "Current status: Returned",
            "Remarks: Wrong certificate",
        )

    def test_explicit_return_sends_returned(self):
        request_obj, _m, _o = self._submitted_with_docs("REQ-RETURN")
        with self.captureOnCommitCallbacks(execute=True):
            resp = self.client_staff.post(
                f"/api/department-queue/{request_obj.id}/return/",
                {"remarks": "Please correct the details"}, format="json", HTTP_HOST="localhost",
            )
        self.assertEqual(resp.status_code, 200)
        self.assert_one_email("Current status: Returned", "Remarks: Please correct the details")

    def test_forward_sends_key_of_new_status(self):
        request_obj, mandatory, optional = self._submitted_with_docs("REQ-FORWARD")
        mandatory.verification_status = "VERIFIED"; mandatory.save()
        optional.verification_status = "VERIFIED"; optional.save()
        with self.captureOnCommitCallbacks(execute=True):
            resp = self.client_staff.post(
                f"/api/department-queue/{request_obj.id}/forward/",
                {}, format="json", HTTP_HOST="localhost",
            )
        self.assertEqual(resp.status_code, 200, resp.data)
        request_obj.refresh_from_db()
        self.assertEqual(request_obj.current_status, RequestStatuses.PROCESSING)
        self.assert_one_email("Current status: Processing")

    def test_complete_sends_completed(self):
        request_obj = self.make_request("REQ-COMPLETE", RequestStatuses.PROCESSING, self.processing_step)
        with self.captureOnCommitCallbacks(execute=True):
            resp = self.client_staff.post(
                f"/api/department-queue/{request_obj.id}/complete/",
                {}, format="json", HTTP_HOST="localhost",
            )
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assert_one_email("Current status: Completed")

    def test_issue_sends_issued(self):
        request_obj = self.make_request("REQ-ISSUE", RequestStatuses.COMPLETED, self.issuance_step)
        with self.captureOnCommitCallbacks(execute=True):
            resp = self.client_staff.post(
                f"/api/department-queue/{request_obj.id}/issue/",
                {}, format="json", HTTP_HOST="localhost",
            )
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assert_one_email("Current status: Issued")

    def test_no_template_workflow_continues(self):
        NotificationTemplate.objects.all().delete()
        request_obj, _m, _o = self._submitted_with_docs("REQ-NOTPLWF")
        resp = self.client_staff.post(
            f"/api/department-queue/{request_obj.id}/return/",
            {"remarks": "Fix it"}, format="json", HTTP_HOST="localhost",
        )
        self.assertEqual(resp.status_code, 200)
        request_obj.refresh_from_db()
        self.assertEqual(request_obj.current_status, RequestStatuses.RETURNED)
        self.assertEqual(len(mail.outbox), 0)

    # -- trigger mapping: resubmit ------------------------------------------------
    def test_resubmit_returned_sends_resubmitted(self):
        request_obj, _m, _o = self._submitted_with_docs("REQ-RESUBMIT")
        request_obj.current_status = RequestStatuses.RETURNED
        request_obj.save(update_fields=["current_status", "updated_at"])
        with self.captureOnCommitCallbacks(execute=True):
            resp = self.client_student.post(
                f"/api/requests/{request_obj.id}/submit/", {}, format="json", HTTP_HOST="localhost"
            )
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assert_one_email("has been resubmitted")
