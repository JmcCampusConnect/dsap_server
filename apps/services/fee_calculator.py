import json
from decimal import Decimal


def to_list(raw):
    if raw is None or raw == "":
        return []
    if isinstance(raw, list):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, list):
            return parsed
        return [value.strip() for value in raw.split(",") if value.strip()]
    return [raw]


def condition_matches(condition, answers):
    if not condition:
        return True
    if not isinstance(condition, dict):
        return False

    operator = condition.get("operator")
    if operator not in {"in", "equals"}:
        return False

    answer_values = to_list(answers.get(condition.get("depends_on_field_id")))
    condition_values = to_list(condition.get("value"))
    return any(value in condition_values for value in answer_values)


def calculate_fee(service, answers):
    total = Decimal(str(service.base_fee))
    lines = []

    components = service.fee_components.filter(is_active=True).order_by(
        "display_order",
        "id",
    )
    for component in components:
        if not condition_matches(component.condition, answers):
            continue

        if component.pricing_type == "FIXED":
            quantity = 1
        elif component.pricing_type == "PER_UNIT":
            quantity_field = component.quantity_field_id
            if quantity_field is None:
                raise ValueError("Per-unit fee components require a quantity field.")
            if not condition_matches(quantity_field.conditional_logic, answers):
                continue
            quantity = len(to_list(answers.get(quantity_field.id)))
            if quantity == 0:
                continue
        else:
            raise ValueError(f"Unsupported pricing type: {component.pricing_type}")

        unit_amount = Decimal(str(component.amount))
        line_total = unit_amount * quantity
        lines.append({
            "component": component,
            "label": component.label,
            "quantity": quantity,
            "unit_amount": unit_amount,
            "line_total": line_total,
        })
        total += line_total

    return total, lines
