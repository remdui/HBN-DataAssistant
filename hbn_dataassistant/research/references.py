"""Keep source versions and citation links alongside an exported study."""

REFERENCE_COLUMNS = ("resource_id", "source_version", "relationship", "title", "citation", "url")


def source_references(inputs, resolver):
    """Emit references for the actual inputs using their recorded versions."""
    for record_id, version in dict.fromkeys((item.record_id, item.version) for item in inputs):
        for reference in resolver(record_id, version):
            yield {
                "resource_id": record_id,
                "source_version": version,
                "relationship": reference.relation,
                "title": reference.title,
                "citation": reference.citation,
                "url": reference.url,
            }
