from decimal import Decimal

from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

from apps.accounts.models import Role, User
from apps.accounts.role_constants import Roles
from apps.departments.models import ServiceDepartment
from apps.requests.models import RequestFeeLine
from apps.services.models import Service, ServiceFeeComponent, ServiceField


class ServiceFeeQuoteTests(TestCase):
    def setUp(self):
        self.student_role, _ = Role.objects.get_or_create(name=Roles.STUDENT)
        self.student = User.objects.create(
            username="fee-quote-student",
            email="fee-quote-student@example.test",
            password_hash="dummy_hash",
            role_id=self.student_role,
        )
        self.department = ServiceDepartment.objects.create(
            code="FEE-QUOTE",
            name="Fee Quote Department",
        )
        self.service = Service.objects.create(
            code="FEE-QUOTE-001",
            name="Fee Quote Service",
            service_department_id=self.department,
            base_fee=Decimal("0.00"),
            status=True,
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
            field_label="Semesters",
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
        ServiceFeeComponent.objects.create(
            service_id=self.service,
            label="Per semester",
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
            label="Consolidated",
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
        self.client.force_authenticate(user=self.student)
        self.url = f"/api/services/{self.service.id}/fee-quote/"

    def test_valid_quote_returns_calculated_lines_without_writing(self):
        fee_line_count = RequestFeeLine.objects.count()

        response = self.client.post(
            self.url,
            {
                "answers": {
                    str(self.reprint_field.id): "Both Individual and Consolidated",
                    str(self.semesters_field.id): [
                        "Semester 1",
                        "Semester 2",
                        "Semester 3",
                    ],
                },
                "amount": "0.01",
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data, {
            "total": "900.00",
            "lines": [
                {
                    "label": "Per semester",
                    "quantity": 3,
                    "unit_amount": "200.00",
                    "line_total": "600.00",
                },
                {
                    "label": "Consolidated",
                    "quantity": 1,
                    "unit_amount": "300.00",
                    "line_total": "300.00",
                },
            ],
        })
        self.assertEqual(RequestFeeLine.objects.count(), fee_line_count)

    def test_free_quote_returns_zero_total(self):
        response = self.client.post(
            self.url,
            {
                "answers": {
                    str(self.reprint_field.id): "No Reprint Needed",
                    str(self.semesters_field.id): ["Semester 1"],
                },
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data, {"total": "0.00", "lines": []})

    def test_missing_or_non_object_answers_return_bad_request(self):
        for body in ({}, {"answers": []}, {"answers": None}):
            with self.subTest(body=body):
                response = self.client.post(self.url, body, format="json")
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_unknown_or_inactive_service_returns_not_found(self):
        unknown_response = self.client.post(
            "/api/services/999999/fee-quote/",
            {"answers": {}},
            format="json",
        )
        self.assertEqual(unknown_response.status_code, status.HTTP_404_NOT_FOUND)

        self.service.status = False
        self.service.save(update_fields=["status"])
        inactive_response = self.client.post(
            self.url,
            {"answers": {}},
            format="json",
        )
        self.assertEqual(inactive_response.status_code, status.HTTP_404_NOT_FOUND)

    def test_non_student_is_forbidden(self):
        staff_role, _ = Role.objects.get_or_create(name=Roles.SERVICE_DEPT_STAFF)
        staff = User.objects.create(
            username="fee-quote-staff",
            email="fee-quote-staff@example.test",
            password_hash="dummy_hash",
            role_id=staff_role,
        )
        self.client.force_authenticate(user=staff)

        response = self.client.post(self.url, {"answers": {}}, format="json")

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
