"""Keep study, dataset, and file dates tied to their specific source."""

from dataclasses import dataclass
from datetime import date

from .references import web_url


@dataclass(frozen=True)
class ResourceDate:
    """A dated event with the source that establishes its meaning."""

    label: str
    date: str
    url: str = ""


def _event(label, value, url):
    try:
        day = date.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return ResourceDate(label, day.isoformat(), web_url(url) or "")


def resource_dates(record, dataset, release, version, sources, citations, files):
    """Return dates where the record, version, or linked HBN release identifies them."""
    events = []
    if release:
        source = sources.get(release["notes_source"])
        message = release.get("release_notes_reported", {}).get("announcement_or_release_date")
        portal = release.get("portal_table_date")
        if release.get("date_kind") == "data_cutoff":
            events.append(_event("HBN data cutoff", portal, source))
        elif portal != message:
            events.append(_event("HBN release index date", portal, sources.get("releases")))
        events.append(_event("HBN release announcement", message, source))
    citation = citations.get(dataset.get("dataset_id"), {})
    if dataset.get("provider") == "nemar" and version == citation.get("version"):
        label = "NEMAR version published" if record is dataset else "Parent NEMAR version published"
        events.append(_event(label, citation.get("published"), dataset.get("url")))
    direct = files.get(record["id"], {})
    if direct.get("catalog_url") == record.get("url") and direct:
        events.append(_event("Provider file last modified", direct["date"], direct["url"]))
    return tuple(event for event in events if event)
