"""Offline study guides and research references shared by the desktop and exports."""

from dataclasses import dataclass
from functools import cache

from ...providers.nemar import published_member, published_member_url
from ..catalog.assessments import assessment_unshared
from ..catalog.load import BUNDLED_CATALOG, read_json
from ..provenance import digest
from .dates import ResourceDate, resource_dates
from .references import Reference, dataset_reference, distinct, paper_reference, web_url

DIRECTORY = BUNDLED_CATALOG / "guide"

TOPIC_BY_CATEGORY = {
    "phenotype": "phenotypes", "phenotype_instrument": "phenotypes", "phenotype_domain": "phenotypes",
    "eeg_bids": "eeg", "eeg_downsampled": "eeg", "eye_tracking": "eeg",
    "mri_bids": "mri", "mri_derivatives": "mri", "diffusion_derivatives": "diffusion",
    "behavior_monitoring": "activity", "biological": "biospecimens", "release_notes": "releases",
}
TOPIC_BY_SOURCE = {
    "phenotype": "phenotypes", "pheno_protocol": "phenotypes", "mri_protocol": "mri",
    "eeg_protocol": "eeg", "eeg_bids": "eeg", "rbc": "mri", "pod2": "diffusion",
    "behavior_protocol": "activity", "open_science": "activity", "citation": "papers",
    "publications": "papers", "releases": "releases", "project": "study", "faq": "access",
}
PHENOTYPE_GUIDES = ("pheno_dictionary_r11", "assessment_list_apr2026")

ACCESS_GUIDANCE = {
    "public": "Available without a provider account.",
    "public_anonymous_s3": "Available without a provider account.",
    "dua_and_loris_account": "Use HBN's Data Usage Agreement and an approved LORIS account. Export the instrument in LORIS and import the CSV into Dataset builder.",
    "dua_and_coins_account": "COINS is a historical phenotypic access route. Check the provider and current HBN guidance before using it.",
    "nitrc_account_and_project_registration": "Sign in under Settings → Provider access. The selected native release requires access to the 1000 Functional Connectomes project.",
    "public_noncommercial": "This distribution is offered for non-commercial use. Check the specific provider license and participant terms.",
    "public_subject_license": "Review the distribution and participant-level license before reuse.",
    "provider_terms": "Check the provider's registration, terms and release scope.",
    "application": "Use the provider's application or instructions to request access.",
    "repository_approval": "Request access from the repository. Check availability and linkage under that approval.",
    "unavailable": "The catalog marks this resource as unreleased or unavailable for download.",
    "not_available": "The catalog marks this resource as unavailable for download.",
}


@cache
def _bundled():
    """Load text and publication metadata once per process."""
    return (
        read_json(DIRECTORY / "topics.json"),
        read_json(DIRECTORY / "publications.json"),
        read_json(DIRECTORY / "nemar_citations.json"),
        read_json(DIRECTORY / "file_dates.json"),
    )


@dataclass(frozen=True)
class ResourceGuide:
    """Research context and provenance for an exact catalog record."""

    record: dict
    topic_id: str
    source_version: str
    references: tuple[Reference, ...]
    sources: tuple[Reference, ...]
    related: tuple[tuple[str, str], ...]
    warnings: tuple[str, ...]
    access_note: str
    license_note: str
    dates: tuple[ResourceDate, ...]


