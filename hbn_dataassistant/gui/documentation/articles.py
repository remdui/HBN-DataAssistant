"""Render readable local guide pages with explicit actions and escaped links."""

from html import escape
from ...core.catalog.assessments import instrument_keys, protocol_facts

from ..catalog.presentation import resource_access_label, type_label


def link(url, label):
    return f'<a href="{escape(url, quote=True)}">{escape(label)}</a>'


def _heading(level, label):
    return f"<h{level}>{escape(label)}</h{level}>"


def _paragraph(text, style=""):
    return f'<p class="{style}">{escape(text)}</p>'


def _items(rows):
    return "<ul>" + "".join(f"<li>{row}</li>" for row in rows) + "</ul>" if rows else ""


def _resources(title, choices):
    if not choices:
        return ""
    return _heading(2, title) + _items([
        link(f"hbn-resource:{key}", name) for key, name in choices
    ])


def _references(title, references, *, show_relation=False):
    if not references:
        return ""
    contents = []
    for ref in references:
        cite = ref.citation or ref.title
        if show_relation:
            cite = f"{ref.relation} · {cite}"
        contents.append(link(ref.url, cite))
    return _heading(2, title) + _items(contents)


def _releases(guide):
    rows = []
    for row in guide.releases:
        release = f"HBN release {row['release']}"
        if key := guide.release_note(row):
            title = link(f"hbn-resource:{key}", release)
        elif sources := guide.links(((row["notes_source"], release),)):
            title = link(sources[0].url, release)
        else:
            title = escape(release)
        reported = row.get("release_notes_reported", {}).get("announcement_or_release_date")
        date = ("Announced " + reported) if reported else row.get("portal_table_date", "")
        context = " · ".join(filter(None, (date, *row.get("quality_events", ()))))
        rows.append(title + ("<br>" + escape(context) if context else ""))
    return _heading(2, "Release notes") + _items(rows)


def _release_brief(row):
    """Show reported counts and changes for a release note."""
    reported = row.get("release_notes_reported", {})
    pieces = [_heading(2, "What this release reports")]
    for key, name in (("phenotype", "Phenotypic data"), ("mri", "MRI"), ("eeg", "EEG")):
        counts = []
        if (count := reported.get(key + "_new")) is not None:
            counts.append(f"{count:,} new")
        if (count := reported.get(key + "_total")) is not None:
            counts.append(f"{count:,} total")
        if counts:
            pieces.append(_paragraph(name + " · " + ", ".join(counts)))
    if note := reported.get("interpretation"):
        pieces.append(_paragraph(note))
    if events := row.get("quality_events"):
        pieces.append(_heading(2, "Changes to check") + _items([escape(note) for note in events]))
    return "".join(pieces)


def _workflow(steps):
    """Show a short, clickable overview of the desktop workflow."""
    cells = "".join(
        f'<td><b>{link("hbn-nav:" + target, title)}</b><br>{escape(description)}</td>'
        for target, title, description in steps
    )
    return '<table width="100%" cellpadding="9" cellspacing="5" class="workflow"><tr>' + cells + "</tr></table>"


def topic_html(guide, topic):
    """Render a guide article and links that lead back into the study workflow."""
    parts = [
        _heading(1, topic["title"]),
        _paragraph(topic["summary"], "intro"),
    ]
    if steps := topic.get("workflow"):
        parts.append(_workflow(steps))
    if actions := topic.get("actions"):
        parts.append(_items([link(f"hbn-nav:{target}", title) for target, title in actions]))
    if (featured := topic.get("featured_resource")) in guide.records:
        parts.append(f'<p><b>{link("hbn-resource:" + featured, "Try a small public download")}</b></p>')
    for section in topic["sections"]:
        parts.extend((_heading(2, section["title"]), _paragraph(section["text"])))
    if topic.get("show_releases"):
        parts.append(_releases(guide))
    parts.append(_resources("Find these resources", guide.choices(topic.get("resources", ()))))
    if further := topic.get("topics"):
        parts.append(_heading(2, "Related topics") + _items([
            link(f"hbn-topic:{key}", guide.topics[key]["title"]) for key in further
        ]))
    references = guide.library() if topic.get("show_library") else guide.papers(topic.get("papers", ()))
    parts.append(_references("Papers", references))
    examples = guide.example_papers() if topic.get("show_library") else guide.papers(topic.get("examples", ()))
    parts.append(_references("Studies using HBN", examples))
    parts.append(_references("Official documentation", guide.links(topic.get("sources", ()))))
    parts.append(_references("Further resources", guide.web_links(topic.get("web_resources", ()))))
    return "".join(parts)


def _resource_facts(guide, profile):
    record = profile.record
    facts = [("Access", resource_access_label(record))]
    if release := guide.release_for(record):
        facts.append(("HBN release", str(release["release"])))
    if profile.source_version:
        facts.append(("Source version", profile.source_version))
    if measurements := record.get("data_type_ids"):
        facts.append(("Measurements", ", ".join(map(type_label, measurements))))
    if protocol := protocol_facts(record):
        facts.extend(protocol)
    elif names := instrument_keys(record):
        facts.append(("LORIS export names", ", ".join(names)))
    return "".join(f"<p><b>{escape(name)}</b> · {escape(value)}</p>" for name, value in facts)


def resource_html(guide, profile):
    """Show an exact resource with its study context, access route and citations."""
    record = profile.record
    parts = [
        _heading(1, record["name"]),
        _paragraph(record.get("description", ""), "intro"),
        _resource_facts(guide, profile),
    ]
    if profile.dates:
        parts.append(_heading(2, "Release and file dates") + _items([
            (link(event.url, event.label) if event.url else escape(event.label)) + " · " + escape(event.date)
            for event in profile.dates
        ]))
    if profile.access_note:
        parts.append(_paragraph(profile.access_note))
    if profile.license_note:
        parts.append(_paragraph(profile.license_note))
    if reference := record.get("assessment_protocol", {}).get("reference"):
        parts.append(_heading(2, "Assessment reference") + _paragraph(reference))
    if record["category"] == "release_notes" and (release := guide.release_for(record)):
        parts.append(_release_brief(release))
    if profile.warnings:
        parts.append(_heading(2, "Source notes") + _items([escape(note) for note in profile.warnings]))
    parts.extend((
        _references("Dataset and paper references", profile.references, show_relation=True),
        _references("Source and protocol links", profile.sources),
        _resources("Related resources", profile.related),
        _heading(2, "Using this kind of data"),
        f'<p>{link("hbn-topic:" + profile.topic_id, guide.topics[profile.topic_id]["title"])}</p>',
    ))
    return "".join(parts)
