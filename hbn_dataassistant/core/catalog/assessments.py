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


def assessment_unshared(record):
    """Check the official inventory's Release 11 sharing flag."""
    return record.get("assessment_protocol", {}).get("shared_release_11") is False


def matches_release(record, release):
    """Include assessments whose inventory confirms sharing in the requested release."""
    if release is None:
        return True
    expected = str(release).removesuffix(".0")
    if str(record.get("release")).removesuffix(".0") == expected:
        return True
    return expected == "11" and record.get("assessment_protocol", {}).get("shared_release_11") is True


def instrument_keys(record):
    """Return documented export names, keeping separate editions distinct."""
    inventory = record.get("assessment_protocol", {})
    if assessment_unshared(record):
        return ()
    legacy = record.get("loris_instrument") or INTELLIGENCE.get(record["id"], ("", ""))[0]
    names = (*inventory.get("loris_exports", ()), legacy)
    return tuple(dict.fromkeys(name for name in names if name))


def assessment_keywords(record):
    """Find assessments by published abbreviations and familiar IQ terms."""
    inventory = record.get("assessment_protocol", {})
    keywords = [inventory.get("abbreviation", ""), *inventory.get("loris_exports", ())]
    if known := INTELLIGENCE.get(record["id"]):
        keywords.extend((*known, "IQ intelligence quotient full scale FSIQ"))
    return " ".join(keywords)


def protocol_facts(record):
    """Summarize assessment dates and eligibility separately from release dates."""
    protocol = record.get("assessment_protocol")
    if protocol is None:
        return ()
    shared = "Shared" if protocol["shared_release_11"] else "Not shared"
    facts = [("Release 11 inventory", shared), ("Assessment method", protocol["method"])]
    if respondent := record.get("respondent"):
        facts.append(("Respondent", respondent.capitalize()))
    if protocol.get("collected_from"):
        period = " to ".join(filter(None, (protocol["collected_from"], protocol.get("collected_to"))))
        facts.append(("Collection period", period))
    if "age_min" in protocol and "age_max" in protocol:
        facts.append(("Protocol ages", f'{protocol["age_min"]}–{protocol["age_max"]} years'))
    elif "age_min" in protocol:
        facts.append(("Protocol ages", f'From age {protocol["age_min"]}'))
    if note := protocol.get("eligibility_note"):
        facts.append(("Eligibility", note))
    if names := instrument_keys(record):
        facts.append(("LORIS export names", ", ".join(names)))
    return facts
