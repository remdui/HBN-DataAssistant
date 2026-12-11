"""Explicit predicates for cohort selection on downloaded measurements."""

from dataclasses import dataclass
import math
import operator

NUMERIC = {">": operator.gt, ">=": operator.ge, "<": operator.lt, "<=": operator.le}
OPERATORS = ("=", "!=", ">", ">=", "<", "<=", "contains", "present", "missing")


def rules_by_table(tables, filters):
    """Validate field names and group conditions that must hold on the same row."""
    grouped = {}
    for rule in filters:
        if rule.source not in tables or rule.column not in tables[rule.source].columns:
            raise ValueError(f"Unknown filter field: {rule.source}.{rule.column}")
        grouped.setdefault(rule.source, []).append(rule)
    return grouped


@dataclass(frozen=True)
class Filter:
    """A single participant selection rule on a column of a named input."""

    source: str
    column: str
    operator: str
    value: str | int | float = ""

    def __post_init__(self):
        """Check the operator and require finite comparison values for numeric rules."""
        if self.operator not in OPERATORS:
            raise ValueError(f"Unknown filter operator: {self.operator}")
        if self.operator in NUMERIC and not math.isfinite(float(self.value)):
            raise ValueError("Numeric filter requires a finite value")
        if self.operator == "contains" and not str(self.value).strip():
            raise ValueError("Enter text to look for.")

    def matches(self, row):
        """Test one row using the input's explicit missing-value representation."""
        value = row.get(self.column)
        if self.operator == "missing":
            return value is None
        if self.operator == "present":
            return value is not None
        if value is None:
            return False
        if self.operator == "contains":
            return str(self.value).casefold() in str(value).casefold()
        if self.operator in NUMERIC:
            try:
                number = float(value)
            except (TypeError, ValueError, OverflowError):
                return False
            return math.isfinite(number) and NUMERIC[self.operator](number, float(self.value))
        if type(value) in (int, float):
            try:
                equal = value == float(self.value)
            except (TypeError, ValueError, OverflowError):
                equal = False
        else:
            equal = str(value) == str(self.value)
        return equal == (self.operator == "=")
