"""Describe exported table fields and their original HBN sources."""

import json
import re

COLUMN_GUIDE = (
    "output_file", "output_column", "input", "source_field", "resource", "version",
    "unit", "missing_codes", "documented_type", "dictionary_version", "dictionary_source", "preparation",
)

REGIONAL_UNITS = {"volume_mm3": "mm³", "area_mm2": "mm²", "thickness_mm": "mm"}
RELEASE_11 = re.compile(r"(?:r|release\s+)?11(?:\.0)?", re.IGNORECASE)


def column_guide(data, tables, outputs, merged, join_keys, field_resolver=None):
    """Keep the original column names and apply documented types only for a matching release."""
    for item in data.inputs:
        if item.name not in tables:
            continue
        fields, _ = tables[item.name]
        dictionary = _dictionary(item, field_resolver)
        declared = dictionary.types if dictionary else {}
        output, output_names = outputs["measurements" if merged else item.name]
        keys = (join_keys or {}).get(item.name, ())
        derived = {}
        for step in data.tables[item.name].provenance.get("preprocessing", ()):
            if step["name"] == "recode_values":
                details = step["parameters"]
                derived[details["output"]] = derived.get(details["column"], details["column"])
        columns = [(field, f"{item.name}.{field}" if merged and field != "participant_id" else field) for field in fields]
        columns.extend((field, f"observation_key_{number}") for number, field in enumerate(keys, 1))
        for field, column in columns:
            original = item.id_column if field == "participant_id" and item.id_column else derived.get(field, field)
            known = original in declared
            unit = REGIONAL_UNITS.get(field.rsplit(".", 1)[-1]) if item.kind in {"freesurfer", "rbc"} else None
            if item.kind == "bids_events" and original in {"onset", "duration"}:
                unit = "s"
            yield {
                "output_file": output, "output_column": output_names.get(column, column), "input": item.name,
                "source_field": original, "resource": item.record_id, "version": item.version,
                "unit": unit, "missing_codes": json.dumps(item.missing_codes) if item.missing_codes else "",
                "documented_type": declared.get(original),
                "dictionary_version": dictionary.version if known else None,
                "dictionary_source": dictionary.source if known else None,
                "preparation": "Recoded from source values. See provenance.json." if field in derived else "",
            }


def _dictionary(item, resolver):
    if resolver and RELEASE_11.fullmatch(item.version.strip()):
        return next((
            group for group in resolver(item.record_id)
            if group.evidence == "HBN public data dictionary"
        ), None)
    return None
