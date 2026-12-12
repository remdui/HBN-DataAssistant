"""Browse the catalog using the Healthy Brain Network's data families."""

from ...core.source_policy import PARTICIPANT_AVAILABILITY_TABLE

FAMILIES = (
    "MRI",
    "EEG and eye tracking",
    "Phenotypic assessments",
    "Behavioral monitoring",
    "Biological samples",
    "Study resources",
)
DOMAINS = {
    "demographics": "Demographics",
    "cognition": "Cognition",
    "language": "Language",
    "emotional_psychological": "Emotional and psychological function",
    "social_behavioral": "Social, emotional and behavioral function",
    "family_stress_trauma": "Family, stress and trauma",
    "physical_fitness": "Physical skills and fitness",
    "substance_addiction": "Substance use and addiction",
    "medical": "Medical status",
    "neurologic": "Neurologic assessments",
    "diagnosis": "Diagnosis",
    "additional": "Additional assessments",
}
TOPIC_ORDER = (
    "MRI non-BIDS",
    "MRI BIDS",
    "MRI derivatives",
    "Diffusion derivatives",
    "EEG non-BIDS",
    "EEG BIDS",
    "Downsampled EEG",
    "Eye tracking",
    *DOMAINS.values(),
)


def resource_topics(record, data_types):
    """Return family and topic pairs. Multimodal collections can appear twice."""
    category = record["category"]
    if record["id"] == PARTICIPANT_AVAILABILITY_TABLE:
        return (
            ("Phenotypic assessments", "Demographics"),
            ("Study resources", "Participant tables and metadata"),
        )
    if record["id"] == "pheno_dictionary_r11":
        return (
            ("Phenotypic assessments", "Assessment access"),
            ("Study resources", "Protocols and documentation"),
        )
    if category in {"phenotype", "phenotype_instrument", "phenotype_domain"}:
        domain = record.get("domain") or record["id"].removeprefix("pheno_domain_")
        return (("Phenotypic assessments", DOMAINS.get(domain, "Assessment access")),)
    if category == "behavior_monitoring":
        topic = "Actigraphy" if "actigraphy" in record.get("data_type_ids", ()) else "Audio and video"
        return (("Behavioral monitoring", topic),)
    if category == "biological":
        return (("Biological samples", "Specimens"),)
    if category == "eye_tracking":
        return (("EEG and eye tracking", "Eye tracking"),)
    imaging_topics = {
        "mri_bids": ("MRI", "MRI BIDS"),
        "mri_derivatives": ("MRI", "MRI derivatives"),
        "diffusion_derivatives": ("MRI", "Diffusion derivatives"),
        "eeg_bids": ("EEG and eye tracking", "EEG BIDS"),
        "eeg_downsampled": ("EEG and eye tracking", "Downsampled EEG"),
    }
    if category in imaging_topics:
        return (imaging_topics[category],)
    if category in {"raw_imaging", "quality_control"}:
        modalities = set(record.get("modalities", ())) | {record.get("modality")}
        modalities.update(
            data_types.get(key, {}).get("modality") for key in record.get("data_type_ids", ())
        )
        topics = []
        if "MRI" in modalities:
            topics.append(
                ("MRI", "MRI non-BIDS" if category == "raw_imaging" else "Quality control")
            )
        if "EEG" in modalities:
            topics.append(
                (
                    "EEG and eye tracking",
                    "EEG non-BIDS" if category == "raw_imaging" else "Quality control",
                )
            )
        if "eye_tracking" in modalities:
            topics.append(("EEG and eye tracking", "Eye tracking"))
        if topics:
            return tuple(topics)
    topic = {
        "metadata": "Participant tables and metadata",
        "documentation": "Protocols and documentation",
        "release_notes": "Release information",
        "quality_control": "Quality control",
        "competition": "Research challenges",
        "software": "Software",
    }.get(category, "Other resources")
    return (("Study resources", topic),)


def topic_matches(path, topics):
    """Match all resources, one family, or a specific topic."""
    return not path or any(topic[: len(path)] == path for topic in topics)


def matches_query(record, topics, query):
    """Search the same resource names and topics in both catalog pickers."""
    fields = ("id", "name", "description", "loris_instrument", "type_label", "provider", "url")
    from ...core.catalog.assessments import assessment_keywords

    text = " ".join(
        [str(record.get(key) or "") for key in fields]
        + [assessment_keywords(record)]
        + [name for topic in topics for name in topic]
    ).casefold()
    return all(term in text for term in query.casefold().split())
