"""Reconcile protocol names with instrument keys in the HBN release dictionary."""

# These keys are documented in the Release 11 dictionary. Keep related
# instruments separate because their scores have different meanings.
INTELLIGENCE = {
    "assessment_wechsler_intelligence_scale_for_children_5_child": ("WISC", "WISC-V"),
    "assessment_wechsler_abbreviated_scale_of_intelligence_ii_child": ("WASI", "WASI-II"),
    "assessment_wechsler_adult_intelligence_scale_4_child": ("WAIS", "WAIS-IV"),
    "assessment_kaufman_brief_intelligence_test_2_child": ("KBIT", "KBIT-II"),
    "assessment_wechsler_intelligence_scale_for_children_remote_child": ("WISC_Remote", "WISC remote"),
}


def instrument_key(record):
    """Return the catalog export name or a verified release dictionary key."""
    known = INTELLIGENCE.get(record["id"], ("", ""))
    return record.get("loris_instrument") or known[0]


def assessment_keywords(record):
    """Find IQ assessments using terminology researchers use in practice."""
    if known := INTELLIGENCE.get(record["id"]):
        return f"{known[0]} {known[1]} IQ intelligence quotient full scale FSIQ"
    return ""
