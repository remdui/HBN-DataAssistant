"""Verify that filter inputs reflect the values recorded by each source."""

import unittest

from hbn_dataassistant.api import Filter, Table
from hbn_dataassistant.research.field_values import profile_field


def profile(field, values, record=""):
    return profile_field(Table((field,), tuple({field: value} for value in values)), field, record)


class FieldValuesTest(unittest.TestCase):
    def test_observed_labels_keep_source_codes(self):
        demographic = profile("Sex", ["M", "F", "M", None], "metadata_r11_1")
        self.assertEqual(demographic.choices, ("F", "M"))
        self.assertEqual(demographic.labels["F"], "Female")
        self.assertEqual(demographic.missing, 1)
        demographic.validate("=", "F")
        with self.assertRaisesRegex(ValueError, "Choose an observed value"):
            demographic.validate("=", "Female")
        other_table = profile("Sex", ["1", "0", "0"], "some_other_table")
        self.assertEqual(other_table.choices, ("0", "1"))
        self.assertEqual(other_table.labels, {})

    def test_numeric_range_warns_and_invalid_types_are_rejected(self):
        numeric = profile("Score", ["-2.5", "10.1", "3"])
        self.assertEqual(numeric.kind, "number")
        self.assertEqual(numeric.bounds, (-2.5, 10.1))
        numeric.validate("<", "11")
        self.assertIn("outside the observed range", numeric.guidance("<", "11"))
        with self.assertRaisesRegex(ValueError, "finite number"):
            numeric.validate("<", "nan")
        with self.assertRaisesRegex(ValueError, "numeric or date"):
            profile("Text", ["alpha", "beta"]).validate("<", "2")

    def test_dates_are_validated_and_compared_as_dates(self):
        calendar = profile("Visit", ["2024-12-01", "2024-02-29", None])
        self.assertEqual(calendar.kind, "date")
        calendar.validate(">=", "2024-02-29")
        with self.assertRaisesRegex(ValueError, "calendar date"):
            calendar.validate(">=", "2025-02-29")
        rule = Filter("visits", "Visit", ">=", "2024-12-01")
        self.assertTrue(rule.matches({"Visit": "2024-12-01"}))
        self.assertFalse(rule.matches({"Visit": "2024-02-29"}))
        self.assertFalse(rule.matches({"Visit": None}))
