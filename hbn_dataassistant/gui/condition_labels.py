"""Use the same comparison terms in Participants and Dataset builder."""

from ..research.filters import OPERATORS

LABELS = {
    "=": "Equals",
    "!=": "Does not equal",
    ">": "Greater than",
    ">=": "At least",
    "<": "Less than",
    "<=": "At most",
    "contains": "Contains text",
    "present": "Has a value",
    "missing": "Is missing",
}


def add_comparisons(combo):
    """Keep the saved operator separate from the label displayed in the form."""
    for operator in OPERATORS:
        combo.addItem(LABELS[operator], operator)


def describe_condition(rule):
    """Display a condition with its original table and column names."""
    comparison = f"is {rule.operator}" if rule.operator in {"present", "missing"} else (
        f"{LABELS[rule.operator].lower()} {rule.value}"
    )
    return f"{rule.source} · {rule.column} {comparison}"
