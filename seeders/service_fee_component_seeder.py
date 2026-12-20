from __future__ import annotations
from decimal import Decimal
from typing import Any

from django.db import transaction

try:
    from apps.services.models import Service, ServiceFeeComponent, ServiceField
    HAS_MODELS = True
except Exception as exc:
    Service = None
    ServiceFeeComponent = None
    ServiceField = None
    HAS_MODELS = False
    print(f"Models could not be imported: {exc}")


def run() -> dict[str, Any]:
    if not HAS_MODELS:
        return {"created": 0, "existing": 0, "skipped": True}

    try:
        service = Service.objects.get(code="COE-005")
    except Service.DoesNotExist:
        print("  Error: Service 'COE-005' not found. Please run service_seeder first.")
        return {"created": 0, "existing": 0, "skipped": True}

    fields = {
        "Reprint of Mark Statement Required": ServiceField.objects.filter(
            service_id=service,
            field_label="Reprint of Mark Statement Required",
        ).first(),
        "Semester(s) for Reprint": ServiceField.objects.filter(
            service_id=service,
            field_label="Semester(s) for Reprint",
        ).first(),
    }
    missing_fields = [label for label, field in fields.items() if field is None]
    if missing_fields:
        for label in missing_fields:
            print(
                f"  Error: ServiceField '{label}' not found for 'COE-005'. "
                "Please run service_field_seeder first."
            )
        return {"created": 0, "existing": 0, "skipped": True}

    reprint_field = fields["Reprint of Mark Statement Required"]
    semesters_field = fields["Semester(s) for Reprint"]

    with transaction.atomic():
        ServiceFeeComponent.objects.filter(service_id=service).delete()
        ServiceFeeComponent.objects.create(
            service_id=service,
            label="Individual semester mark statement (per semester)",
            pricing_type="PER_UNIT",
            amount=Decimal("200.00"),
            quantity_field_id=semesters_field,
            condition={
                "depends_on_field_id": reprint_field.id,
                "operator": "in",
                "value": [
                    "Individual Semester Mark Statement",
                    "Both Individual and Consolidated",
                ],
            },
            display_order=1,
        )
        ServiceFeeComponent.objects.create(
            service_id=service,
            label="Consolidated mark statement",
            pricing_type="FIXED",
            amount=Decimal("300.00"),
            condition={
                "depends_on_field_id": reprint_field.id,
                "operator": "in",
                "value": [
                    "Consolidated Mark Statement",
                    "Both Individual and Consolidated",
                ],
            },
            display_order=2,
        )

    print("  Configured 2 fee components for COE-005 (Name Correction MS).")
    return {"created": 2, "existing": 0, "skipped": False}
