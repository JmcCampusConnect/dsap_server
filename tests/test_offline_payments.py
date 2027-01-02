from decimal import Decimal

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import Role, User
from apps.accounts.role_constants import get_accessible_menus
from apps.departments.models import AcademicDepartment, ServiceDepartment
from apps.payments.models import Payment, PaymentStatuses, PaymentVerificationLog
from apps.payments.services import (
    PaymentFlowError,
    confirm_payment,
    reject_payment,
    submit_request,
)
from apps.requests.models import Request
from apps.services.models import Service
from apps.students.models import Student
from apps.workflow.models import WorkflowHistory, WorkflowStep


class OfflinePaymentFlowTestCase(TestCase):
    def setUp(self):
        self.staff_role = Role.objects.create(name="SERVICE_DEPT_STAFF")
        self.student_role = Role.objects.create(name="STUDENT")
        self.department = ServiceDepartment.objects.create(
            code="PAY-TEST",
            name="Payment Test Department",
        )
        self.staff = User.objects.create(
            username="payment-test-staff",
            email="payment-test-staff@example.test",
            password_hash="not-a-real-password",
            role_id=self.staff_role,
            service_department_id=self.department,
        )
        student_user = User.objects.create(
            username="payment-test-student",
            email="payment-test-student@example.test",
            password_hash="not-a-real-password",
            role_id=self.student_role,
        )
        academic_department = AcademicDepartment.objects.create(
            code="PAY-TEST",
            stream="AIDED",
            degree="B.Sc.",
            branch="Computer Science",
            type="UG",
            category="SCIENCE",
        )
        student = Student.objects.create(
            register_number="PAY-TEST-001",
            name="Payment Test Student",
            user_id=student_user,
            academic_department_id=academic_department,
            year_of_admission="2024",
            mobile_number="0000000000",
        )
        self.service = Service.objects.create(
            code="PAY-TEST",
            name="Paid Test Service",
            service_department_id=self.department,
            base_fee=Decimal("125.00"),
        )
        self.payment_step = WorkflowStep.objects.create(
            service_id=self.service,
            step_order=1,
            step_name="Payment Verification",
            step_kind="PAYMENT_VERIFY",
            responsible_role_id=self.staff_role,
            allowed_actions=["PAYMENT_CONFIRM", "PAYMENT_REJECT"],
        )
        self.verification_step = WorkflowStep.objects.create(
            service_id=self.service,
            step_order=2,
            step_name="Document Verification",
            step_kind="VERIFICATION",
            responsible_role_id=self.staff_role,
            allowed_actions=["FORWARD"],
        )
        self.processing_step = WorkflowStep.objects.create(
            service_id=self.service,
            step_order=3,
            step_name="Processing",
            step_kind="PROCESSING",
            responsible_role_id=self.staff_role,
            allowed_actions=["COMPLETE"],
        )
        self.student = student
        self.client = APIClient()

    def create_draft(self, number="PAY-TEST-REQUEST", *, service=None):
        service = service or self.service
        request = Request.objects.create(
            request_number=number,
            student_id=self.student,
            service_id=service,
            current_status="DRAFT",
        )
        payment = Payment.objects.create(
            request_id=request,
            amount=service.base_fee,
            payment_status=PaymentStatuses.PENDING,
        )
        return request, payment

    def create_additional_student(self, username, register_number):
        user = User.objects.create(
            username=username,
            email=f"{username}@example.test",
            password_hash="not-a-real-password",
            role_id=self.student_role,
        )
        return Student.objects.create(
            register_number=register_number,
            name=username,
            user_id=user,
            academic_department_id=self.student.academic_department_id,
            year_of_admission="2024",
            mobile_number="0000000000",
        )

    def create_request_with_payment(self, number, student, service):
        request = Request.objects.create(
            request_number=number,
            student_id=student,
            service_id=service,
            current_status="DRAFT",
        )
        payment = Payment.objects.create(
            request_id=request,
            amount=service.base_fee,
            payment_status=PaymentStatuses.PENDING,
        )
        return request, payment

    def confirm_data(self, **overrides):
        data = {
            "amount_received": Decimal("125.00"),
            "payment_date": timezone.localdate(),
            "receipt_number": "CHALLAN-001",
            "remarks": "Original stamped receipt checked.",
        }
        data.update(overrides)
        return data

    def test_paid_submission_requires_acknowledgement_and_enters_payment_stage(self):
        request, payment = self.create_draft()

        with self.assertRaises(PaymentFlowError) as error:
            submit_request(request, submitted_by=self.staff)
        self.assertEqual(error.exception.detail["code"], "OFFLINE_PAYMENT_ACK_REQUIRED")

        request.refresh_from_db()
        self.assertEqual(request.current_status, "DRAFT")

        submit_request(
            request,
            submitted_by=self.staff,
            offline_payment_acknowledged=True,
        )
        request.refresh_from_db()
        payment.refresh_from_db()
        self.assertEqual(request.current_status, "PAYMENT_PENDING")
        self.assertEqual(request.current_step_id, self.payment_step)
        self.assertEqual(payment.payment_status, PaymentStatuses.PENDING)

    def test_submit_api_requires_ack_and_returns_offline_payment_instructions(self):
        request, _ = self.create_draft()
        self.client.force_authenticate(user=self.student.user_id)

        rejected = self.client.post(
            f"/api/requests/{request.pk}/submit/",
            {},
            format="json",
            HTTP_HOST="localhost",
        )
        self.assertEqual(rejected.status_code, 400)
        self.assertEqual(rejected.data["code"], "OFFLINE_PAYMENT_ACK_REQUIRED")

        accepted = self.client.post(
            f"/api/requests/{request.pk}/submit/",
            {"offline_payment_acknowledged": True},
            format="json",
            HTTP_HOST="localhost",
        )
        self.assertEqual(accepted.status_code, 200)
        self.assertEqual(accepted.data["current_status"], "PAYMENT_PENDING")
        self.assertEqual(accepted.data["submission"]["fee_amount"], "125.00")
        self.assertEqual(len(accepted.data["submission"]["instructions"]), 3)
        self.assertNotIn("payment_due_at", accepted.data["submission"])
        self.assertNotIn("office_address", accepted.data["submission"])
        self.assertNotIn(
            "office_address", accepted.data["service"]["department"]
        )

    def test_free_service_skips_payment_verification(self):
        free_service = Service.objects.create(
            code="PAY-FREE",
            name="Free Test Service",
            service_department_id=self.department,
            base_fee=Decimal("0.00"),
        )
        verification_step = WorkflowStep.objects.create(
            service_id=free_service,
            step_order=1,
            step_name="Document Verification",
            step_kind="VERIFICATION",
            responsible_role_id=self.staff_role,
            allowed_actions=["FORWARD"],
        )
        request, payment = self.create_draft("PAY-FREE-REQUEST", service=free_service)

        submit_request(request, submitted_by=self.staff)
        request.refresh_from_db()
        payment.refresh_from_db()
        self.assertEqual(request.current_status, "SUBMITTED")
        self.assertEqual(request.current_step_id, verification_step)
        self.assertEqual(payment.payment_status, PaymentStatuses.SUCCESS)

    def test_staff_confirmation_advances_request_and_records_history(self):
        request, payment = self.create_draft()
        submit_request(
            request,
            submitted_by=self.staff,
            offline_payment_acknowledged=True,
        )

        confirmed = confirm_payment(payment, self.staff, self.confirm_data())
        request.refresh_from_db()
        self.assertEqual(confirmed.payment_status, PaymentStatuses.SUCCESS)
        self.assertEqual(request.current_status, "SUBMITTED")
        self.assertEqual(request.current_step_id, self.verification_step)
        self.assertEqual(
            PaymentVerificationLog.objects.filter(
                payment=payment,
                action=PaymentVerificationLog.CONFIRM,
            ).count(),
            1,
        )
        self.assertTrue(
            WorkflowHistory.objects.filter(
                request_id=request,
                action="PAYMENT_CONFIRM",
                step_id=self.payment_step,
            ).exists()
        )

    def test_confirm_api_accepts_reduced_payment_details(self):
        request, payment = self.create_draft()
        submit_request(
            request,
            submitted_by=self.staff,
            offline_payment_acknowledged=True,
        )
        self.client.force_authenticate(user=self.staff)

        response = self.client.post(
            f"/api/payments/{payment.pk}/confirm/",
            self.confirm_data(),
            format="json",
            HTTP_HOST="localhost",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["payment_status"], PaymentStatuses.SUCCESS)
        self.assertEqual(response.data["amount_received"], "125.00")
        self.assertEqual(response.data["receipt_number"], "CHALLAN-001")
        self.assertEqual(response.data["service_code"], request.service_id.code)
        self.assertEqual(response.data["current_step_name"], self.verification_step.step_name)
        self.assertNotIn("gateway_txn_id", response.data)
        self.assertNotIn("payment_method", response.data)
        self.assertNotIn("payment_mode", response.data)
        self.assertNotIn("bank_name", response.data)
        self.assertNotIn("bank_branch", response.data)
        history = response.data["verification_history"][0]
        self.assertEqual(history["action"], "Confirm")
        self.assertEqual(history["receipt_number"], "CHALLAN-001")
        self.assertNotIn("payment_mode", history)
        self.assertNotIn("bank_name", history)
        self.assertNotIn("bank_branch", history)

    def test_amount_mismatch_does_not_confirm_or_advance(self):
        request, payment = self.create_draft()
        submit_request(
            request,
            submitted_by=self.staff,
            offline_payment_acknowledged=True,
        )

        with self.assertRaises(PaymentFlowError) as error:
            confirm_payment(
                payment,
                self.staff,
                self.confirm_data(amount_received=Decimal("100.00")),
            )
        self.assertEqual(error.exception.detail["code"], "AMOUNT_MISMATCH")
        payment.refresh_from_db()
        request.refresh_from_db()
        self.assertEqual(payment.payment_status, PaymentStatuses.PENDING)
        self.assertEqual(request.current_status, "PAYMENT_PENDING")

    def test_rejection_is_append_only_and_a_retry_can_be_confirmed(self):
        request, payment = self.create_draft()
        submit_request(
            request,
            submitted_by=self.staff,
            offline_payment_acknowledged=True,
        )
        reject_payment(payment, self.staff, "Bank stamp is missing.")
        request.refresh_from_db()
        payment.refresh_from_db()
        self.assertEqual(request.current_status, "PAYMENT_ISSUE")
        self.assertEqual(payment.payment_status, PaymentStatuses.ISSUE)

        confirm_payment(
            payment,
            self.staff,
            self.confirm_data(receipt_number="CHALLAN-RETRY"),
        )
        self.assertEqual(
            PaymentVerificationLog.objects.filter(payment=payment).count(),
            2,
        )
        self.assertEqual(
            list(
                PaymentVerificationLog.objects.filter(payment=payment)
                .order_by("id")
                .values_list("action", flat=True)
            ),
            ["Reject", "Confirm"],
        )

    def test_receipt_number_is_unique_case_insensitively(self):
        first_request, first_payment = self.create_draft()
        submit_request(
            first_request,
            submitted_by=self.staff,
            offline_payment_acknowledged=True,
        )
        confirm_payment(
            first_payment,
            self.staff,
            self.confirm_data(receipt_number="SAME-RECEIPT"),
        )

        second_request, second_payment = self.create_draft("PAY-TEST-REQUEST-2")
        submit_request(
            second_request,
            submitted_by=self.staff,
            offline_payment_acknowledged=True,
        )
        with self.assertRaises(PaymentFlowError) as error:
            confirm_payment(
                second_payment,
                self.staff,
                self.confirm_data(receipt_number="same-receipt"),
            )
        self.assertEqual(error.exception.detail["code"], "DUPLICATE_RECEIPT")

    def test_pending_endpoint_is_scoped_to_staff_department(self):
        other_department = ServiceDepartment.objects.create(
            code="PAY-OTHER",
            name="Other Payment Department",
        )
        other_service = Service.objects.create(
            code="PAY-OTHER",
            name="Other Paid Service",
            service_department_id=other_department,
            base_fee=Decimal("20.00"),
        )
        WorkflowStep.objects.create(
            service_id=other_service,
            step_order=1,
            step_name="Payment Verification",
            step_kind="PAYMENT_VERIFY",
            responsible_role_id=self.staff_role,
            allowed_actions=["PAYMENT_CONFIRM"],
        )
        WorkflowStep.objects.create(
            service_id=other_service,
            step_order=2,
            step_name="Document Verification",
            step_kind="VERIFICATION",
            responsible_role_id=self.staff_role,
            allowed_actions=["FORWARD"],
        )
        own_request, _ = self.create_draft()
        other_request, _ = self.create_draft(
            "PAY-OTHER-REQUEST",
            service=other_service,
        )
        submit_request(
            own_request,
            submitted_by=self.staff,
            offline_payment_acknowledged=True,
        )
        submit_request(
            other_request,
            submitted_by=self.staff,
            offline_payment_acknowledged=True,
        )

        self.client.force_authenticate(user=self.staff)
        response = self.client.get(
            "/api/payments/pending/?status=PENDING", HTTP_HOST="localhost"
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [item["request_number"] for item in response.data["results"]],
            [own_request.request_number],
        )
        self.assertEqual(
            response.data["results"][0]["service_code"],
            own_request.service_id.code,
        )

    def test_payment_history_menu_is_granted_to_admin_staff_and_system_admin(self):
        for role_name in (
            "SERVICE_DEPT_ADMIN",
            "SERVICE_DEPT_STAFF",
            "SYSTEM_ADMIN",
            "STUDENT",
        ):
            with self.subTest(role=role_name):
                self.assertIn("payment_history", get_accessible_menus(role_name))

    def test_payment_history_is_department_scoped_and_includes_completed_payments(self):
        other_department = ServiceDepartment.objects.create(
            code="PAY-OTHER",
            name="Other Payment Department",
        )
        other_service = Service.objects.create(
            code="PAY-OTHER",
            name="Other Paid Service",
            service_department_id=other_department,
            base_fee=Decimal("20.00"),
        )
        own_request, own_payment = self.create_draft("PAY-HISTORY-OWN")
        own_payment.payment_status = PaymentStatuses.SUCCESS
        own_payment.save(update_fields=["payment_status"])
        other_request, other_payment = self.create_draft(
            "PAY-HISTORY-OTHER",
            service=other_service,
        )

        admin_role = Role.objects.create(name="SERVICE_DEPT_ADMIN")
        department_admin = User.objects.create(
            username="payment-history-admin",
            email="payment-history-admin@example.test",
            password_hash="not-a-real-password",
            role_id=admin_role,
            service_department_id=self.department,
        )

        for user in (self.staff, department_admin):
            with self.subTest(role=user.role_name):
                self.client.force_authenticate(user=user)
                response = self.client.get(
                    f"/api/payments/history/?department={other_department.pk}",
                    HTTP_HOST="localhost",
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(
                    [item["request_number"] for item in response.data["results"]],
                    [own_request.request_number],
                )
                self.assertEqual(
                    response.data["results"][0]["payment_status"],
                    PaymentStatuses.SUCCESS,
                )
                own_detail = self.client.get(
                    f"/api/payments/{own_payment.pk}/",
                    HTTP_HOST="localhost",
                )
                other_detail = self.client.get(
                    f"/api/payments/{other_payment.pk}/",
                    HTTP_HOST="localhost",
                )
                self.assertEqual(own_detail.status_code, 200)
                self.assertEqual(other_detail.status_code, 403)

        system_admin_role = Role.objects.create(name="SYSTEM_ADMIN")
        system_admin = User.objects.create(
            username="payment-history-system-admin",
            email="payment-history-system-admin@example.test",
            password_hash="not-a-real-password",
            role_id=system_admin_role,
        )
        self.client.force_authenticate(user=system_admin)
        response = self.client.get("/api/payments/history/", HTTP_HOST="localhost")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            {item["request_number"] for item in response.data["results"]},
            {own_request.request_number, other_request.request_number},
        )

    def test_student_department_filter_keeps_requests_and_payments_owned(self):
        other_department = ServiceDepartment.objects.create(
            code="PAY-STUDENT-OTHER",
            name="Other Student Payment Department",
        )
        other_service = Service.objects.create(
            code="PAY-STUDENT-OTHER",
            name="Other Student Paid Service",
            service_department_id=other_department,
            base_fee=Decimal("30.00"),
        )
        own_request, _ = self.create_draft(
            "PAY-STUDENT-DEPT-OWN",
            service=self.service,
        )
        self.create_draft(
            "PAY-STUDENT-DEPT-OWN-OTHER",
            service=other_service,
        )
        other_student = self.create_additional_student(
            "payment-history-other-student",
            "PAY-TEST-002",
        )
        self.create_request_with_payment(
            "PAY-STUDENT-DEPT-FOREIGN",
            other_student,
            self.service,
        )

        self.client.force_authenticate(user=self.student.user_id)
        filtered_payments = self.client.get(
            f"/api/payments/history/?department={self.department.pk}",
            HTTP_HOST="localhost",
        )
        self.assertEqual(filtered_payments.status_code, 200)
        self.assertEqual(
            [item["request_number"] for item in filtered_payments.data["results"]],
            [own_request.request_number],
        )

        filtered_requests = self.client.get(
            f"/api/requests/my/?department={self.department.pk}",
            HTTP_HOST="localhost",
        )
        self.assertEqual(filtered_requests.status_code, 200)
        self.assertEqual(
            [item["request_number"] for item in filtered_requests.data["results"]],
            [own_request.request_number],
        )

        unfiltered_requests = self.client.get(
            "/api/requests/my/",
            HTTP_HOST="localhost",
        )
        self.assertEqual(unfiltered_requests.status_code, 200)
        self.assertEqual(unfiltered_requests.data["count"], 2)

        invalid_department_requests = self.client.get(
            "/api/requests/my/?department=not-a-number",
            HTTP_HOST="localhost",
        )
        self.assertEqual(invalid_department_requests.status_code, 200)
        self.assertEqual(invalid_department_requests.data["count"], 2)

        invalid_department_payments = self.client.get(
            "/api/payments/history/?department=not-a-number",
            HTTP_HOST="localhost",
        )
        self.assertEqual(invalid_department_payments.status_code, 200)
        self.assertEqual(invalid_department_payments.data["count"], 2)
    def test_system_admin_department_filter_only_returns_selected_department(self):
        other_department = ServiceDepartment.objects.create(
            code="PAY-ADMIN-OTHER",
            name="Other Admin Payment Department",
        )
        other_service = Service.objects.create(
            code="PAY-ADMIN-OTHER",
            name="Other Admin Paid Service",
            service_department_id=other_department,
            base_fee=Decimal("40.00"),
        )
        self.create_draft("PAY-ADMIN-DEPT-OWN", service=self.service)
        other_request, other_payment = self.create_draft(
            "PAY-ADMIN-DEPT-OTHER",
            service=other_service,
        )
        other_payment.payment_status = PaymentStatuses.SUCCESS
        other_payment.save(update_fields=["payment_status"])
        system_admin_role = Role.objects.create(name="SYSTEM_ADMIN")
        system_admin = User.objects.create(
            username="payment-history-filter-admin",
            email="payment-history-filter-admin@example.test",
            password_hash="not-a-real-password",
            role_id=system_admin_role,
        )

        self.client.force_authenticate(user=system_admin)
        response = self.client.get(
            f"/api/payments/history/?department={other_department.pk}"
            f"&status={PaymentStatuses.SUCCESS}&service={other_service.pk}",
            HTTP_HOST="localhost",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [item["request_number"] for item in response.data["results"]],
            [other_request.request_number],
        )

    def test_payment_history_department_filter_ignores_invalid_and_empty_departments(self):
        self.create_draft("PAY-INVALID-DEPT-REQUEST")
        empty_department = ServiceDepartment.objects.create(
            code="PAY-EMPTY",
            name="Empty Payment Department",
        )
        Service.objects.create(
            code="PAY-EMPTY",
            name="Service With No Payments",
            service_department_id=empty_department,
            base_fee=Decimal("50.00"),
        )
        system_admin_role = Role.objects.create(name="SYSTEM_ADMIN")
        system_admin = User.objects.create(
            username="payment-history-invalid-filter-admin",
            email="payment-history-invalid-filter-admin@example.test",
            password_hash="not-a-real-password",
            role_id=system_admin_role,
        )

        self.client.force_authenticate(user=system_admin)
        unfiltered = self.client.get(
            "/api/payments/history/",
            HTTP_HOST="localhost",
        )
        invalid_filter = self.client.get(
            "/api/payments/history/?department=not-a-number",
            HTTP_HOST="localhost",
        )
        self.assertEqual(unfiltered.status_code, 200)
        self.assertEqual(invalid_filter.status_code, 200)
        self.assertEqual(invalid_filter.data["count"], unfiltered.data["count"])
        self.assertEqual(
            [item["request_number"] for item in invalid_filter.data["results"]],
            [item["request_number"] for item in unfiltered.data["results"]],
        )

        empty_department_response = self.client.get(
            f"/api/payments/history/?department={empty_department.pk}",
            HTTP_HOST="localhost",
        )
        self.assertEqual(empty_department_response.status_code, 200)
        self.assertEqual(empty_department_response.data["count"], 0)
        self.assertEqual(empty_department_response.data["results"], [])

    def test_payment_history_endpoint_is_read_only(self):
        _, payment = self.create_draft("PAY-HISTORY-READONLY")
        self.client.force_authenticate(user=self.staff)

        for method in ("post", "put", "patch", "delete"):
            with self.subTest(method=method):
                response = getattr(self.client, method)(
                    "/api/payments/history/",
                    {"payment_status": PaymentStatuses.SUCCESS},
                    format="json",
                    HTTP_HOST="localhost",
                )
                self.assertEqual(response.status_code, 405)
        payment.refresh_from_db()
        self.assertEqual(payment.payment_status, PaymentStatuses.PENDING)

    def test_department_admin_can_update_only_own_department_profile(self):
        admin_role = Role.objects.create(name="SERVICE_DEPT_ADMIN")
        department_admin = User.objects.create(
            username="payment-test-admin",
            email="payment-test-admin@example.test",
            password_hash="not-a-real-password",
            role_id=admin_role,
            service_department_id=self.department,
        )
        other_department = ServiceDepartment.objects.create(
            code="PAY-OTHER",
            name="Other Payment Department",
        )
        self.client.force_authenticate(user=department_admin)

        updated = self.client.patch(
            f"/api/service-departments/{self.department.pk}/",
            {"name": "Updated Payment Department", "is_active": False},
            format="json",
            HTTP_HOST="localhost",
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.data["name"], "Updated Payment Department")
        self.assertIs(updated.data["is_active"], True)
        self.assertNotIn("office_address", updated.data)

        forbidden = self.client.patch(
            f"/api/service-departments/{other_department.pk}/",
            {"name": "Not allowed"},
            HTTP_HOST="localhost",
        )
        self.assertEqual(forbidden.status_code, 404)

    def test_system_admin_can_create_and_filter_departments_by_boolean_status(self):
        system_admin_role = Role.objects.create(name="SYSTEM_ADMIN")
        system_admin = User.objects.create(
            username="payment-test-system-admin",
            email="payment-test-system-admin@example.test",
            password_hash="not-a-real-password",
            role_id=system_admin_role,
        )
        self.client.force_authenticate(user=system_admin)

        created = self.client.post(
            "/api/service-departments/",
            {"code": "BOOL-TEST", "name": "Boolean Status Department", "is_active": False},
            format="json",
            HTTP_HOST="localhost",
        )
        self.assertEqual(created.status_code, 201)
        self.assertIs(created.data["is_active"], False)
        self.assertNotIn("office_address", created.data)

        filtered = self.client.get(
            "/api/service-departments/?is_active=false",
            HTTP_HOST="localhost",
        )
        self.assertEqual(filtered.status_code, 200)
        self.assertIn(
            created.data["id"],
            [department["id"] for department in filtered.data["results"]],
        )
        invalid = self.client.post(
            "/api/service-departments/",
            {"code": "BOOL-INVALID", "name": "Invalid Status", "is_active": "active"},
            format="json",
            HTTP_HOST="localhost",
        )
        self.assertEqual(invalid.status_code, 400)

    def test_student_cannot_confirm_or_reject_payment(self):
        request, payment = self.create_draft()
        submit_request(request, submitted_by=self.staff, offline_payment_acknowledged=True)
        self.client.force_authenticate(user=self.student.user_id)

        confirm_res = self.client.post(
            f"/api/payments/{payment.pk}/confirm/",
            self.confirm_data(),
            format="json",
            HTTP_HOST="localhost",
        )
        self.assertEqual(confirm_res.status_code, 403)

        reject_res = self.client.post(
            f"/api/payments/{payment.pk}/reject/",
            {"reason": "Invalid payment"},
            format="json",
            HTTP_HOST="localhost",
        )
        self.assertEqual(reject_res.status_code, 403)

    def test_other_department_staff_cannot_confirm_or_reject_payment(self):
        other_dept = ServiceDepartment.objects.create(code="OTHER", name="Other Dept")
        other_staff = User.objects.create(
            username="other-staff",
            email="other-staff@example.test",
            password_hash="not-a-real-password",
            role_id=self.staff_role,
            service_department_id=other_dept,
        )
        request, payment = self.create_draft()
        submit_request(request, submitted_by=self.staff, offline_payment_acknowledged=True)
        self.client.force_authenticate(user=other_staff)

        confirm_res = self.client.post(
            f"/api/payments/{payment.pk}/confirm/",
            self.confirm_data(),
            format="json",
            HTTP_HOST="localhost",
        )
        self.assertEqual(confirm_res.status_code, 403)

        reject_res = self.client.post(
            f"/api/payments/{payment.pk}/reject/",
            {"reason": "Invalid payment"},
            format="json",
            HTTP_HOST="localhost",
        )
        self.assertEqual(reject_res.status_code, 403)

    def test_rejection_requires_reason(self):
        request, payment = self.create_draft()
        submit_request(request, submitted_by=self.staff, offline_payment_acknowledged=True)

        with self.assertRaises(PaymentFlowError) as error:
            reject_payment(payment, self.staff, "   ")
        self.assertEqual(error.exception.detail["code"], "REJECTION_REASON_REQUIRED")

        self.client.force_authenticate(user=self.staff)
        res = self.client.post(
            f"/api/payments/{payment.pk}/reject/",
            {"reason": ""},
            format="json",
            HTTP_HOST="localhost",
        )
        self.assertEqual(res.status_code, 400)

    def test_generic_workflow_endpoints_cannot_bypass_payment_verification(self):
        request, payment = self.create_draft()
        submit_request(request, submitted_by=self.staff, offline_payment_acknowledged=True)
        self.client.force_authenticate(user=self.staff)

        forward_res = self.client.post(
            f"/api/department-queue/{request.pk}/forward/",
            {"remarks": "Trying to bypass payment"},
            format="json",
            HTTP_HOST="localhost",
        )
        self.assertEqual(forward_res.status_code, 409)
        self.assertEqual(forward_res.data["code"], "PAYMENT_NOT_VERIFIED")

        return_res = self.client.post(
            f"/api/department-queue/{request.pk}/return/",
            {"remarks": "Returning before payment"},
            format="json",
            HTTP_HOST="localhost",
        )
        self.assertEqual(return_res.status_code, 409)
        self.assertEqual(return_res.data["code"], "PAYMENT_NOT_VERIFIED")

    def test_cannot_confirm_already_confirmed_payment(self):
        request, payment = self.create_draft()
        submit_request(request, submitted_by=self.staff, offline_payment_acknowledged=True)
        confirm_payment(payment, self.staff, self.confirm_data())

        with self.assertRaises(PaymentFlowError) as error:
            confirm_payment(payment, self.staff, self.confirm_data())
        self.assertEqual(error.exception.detail["code"], "PAYMENT_ALREADY_VERIFIED")
