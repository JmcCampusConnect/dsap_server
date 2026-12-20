from django.db import transaction
from rest_framework.exceptions import ValidationError

from apps.requests.models import RequestFeeLine, RequestFieldValue
from apps.services.fee_calculator import calculate_fee, condition_matches, to_list


@transaction.atomic
def apply_fee(request):
    answers = dict(
        RequestFieldValue.objects.filter(request_id=request)
        .order_by("id")
        .values_list("field_id_id", "field_value")
    )
    service = request.service_id
    total, lines = calculate_fee(service, answers)

    missing_quantity_fields = {}
    quantity_components = (
        service.fee_components.filter(is_active=True, pricing_type="PER_UNIT")
        .select_related("quantity_field_id")
    )
    for component in quantity_components:
        quantity_field = component.quantity_field_id
        if (
            quantity_field is not None
            and condition_matches(quantity_field.conditional_logic, answers)
            and not to_list(answers.get(quantity_field.id))
        ):
            missing_quantity_fields[quantity_field.id] = quantity_field.field_label

    if missing_quantity_fields:
        raise ValidationError({
            "field_values": [
                f"{label} must have at least one selection."
                for label in missing_quantity_fields.values()
            ]
        })

    RequestFeeLine.objects.filter(request_id=request).delete()
    RequestFeeLine.objects.bulk_create([
        RequestFeeLine(
            request_id=request,
            component_id=line["component"],
            label=line["label"],
            quantity=line["quantity"],
            unit_amount=line["unit_amount"],
            line_total=line["line_total"],
        )
        for line in lines
    ])
    return total
