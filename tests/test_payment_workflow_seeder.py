from decimal import Decimal

from django.test import TestCase

from apps.accounts.models import Role
from apps.departments.models import ServiceDepartment
from apps.services.models import Service, ServiceFeeComponent
from apps.workflow.models import WorkflowStep
from seeders.payment_workflow_seeder import run


class PaymentWorkflowSeederTests(TestCase):
    def setUp(self):
        self.staff_role = Role.objects.create(name="SERVICE_DEPT_STAFF")
        department = ServiceDepartment.objects.create(
            code="PAY-SEED",
            name="Payment Seeder Department",
        )
        self.service = Service.objects.create(
            code="PAY-SEED-001",
            name="Component-priced service",
            service_department_id=department,
            base_fee=Decimal("0.00"),
        )
        self.verification_step = WorkflowStep.objects.create(
            service_id=self.service,
            step_order=1,
            step_name="Document Verification",
            step_kind="VERIFICATION",
            responsible_role_id=self.staff_role,
            allowed_actions=["FORWARD"],
        )
        ServiceFeeComponent.objects.create(
            service_id=self.service,
            label="Fixed charge",
            pricing_type="FIXED",
            amount=Decimal("300.00"),
            condition=None,
        )

    def test_adds_payment_step_for_active_fee_component_idempotently(self):
        result = run()

        self.assertEqual(result["created"], 1)
        payment_step = WorkflowStep.objects.get(
            service_id=self.service,
            step_kind="PAYMENT_VERIFY",
        )
        self.verification_step.refresh_from_db()
        self.assertEqual(payment_step.step_order, 1)
        self.assertEqual(payment_step.responsible_role_id, self.staff_role)
        self.assertEqual(
            payment_step.allowed_actions,
            ["CONFIRM_PAYMENT", "REJECT_PAYMENT"],
        )
        self.assertEqual(self.verification_step.step_order, 2)

        second_result = run()
        self.assertEqual(second_result["created"], 0)
        self.assertEqual(second_result["existing"], 1)
        self.assertEqual(
            WorkflowStep.objects.filter(
                service_id=self.service,
                step_kind="PAYMENT_VERIFY",
            ).count(),
            1,
        )
