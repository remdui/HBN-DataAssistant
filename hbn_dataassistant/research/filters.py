"""Explicit predicates for cohort selection on downloaded measurements."""

from dataclasses import dataclass
import operator

from .field_values import iso_date, number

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
        """Check the operator and require a number or a date for ordering rules."""
        if self.operator not in OPERATORS:
            raise ValueError(f"Unknown filter operator: {self.operator}")
        if self.operator in NUMERIC and number(self.value) is None and iso_date(self.value) is None:
            raise ValueError("Comparison requires a finite number or an ISO calendar date")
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
            if (threshold := number(self.value)) is not None:
                actual = number(value)
            else:
                threshold, actual = iso_date(self.value), iso_date(value)
            return actual is not None and NUMERIC[self.operator](actual, threshold)
        if type(value) in (int, float):
            try:
                equal = value == float(self.value)
            except (TypeError, ValueError, OverflowError):
                equal = False
        else:
            equal = str(value) == str(self.value)
        return equal == (self.operator == "=")
