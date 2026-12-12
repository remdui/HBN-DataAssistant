"""Describe the actual values of a loaded HBN field without changing its codes."""

from collections import Counter
from dataclasses import dataclass
from datetime import date
import math
import re

from ..core.source_policy import PARTICIPANT_AVAILABILITY_TABLE


PUBLIC_LABELS = {
    PARTICIPANT_AVAILABILITY_TABLE: {
        "Sex": {"F": "Female", "M": "Male"},
        "Pheno_collected": {"0": "No", "1": "Yes"},
        "MRI_collected": {"0": "No", "1": "Yes"},
        "EEG_collected": {"0": "No", "1": "Yes"},
    }
}


def number(value):
    """Return a finite numeric value when the source stores one."""
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError, OverflowError):
        return None


def iso_date(value):
    """Recognize unambiguous ISO calendar dates."""
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    return None


@dataclass(frozen=True)
class FieldValues:
    """Observed choices, bounds and missing values for one loaded column."""

    kind: str
    choices: tuple[str, ...]
    labels: dict
    bounds: tuple | None
    observed: int
    missing: int

    def as_dict(self):
        """Return JSON-friendly observed values, including ISO strings for dates."""
        bounds = self.bounds
        if self.kind == "date" and bounds:
            bounds = tuple(value.isoformat() for value in bounds)
        return {
            "kind": self.kind, "choices": self.choices, "labels": self.labels, "bounds": bounds,
            "observed": self.observed, "missing": self.missing,
        }

    def guidance(self, operator, value):
        """Keep valid thresholds usable and point out when they are outside the sample."""
        notes = [f"{self.observed:,} rows with a value, {self.missing:,} missing."]
        if self.choices:
            notes.append(f"{len(self.choices):,} observed values.")
        elif self.kind == "text" and self.observed:
            notes.append("Use the original spelling for an exact match.")
        if self.bounds:
            low, high = self.bounds
            if self.kind == "number":
                notes.append(f"Observed range: {low:g} to {high:g}.")
                entered = number(value)
            else:
                notes.append(f"Observed range: {low} to {high}.")
                entered = iso_date(value)
            compares_value = operator in {"=", "!=", "<", "<=", ">", ">="}
            if compares_value and entered is not None and not low <= entered <= high:
                notes.append("This value is outside the observed range.")
        return " ".join(notes)

    def validate(self, operator, value):
        """Reject incompatible inputs while keeping observed bounds advisory."""
        if operator in {"present", "missing"}:
            return
        if not str(value).strip():
            raise ValueError("Choose or enter a value.")
        if self.choices and operator in {"=", "!="} and value not in self.choices:
            raise ValueError("Choose an observed value from the list.")
        order = operator in {"<", "<=", ">", ">="}
        typed_equality = self.kind in {"number", "date"} and operator in {"=", "!="}
        if order or typed_equality:
            if self.kind == "date" and iso_date(value) is None:
                raise ValueError("Enter a calendar date in YYYY-MM-DD format.")
            if self.kind == "number" and number(value) is None:
                raise ValueError("Enter a finite number.")
            if self.kind == "text":
                raise ValueError("Use ordering comparisons with numeric or date fields.")


def profile_field(table, field, record_id=""):
    """Find repeated codes and ranges from the selected table, with scoped labels."""
    counts = Counter(str(value) for row in table.rows if (value := row.get(field)) is not None)
    labels = PUBLIC_LABELS.get(record_id, {}).get(field, {})
    values = tuple(counts)
    numeric = [number(value) for value in values]
    dates = [iso_date(value) for value in values]
    kind, bounds = "text", None
    if numeric and all(value is not None for value in numeric):
        kind, bounds = "number", (min(numeric), max(numeric))
    elif dates and all(value is not None for value in dates):
        kind, bounds = "date", (min(dates), max(dates))
    repeating = max(counts.values(), default=0) > 1
    short_codes = all(len(value) <= 48 for value in values)
    discrete = kind == "text" or (kind == "number" and all(value.is_integer() for value in numeric))
    text_codes = kind == "text" and all(not any(char.isspace() for char in value) for value in values)
    choices = ()
    if field != "participant_id" and short_codes and discrete and len(values) <= 20 and (
        repeating or labels or text_codes
    ):
        choices = tuple(sorted(values, key=number if kind == "number" else str.casefold))
    return FieldValues(kind, choices, labels, bounds, counts.total(), len(table.rows) - counts.total())
