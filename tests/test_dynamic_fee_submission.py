import json
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from apps.accounts.models import Role, User
from apps.departments.models import AcademicDepartment, ServiceDepartment
from apps.payments.models import Payment, PaymentStatuses
from apps.requests.models import Request, RequestFeeLine, RequestFieldValue
from apps.services.models import Service, ServiceFeeComponent, ServiceField
from apps.students.models import Student
from apps.workflow.models import WorkflowStep


class DynamicFeeSubmissionTests(TestCase):
    def setUp(self):
        student_role = Role.objects.create(name="STUDENT")
        staff_role = Role.objects.create(name="SERVICE_DEPT_STAFF")
        self.department = ServiceDepartment.objects.create(
            code="DYNAMIC-FEE",
            name="Dynamic Fee Department",
        )
        student_user = User.objects.create(
            username="dynamic-fee-student",
            email="dynamic-fee-student@example.test",
            password_hash="dummy_hash",
            role_id=student_role,
        )
        academic_department = AcademicDepartment.objects.create(
            code="DYNAMIC-FEE",
            stream="Aided",
            degree="B.Sc.",
            branch="Computer Science",
            type="UG",
            category="SCIENCE",
        )
        self.student = Student.objects.create(
            register_number="DYNAMIC-FEE-001",
            name="Dynamic Fee Student",
            user_id=student_user,
            academic_department_id=academic_department,
            year_of_admission="2024",
            mobile_number="0000000000",
        )
        self.service = Service.objects.create(
            code="DYNAMIC-FEE-001",
            name="Dynamic Fee Service",
            service_department_id=self.department,
            base_fee=Decimal("0.00"),
        )
        self.payment_step = WorkflowStep.objects.create(
            service_id=self.service,
            step_order=1,
            step_name="Payment Verification",
            step_kind="PAYMENT_VERIFY",
            responsible_role_id=staff_role,
            allowed_actions=["PAYMENT_CONFIRM", "PAYMENT_REJECT"],
        )
        self.verification_step = WorkflowStep.objects.create(
            service_id=self.service,
            step_order=2,
            step_name="Document Verification",
            step_kind="VERIFICATION",
            responsible_role_id=staff_role,
            allowed_actions=["FORWARD", "RETURN", "REJECT"],
        )

        self.reprint_field = ServiceField.objects.create(
            service_id=self.service,
            field_label="Reprint",
            field_type="DROPDOWN",
            options_json=[
                "No Reprint Needed",
                "Individual Semester Mark Statement",
                "Consolidated Mark Statement",
                "Both Individual and Consolidated",
            ],
        )
        self.semesters_field = ServiceField.objects.create(
            service_id=self.service,
            field_label="Semester(s) for Reprint",
            field_type="CHECKBOX",
            options_json=["Semester 1", "Semester 2", "Semester 3"],
            conditional_logic={
                "depends_on_field_id": self.reprint_field.id,
                "operator": "in",
                "value": [
                    "Individual Semester Mark Statement",
                    "Both Individual and Consolidated",
                ],
            },
        )
        self.per_semester_component = ServiceFeeComponent.objects.create(
            service_id=self.service,
            label="Individual semester statements",
            pricing_type="PER_UNIT",
            amount=Decimal("200.00"),
            quantity_field_id=self.semesters_field,
            condition={
                "depends_on_field_id": self.reprint_field.id,
                "operator": "in",
                "value": [
                    "Individual Semester Mark Statement",
                    "Both Individual and Consolidated",
                ],
            },
            display_order=1,
        )
        ServiceFeeComponent.objects.create(
            service_id=self.service,
            label="Consolidated statement",
            pricing_type="FIXED",
            amount=Decimal("300.00"),
            condition={
                "depends_on_field_id": self.reprint_field.id,
                "operator": "in",
                "value": [
                    "Consolidated Mark Statement",
                    "Both Individual and Consolidated",
                ],
            },
            display_order=2,
        )

        self.client = APIClient()
        self.client.force_authenticate(user=student_user)

    def create_draft(self, number, reprint_answer, semesters=None):
        request = Request.objects.create(
            request_number=number,
            student_id=self.student,
            service_id=self.service,
            current_status="DRAFT",
        )
        Payment.objects.create(
            request_id=request,
            amount=self.service.base_fee,
            payment_status=PaymentStatuses.PENDING,
        )
        RequestFieldValue.objects.create(
            request_id=request,
            field_id=self.reprint_field,
            field_value=reprint_answer,
        )
        RequestFieldValue.objects.create(
            request_id=request,
            field_id=self.semesters_field,
            field_value=json.dumps(semesters or []),
        )
        return request

    def submit(self, request, *, acknowledged=False):
        return self.client.post(
            f"/api/requests/{request.id}/submit/",
            {"offline_payment_acknowledged": acknowledged},
            format="json",
        )

    def test_individual_submission_snapshots_fee_and_sets_payment_amount(self):
        request = self.create_draft(
            "DYNAMIC-FEE-REQUEST-1",
            "Individual Semester Mark Statement",
            ["Semester 1", "Semester 2", "Semester 3"],
        )

        response = self.submit(request, acknowledged=True)

        self.assertEqual(response.status_code, 200)
        fee_line = RequestFeeLine.objects.get(request_id=request)
        payment = Payment.objects.get(request_id=request)
        self.assertEqual(fee_line.quantity, 3)
        self.assertEqual(fee_line.unit_amount, Decimal("200.00"))
        self.assertEqual(fee_line.line_total, Decimal("600.00"))
        self.assertEqual(payment.amount, Decimal("600.00"))

    def test_no_reprint_submits_without_payment_verification(self):
        request = self.create_draft(
            "DYNAMIC-FEE-REQUEST-2",
            "No Reprint Needed",
            ["Semester 1"],
        )

        response = self.submit(request)

        request.refresh_from_db()
        payment = Payment.objects.get(request_id=request)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(request.current_status, "SUBMITTED")
        self.assertEqual(request.current_step_id, self.verification_step)
        self.assertEqual(payment.amount, Decimal("0.00"))
        self.assertEqual(payment.payment_status, PaymentStatuses.SUCCESS)
        self.assertFalse(RequestFeeLine.objects.filter(request_id=request).exists())

    def test_visible_quantity_field_without_selection_is_rejected(self):
        request = self.create_draft(
            "DYNAMIC-FEE-REQUEST-3",
            "Individual Semester Mark Statement",
        )

        response = self.submit(request)

        self.assertEqual(response.status_code, 400)
        self.assertIn("Semester(s) for Reprint", str(response.data))
        request.refresh_from_db()
        self.assertEqual(request.current_status, "DRAFT")
        self.assertFalse(RequestFeeLine.objects.filter(request_id=request).exists())

    def test_submitted_fee_line_is_unchanged_after_rate_update(self):
        request = self.create_draft(
            "DYNAMIC-FEE-REQUEST-4",
            "Individual Semester Mark Statement",
            ["Semester 1", "Semester 2", "Semester 3"],
        )

        response = self.submit(request, acknowledged=True)
        self.assertEqual(response.status_code, 200)

        self.per_semester_component.amount = Decimal("250.00")
        self.per_semester_component.save(update_fields=["amount"])

        fee_line = RequestFeeLine.objects.get(request_id=request)
        payment = Payment.objects.get(request_id=request)
        self.assertEqual(fee_line.unit_amount, Decimal("200.00"))
        self.assertEqual(fee_line.line_total, Decimal("600.00"))
        self.assertEqual(payment.amount, Decimal("600.00"))
