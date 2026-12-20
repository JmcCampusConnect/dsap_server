from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

from apps.accounts.models import Role, User
from apps.accounts.role_constants import Roles
from apps.audit.models import AuditLog
from apps.departments.models import ServiceDepartment
from apps.services.models import Service, ServiceFeeComponent, ServiceField


class ServiceFeeComponentAPITests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.department = ServiceDepartment.objects.create(
            code="FEE-TEST",
            name="Fee Test Department",
        )
        self.other_department = ServiceDepartment.objects.create(
            code="FEE-OTHER",
            name="Other Fee Department",
        )
        self.service = Service.objects.create(
            code="FEE-001",
            name="Fee Test Service",
            service_department_id=self.department,
        )
        self.other_service = Service.objects.create(
            code="FEE-002",
            name="Other Service",
            service_department_id=self.other_department,
        )
        self.checkbox_field = ServiceField.objects.create(
            service_id=self.service,
            field_label="Items",
            field_type="CHECKBOX",
            options_json=["First", "Second"],
        )
        self.other_checkbox_field = ServiceField.objects.create(
            service_id=self.other_service,
            field_label="Other items",
            field_type="CHECKBOX",
            options_json=["Other"],
        )

        admin_role = Role.objects.create(name=Roles.SERVICE_DEPT_ADMIN)
        staff_role = Role.objects.create(name=Roles.SERVICE_DEPT_STAFF)
        self.admin = User.objects.create(
            username="fee_component_admin",
            email="fee-admin@example.com",
            password_hash="hashed",
            role_id=admin_role,
            service_department_id=self.department,
        )
        self.staff = User.objects.create(
            username="fee_component_staff",
            email="fee-staff@example.com",
            password_hash="hashed",
            role_id=staff_role,
            service_department_id=self.department,
        )
        self.url = f"/api/services/{self.service.id}/fee-components/"

    def component_payload(self):
        return {
            "label": "Per item fee",
            "pricing_type": "PER_UNIT",
            "amount": "25.00",
            "quantity_field_id": self.checkbox_field.id,
            "condition": None,
        }

    def test_create_update_and_delete_are_audited(self):
        self.client.force_authenticate(user=self.admin)

        create_response = self.client.post(
            self.url,
            self.component_payload(),
            format="json",
        )
        self.assertEqual(create_response.status_code, status.HTTP_201_CREATED)
        component_id = create_response.data["id"]
        self.assertEqual(create_response.data["display_order"], 1)
        self.assertTrue(
            AuditLog.objects.filter(action="CREATE", object_id=str(component_id)).exists()
        )

        update_response = self.client.patch(
            f"{self.url}{component_id}/",
            {"amount": "30.00"},
            format="json",
        )
        self.assertEqual(update_response.status_code, status.HTTP_200_OK)
        self.assertEqual(update_response.data["amount"], "30.00")
        self.assertTrue(
            AuditLog.objects.filter(action="UPDATE", object_id=str(component_id)).exists()
        )

        delete_response = self.client.delete(f"{self.url}{component_id}/")
        self.assertEqual(delete_response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(ServiceFeeComponent.objects.filter(id=component_id).exists())
        self.assertTrue(
            AuditLog.objects.filter(action="DELETE", object_id=str(component_id)).exists()
        )

    def test_model_validation_rejects_missing_or_foreign_quantity_fields(self):
        self.client.force_authenticate(user=self.admin)

        missing_quantity_response = self.client.post(
            self.url,
            {
                **self.component_payload(),
                "quantity_field_id": None,
            },
            format="json",
        )
        self.assertEqual(missing_quantity_response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("quantity_field_id", missing_quantity_response.data)

        foreign_quantity_response = self.client.post(
            self.url,
            {
                **self.component_payload(),
                "quantity_field_id": self.other_checkbox_field.id,
            },
            format="json",
        )
        self.assertEqual(foreign_quantity_response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("quantity_field_id", foreign_quantity_response.data)

        fixed_with_quantity_response = self.client.post(
            self.url,
            {
                "label": "Invalid fixed fee",
                "pricing_type": "FIXED",
                "amount": "25.00",
                "quantity_field_id": self.checkbox_field.id,
            },
            format="json",
        )
        self.assertEqual(fixed_with_quantity_response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("quantity_field_id", fixed_with_quantity_response.data)

        negative_amount_response = self.client.post(
            self.url,
            {
                "label": "Invalid negative fee",
                "pricing_type": "FIXED",
                "amount": "-1.00",
                "quantity_field_id": None,
            },
            format="json",
        )
        self.assertEqual(negative_amount_response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("amount", negative_amount_response.data)

    def test_department_scope_and_read_only_staff_access(self):
        self.client.force_authenticate(user=self.admin)
        create_response = self.client.post(
            self.url,
            self.component_payload(),
            format="json",
        )
        self.assertEqual(create_response.status_code, status.HTTP_201_CREATED)

        self.client.force_authenticate(user=self.staff)
        list_response = self.client.get(self.url)
        self.assertEqual(list_response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(list_response.data), 1)
        self.assertEqual(
            self.client.post(self.url, self.component_payload(), format="json").status_code,
            status.HTTP_403_FORBIDDEN,
        )

        other_service_url = f"/api/services/{self.other_service.id}/fee-components/"
        self.assertEqual(
            self.client.get(other_service_url).status_code,
            status.HTTP_404_NOT_FOUND,
        )
