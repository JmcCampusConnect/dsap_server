import json
import unittest
from decimal import Decimal
from types import SimpleNamespace

from apps.services.fee_calculator import calculate_fee, condition_matches, to_list


class FeeComponentCollection(list):
    def filter(self, **kwargs):
        return FeeComponentCollection(
            component
            for component in self
            if all(getattr(component, key) == value for key, value in kwargs.items())
        )

    def order_by(self, *fields):
        components = list(self)
        for field in reversed(fields):
            components.sort(key=lambda component: getattr(component, field))
        return components


class FeeCalculatorTests(unittest.TestCase):
    def setUp(self):
        self.reprint_field = SimpleNamespace(id=1, conditional_logic=None)
        self.semesters_field = SimpleNamespace(
            id=2,
            conditional_logic={
                "depends_on_field_id": self.reprint_field.id,
                "operator": "in",
                "value": [
                    "Individual Semester Mark Statement",
                    "Both Individual and Consolidated",
                ],
            },
        )
        self.per_semester = SimpleNamespace(
            id=1,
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
            is_active=True,
        )
        self.consolidated = SimpleNamespace(
            id=2,
            label="Consolidated",
            pricing_type="FIXED",
            amount=Decimal("300.00"),
            quantity_field_id=None,
            condition={
                "depends_on_field_id": self.reprint_field.id,
                "operator": "in",
                "value": [
                    "Consolidated Mark Statement",
                    "Both Individual and Consolidated",
                ],
            },
            display_order=2,
            is_active=True,
        )
        self.service = SimpleNamespace(
            base_fee=Decimal("0.00"),
            fee_components=FeeComponentCollection([
                self.per_semester,
                self.consolidated,
            ]),
        )

    def calculate(self, reprint_answer, semesters):
        answers = {
            self.reprint_field.id: reprint_answer,
            self.semesters_field.id: json.dumps(semesters),
        }
        return calculate_fee(self.service, answers)

    def test_fee_totals(self):
        cases = [
            ("No Reprint Needed", [], Decimal("0.00")),
            (
                "Individual Semester Mark Statement",
                ["Sem 1", "Sem 3", "Sem 5"],
                Decimal("600.00"),
            ),
            ("Consolidated Mark Statement", [], Decimal("300.00")),
            (
                "Both Individual and Consolidated",
                ["Sem 1", "Sem 2"],
                Decimal("700.00"),
            ),
            (
                "Consolidated Mark Statement",
                ["Sem 1", "Sem 2"],
                Decimal("300.00"),
            ),
            ("Individual Semester Mark Statement", [], Decimal("0.00")),
        ]

        for reprint_answer, semesters, expected_total in cases:
            with self.subTest(reprint_answer=reprint_answer, semesters=semesters):
                total, _ = self.calculate(reprint_answer, semesters)
                self.assertEqual(total, expected_total)

    def test_fee_lines_include_quantities_and_decimal_amounts(self):
        total, lines = self.calculate(
            "Both Individual and Consolidated",
            ["Sem 1", "Sem 2"],
        )

        self.assertEqual(total, Decimal("700.00"))
        self.assertEqual(
            [(line["quantity"], line["unit_amount"], line["line_total"]) for line in lines],
            [
                (2, Decimal("200.00"), Decimal("400.00")),
                (1, Decimal("300.00"), Decimal("300.00")),
            ],
        )

    def test_to_list_accepts_supported_values(self):
        self.assertEqual(to_list(None), [])
        self.assertEqual(to_list(""), [])
        self.assertEqual(to_list(["A", "B"]), ["A", "B"])
        self.assertEqual(to_list('["A", "B"]'), ["A", "B"])
        self.assertEqual(to_list("A, B"), ["A", "B"])

    def test_condition_matches_empty_and_supported_operators(self):
        answers = {self.reprint_field.id: "Consolidated Mark Statement"}

        self.assertTrue(condition_matches(None, answers))
        self.assertTrue(condition_matches({}, answers))
        self.assertTrue(condition_matches({
            "depends_on_field_id": self.reprint_field.id,
            "operator": "in",
            "value": ["Individual Semester Mark Statement", "Consolidated Mark Statement"],
        }, answers))
        self.assertTrue(condition_matches({
            "depends_on_field_id": self.reprint_field.id,
            "operator": "equals",
            "value": "Consolidated Mark Statement",
        }, answers))
        self.assertFalse(condition_matches({
            "depends_on_field_id": self.reprint_field.id,
            "operator": "unsupported",
            "value": ["Consolidated Mark Statement"],
        }, answers))


if __name__ == "__main__":
    unittest.main()