class ResearchGuide:
    """Browse the curated HBN guide and attach the right context to any resource."""

    def __init__(self, catalog):
        self.catalog = catalog
        self.sources = catalog.section("sources")
        self.releases = tuple(reversed(catalog.section("releases")))
        self.records = {row["id"]: row for row in catalog.search()}
        self._release_notes = {
            row.get("url"): row["id"] for row in self.records.values()
            if row["category"] == "release_notes"
        }
        topics, self.publications, self.dataset_citations, self.file_dates = _bundled()
        self.topics = {topic["id"]: topic for topic in topics}
        self.warnings = {item["id"]: item["description"] for item in catalog.section("source_conflicts")}

    def pages(self, query=""):
        """Search titles, article text, keywords and the paper library."""
        terms = query.casefold().split()
        for topic in self.topics.values():
            fields = [
                topic["title"], topic["summary"], topic.get("keywords", ""),
                *(section["title"] + " " + section["text"] for section in topic["sections"]),
                *(name for _, name in topic.get("sources", ())),
                *(name for _, name in topic.get("web_resources", ())),
                *(self.records[rid]["name"] for rid in topic.get("resources", ()) if rid in self.records),
            ]
            if topic.get("show_library"):
                fields.extend(item.plain_text() for item in (*self.library(), *self.example_papers()))
            if all(word in " ".join(fields).casefold() for word in terms):
                yield topic

    def links(self, labels):
        """Resolve links from catalog source keys, skipping absent custom-catalog sources."""
        return tuple(
            Reference(title, url, "Documentation")
            for key, title in labels if (url := web_url(self.sources.get(key)))
        )

    def choices(self, ids):
        """Return named catalog destinations that exist in the active catalog."""
        return tuple((rid, self.records[rid]["name"]) for rid in dict.fromkeys(ids) if rid in self.records)

    def web_links(self, resources):
        """Resolve tutorial links maintained with the offline guide."""
        return tuple(Reference(label, url, "Documentation") for url, label in resources if web_url(url))

    def papers(self, ids):
        """Resolve a list of papers in displayed order."""
        return tuple(
            ref for key in ids if (ref := self._paper(key, "Paper"))
        )

    def library(self):
        """Return the maintained list of data descriptor and methods papers."""
        return self.papers(key for key, entry in self.publications["papers"].items() if not entry.get("example"))

    def example_papers(self):
        """Return studies to read for research design examples."""
        return self.papers(key for key, entry in self.publications["papers"].items() if entry.get("example"))

    def for_resource(self, record_id, *, version=None):
        """Combine exact source links, a parent collection and applicable references."""
        record = self.records[record_id]
        parent = self.records.get(record.get("parent_id"), {})
        dataset = parent or record
        topic_id = self._topic(record, dataset)
        source_version = self._source_version(record, dataset, version)
        refs = []
        if ref := dataset_reference(dataset, source_version, self.dataset_citations, is_parent=bool(parent)):
            refs.append(ref)
        paper_ids = self._papers_for(record, dataset, topic_id)
        for key in paper_ids:
            relation = "HBN study descriptor" if key == "hbn" else "Methods or instrument paper"
            if key in {"eeg", "pod2", "rbc"} and self._describes_dataset(dataset, key):
                relation = "Data descriptor"
            if paper := self._paper(key, relation):
                refs.append(paper)
        related = [
            record.get("parent_id"), *record.get("related_record_ids", ()),
            record.get("manifest_record_id"),
        ]
        if record["category"] in {"phenotype_instrument", "phenotype_domain"}:
            related.extend(PHENOTYPE_GUIDES)
        if record["category"] == "release_notes" and (release := self.release_for(record)):
            related.extend((*release.get("record_ids", ()), *release.get("quality_file_ids", ())))
        topic = self.topics[topic_id]
        return ResourceGuide(
            record, topic_id, source_version, distinct(refs), self._sources_for(record, parent, topic),
            self.choices(rid for rid in related if rid and rid != record_id),
            tuple(self.warnings[key] for key in record.get("warning_ids", ()) if key in self.warnings),
            self._access_note(record),
            self._license_note(record, parent),
            self.timeline(record_id, version=version),
        )

    def timeline(self, record_id, *, version=None):
        """Return date evidence for a resource without contacting providers."""
        record = self.records[record_id]
        parent = self.records.get(record.get("parent_id"))
        dataset = parent or record
        return resource_dates(
            record, dataset, self.release_for(record) or self.release_for(dataset),
            self._source_version(record, dataset, version), self.sources, self.dataset_citations,
            self.file_dates,
        )

    @staticmethod
    def _access_note(record):
        if assessment_unshared(record):
            return "The April 2026 HBN assessment inventory lists this measure as unshared in Release 11."
        return ACCESS_GUIDANCE.get(record["access"], "")

    @staticmethod
    def _license_note(record, parent):
        if license_name := record.get("license_reported"):
            return f"Provider license · {license_name}"
        if license_name := parent.get("license_reported"):
            return f"Parent collection license · {license_name}"
        return ""

    def _source_version(self, record, dataset, version):
        """Recover the pinned release for files recorded with an exact URL fingerprint."""
        selected = version or record.get("version") or dataset.get("version", "")
        manifest = self.records.get(dataset.get("manifest_record_id"), {})
        pinned = dataset.get("version")
        if record is dataset or dataset.get("provider") != "nemar" or not pinned or not manifest:
            return selected
        url = record.get("url", "")
        if member := published_member(record):
            if not member["path"]:
                return selected
            url = published_member_url(record, member)
        root = manifest["url"].removesuffix("manifest.json")
        if root.endswith(f"/{pinned}/") and url.startswith(root):
            if not version or version == "url-" + digest(url)[:16]:
                return pinned
        return selected

    def export_links(self, record_id, version):
        """Return the primary data source and citations for one registered study input."""
        if record_id not in self.records:
            return ()
        profile = self.for_resource(record_id, version=version)
        primary = profile.sources[:1]
        return distinct((*profile.references, *primary))

    def _paper(self, key, relation):
        return paper_reference(self.publications["papers"][key], self.sources, relation)

    def _papers_for(self, record, dataset, topic_id):
        papers = ["hbn"]
        for item in (dataset, record):
            papers.extend(self.publications["sources"].get(item["source"], ()))
            papers.extend(self.publications["record_papers"].get(item["id"], ()))
        if self._describes_dataset(dataset, "eeg"):
            papers.extend(("eeg", "eeg_methods"))
        elif topic_id == "eeg":
            papers.append("eeg_methods")
        return tuple(dict.fromkeys(papers))

    @staticmethod
    def _describes_dataset(record, key):
        return (
            (key == "eeg" and record["route"] == "nemar_manifest")
            or (key == "rbc" and record["source"] == "rbc")
            or (key == "pod2" and record["category"] == "diffusion_derivatives")
        )

    @staticmethod
    def _topic(record, dataset):
        if topic := TOPIC_BY_CATEGORY.get(dataset["category"]):
            return topic
        if topic := TOPIC_BY_SOURCE.get(record["source"]):
            return topic
        if str(record["source"]).startswith("dataset_"):
            return "eeg"
        types = set(dataset.get("data_type_ids", ()))
        if types & {"native_eeg", "bids_eeg", "eeg_events", "native_eye"}:
            return "eeg"
        if types & {"t1w", "t2w", "bold", "dwi", "mri_qc"}:
            return "mri"
        return "study"

    def _sources_for(self, record, parent, topic):
        links = []
        member = published_member(record)
        if member is not None:
            url = published_member_url(record, member) if member["path"] else member["manifest"]
            links.append(Reference("Published file" if member["path"] else "Published file manifest", url, "Source"))
        elif url := web_url(record.get("target_url")) or web_url(record.get("url")):
            links.append(Reference("Selected resource at the provider", url, "Source"))
        if parent and (url := web_url(parent.get("url"))):
            links.append(Reference("Parent collection at the provider", url, "Source"))
        links.extend(self.links(((record["source"], "Provider documentation"),)))
        if record.get("assessment_protocol"):
            inventory = self.records.get("assessment_list_apr2026", {})
            if url := web_url(inventory.get("url")):
                links.append(Reference("HBN assessment inventory, April 2026", url, "Source"))
        if row := self.release_for(record):
            links.extend(self.links(((row["notes_source"], f"HBN release {row['release']} notes"),)))
        links.extend(self.links(topic.get("sources", ())))
        return distinct(links)

    def release_for(self, record):
        """Match a detailed release by record ID first, then its labeled release."""
        rid = record["id"]
        for row in self.releases:
            if rid == self.release_note(row):
                return row
            if rid in row.get("record_ids", ()):
                return row
        release = str(record.get("release", ""))
        return next((row for row in self.releases if row["release"] in {release, release + ".0"}), None)

    def release_note(self, row):
        """Find the offline notes record by its explicit ID or exact official URL."""
        key = row.get("notes_record_id") or self._release_notes.get(self.sources.get(row["notes_source"]))
        return key if key in self.records else None
