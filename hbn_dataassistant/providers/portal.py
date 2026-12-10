"""Extract the published imaging release table, not subject download forms."""

import re
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit


class ReleaseTable(HTMLParser):
    """Read release dates and modality counts from the HBN imaging page."""

    def __init__(self, url):
        """Initialize parser state relative to the imaging page URL."""
        super().__init__(convert_charrefs=True)
        self.url = url
        self.rows = []
        self.row = None
        self.cell = None

    def handle_starttag(self, tag, attrs):
        """Track table rows, cells, and links that may describe a release."""
        if tag == "tr":
            self.row = []
        elif tag in ("td", "th") and self.row is not None:
            self.cell = {"text": "", "links": []}
        elif tag == "a" and self.cell is not None:
            href = dict(attrs).get("href")
            if href:
                url = urljoin(self.url, href)
                if urlsplit(url).scheme in ("http", "https"):
                    self.cell["links"].append(url)

    def handle_data(self, data):
        """Accumulate text inside the current table cell."""
        if self.cell is not None:
            self.cell["text"] += data

    def handle_endtag(self, tag):
        """Finish the current cell or release row."""
        if tag in ("td", "th") and self.cell is not None:
            self.cell["text"] = " ".join(self.cell["text"].split())
            self.row.append(self.cell)
            self.cell = None
        elif tag == "tr" and self.row is not None:
            self.rows.append(self.row)
            self.row = None


def discover(client, url):
    """Parse the HBN imaging release table into source metadata."""
    parser = ReleaseTable(url)
    parser.feed(client.get(url).decode("utf-8", errors="replace"))
    releases = {}
    for row in parser.rows:
        if not row:
            continue
        match = re.fullmatch(r"Release\s+(\d+(?:\.\d+)?)\s*\(([^)]+)\)", row[0]["text"], re.I)
        if not match:
            continue
        release, date = match.groups()
        if release in releases or len(row) not in (4, 5):
            raise ValueError("Unexpected imaging release table structure")
        entry = {"release": release, "published_date_text": date, "modalities": {}}
        for name, cell in zip(("eeg_native", "mri_native", "eeg_bids", "mri_bids"), row[1:]):
            count = re.search(r"([\d,]+)\s+subjects", cell["text"], re.I)
            item = {"label": cell["text"], "links": cell["links"]}
            if count:
                item["reported_subjects"] = int(count.group(1).replace(",", ""))
            entry["modalities"][name] = item
        releases[release] = entry
    if not releases:
        raise ValueError("No imaging release rows found; portal layout may have changed")
    return {"releases": releases}, []


class PageLinks(HTMLParser):
    """Collect public HTTPS links advertised by an HBN documentation page."""

    def __init__(self, url):
        """Resolve relative links against the page being checked."""
        super().__init__(convert_charrefs=True)
        self.url = url
        self.links = {}
        self.href = None
        self.text = []

    def handle_starttag(self, tag, attrs):
        """Capture a candidate link and start collecting its label."""
        if tag == "a":
            href = dict(attrs).get("href", "")
            if href and not href.startswith("#"):
                url = urljoin(self.url, href).split("#", 1)[0]
                if urlsplit(url).scheme in ("http", "https"):
                    self.href = url
                    self.text = []

    def handle_data(self, data):
        """Append text from inside the current link."""
        if self.href:
            self.text.append(data)

    def handle_endtag(self, tag):
        """Finish and store the link and its label."""
        if tag == "a" and self.href:
            text = " ".join("".join(self.text).split())
            if text:
                self.links[self.href] = text
            self.href = None


def discover_links(client, url):
    """Return a documentation page's HTTPS links for review."""
    parser = PageLinks(url)
    parser.feed(client.get(url).decode("utf-8", errors="replace"))
    if not parser.links:
        raise ValueError("No documentation links found; page may have changed")
    return {"page": url, "links": parser.links, "review_required": True}, []
