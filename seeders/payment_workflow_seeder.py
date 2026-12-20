from __future__ import annotations

from typing import Any

from django.db import transaction
from django.db.models import F, Q

try:
    from apps.accounts.models import Role
    from apps.accounts.role_constants import Roles
    from apps.services.models import Service
    from apps.workflow.constants import AllowedActions, WorkflowStepKinds
    from apps.workflow.models import WorkflowStep

    HAS_MODELS = True
except Exception as exc:
    Role = None
    Roles = None
    Service = None
    AllowedActions = None
    WorkflowStepKinds = None
    WorkflowStep = None
    HAS_MODELS = False
    print(f"Models could not be imported: {exc}")


def _insert_payment_step(service: Service, role: Role) -> bool:
    steps = list(WorkflowStep.objects.filter(service_id=service).order_by("step_order", "id"))
    payment_step = next(
        (
            step
            for step in steps
            if step.step_kind == WorkflowStepKinds.PAYMENT_VERIFY
            or step.step_name.strip().casefold() == "payment verification"
        ),
        None,
    )
    if payment_step and payment_step.step_kind == WorkflowStepKinds.PAYMENT_VERIFY:
        return False

    other_steps = [step for step in steps if step != payment_step]
    with transaction.atomic():
        if steps:
            WorkflowStep.objects.filter(service_id=service).update(
                step_order=F("step_order") + 1000
            )

            for order, step in enumerate(other_steps, start=2):
                WorkflowStep.objects.filter(pk=step.pk).update(step_order=order)

        if payment_step:
            WorkflowStep.objects.filter(pk=payment_step.pk).update(
                step_name="Payment Verification",
                step_kind=WorkflowStepKinds.PAYMENT_VERIFY,
                responsible_role_id=role,
                allowed_actions=[
                    AllowedActions.CONFIRM_PAYMENT,
                    AllowedActions.REJECT_PAYMENT,
                ],
                step_order=1,
            )
        else:
            WorkflowStep.objects.create(
                service_id=service,
                step_order=1,
                step_name="Payment Verification",
                step_kind=WorkflowStepKinds.PAYMENT_VERIFY,
                responsible_role_id=role,
                allowed_actions=[
                    AllowedActions.CONFIRM_PAYMENT,
                    AllowedActions.REJECT_PAYMENT,
                ],
            )
    return True


def run() -> dict[str, Any]:
    if not HAS_MODELS:
        return {"created": 0, "existing": 0, "skipped": True}

    eligible_services = Service.objects.filter(
        Q(base_fee__gt=0)
        | Q(fee_components__is_active=True, fee_components__amount__gt=0)
    ).distinct()
    role = Role.objects.filter(name=Roles.SERVICE_DEPT_STAFF).first()
    if eligible_services.exists() and role is None:
        print(
            "  Error: SERVICE_DEPT_STAFF role not found. "
            "Please run role_seeder first."
        )
        return {"created": 0, "existing": 0, "skipped": True}

    created = 0
    existing = 0
    for service in eligible_services:
        if _insert_payment_step(service, role):
            created += 1
            print(f"  Added payment verification step for {service.code}.")
        else:
            existing += 1

    print(
        f"  Payment workflow setup complete. Added: {created}, already configured: {existing}."
    )
    return {"created": created, "existing": existing, "skipped": False}
