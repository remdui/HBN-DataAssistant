"""Resolve citations and release links without making requests while browsing."""

from dataclasses import dataclass
import re
from urllib.parse import urlsplit

DOI = re.compile(r"10\.\d{4,9}/[^\s]+\Z", re.IGNORECASE)


@dataclass(frozen=True)
class Reference:
    """A source link with a clear relationship to the selected data."""

    title: str
    url: str
    relation: str
    citation: str = ""

    def plain_text(self):
        """Format a citation and its link for copying into study notes."""
        return f"{self.citation or self.title}\n{self.url}"


def web_url(url):
    """Allow a public website or publisher link in the in-app reader."""
    if not url:
        return ""
    parsed = urlsplit(url)
    return url if parsed.scheme in {"http", "https"} and parsed.hostname and not (
        parsed.username or parsed.password
    ) else ""


def doi_url(doi):
    """Return a DOI resolver link for a cataloged persistent identifier."""
    return f"https://doi.org/{doi}" if isinstance(doi, str) and DOI.fullmatch(doi) else ""


def distinct(references):
    """Keep the first relationship when several paths lead to the same link."""
    unique = {}
    for item in references:
        unique.setdefault(item.url, item)
    return tuple(unique.values())


def paper_reference(paper, sources, relation="Paper"):
    """Read a curated citation, with URLs shared with the catalog where possible."""
    url = doi_url(paper.get("doi")) or web_url(sources.get(paper.get("source")))
    if not url:
        return None
    cite = f"{paper['authors']} ({paper['year']}). {paper['title']}. {paper['venue']}."
    return Reference(paper["title"], url, relation, cite)


def dataset_reference(dataset, version, citations, *, is_parent=False):
    """Prefer a verified version DOI and fall back to the catalog's concept DOI."""
    exact = citations.get(dataset.get("dataset_id"), {})
    version = version or dataset.get("version")
    if version and exact.get("version") == version and (url := doi_url(exact.get("doi"))):
        title = f"{exact['title']} ({version})"
        cite = f"{exact['authors']} ({exact['year']}). {title} [Data set]. NEMAR."
    elif url := doi_url(dataset.get("doi")):
        title = dataset["name"]
        cite = ""
    else:
        return None
    relation = "Parent dataset" if is_parent else "Dataset citation"
    return Reference(title, url, relation, cite)
