"""Choose and review a saved plan using the desktop export workflow."""

import json
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog, QMessageBox, QTextEdit

from ...research.storage import format_bytes
from ..condition_labels import describe_condition
from .destination import choose_destination
from .model_split import describe_split
from .primary_table import describe_join


def choose_plan(parent, directory):
    """Choose a JSON plan and a new destination without editing the saved file."""
    path, _ = QFileDialog.getOpenFileName(parent, "Open study plan", str(directory), "Study plan (*.json)")
    if not path:
        return None
    plan = Path(path)
    try:
        container = json.loads(plan.read_text(encoding="utf-8"))["export"].get("container", "folder")
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        QMessageBox.warning(parent, "Could not read study plan", str(exc))
        return None
    output = choose_destination(parent, container=container, directory=plan.parent, name=plan.stem + "-dataset")
    return (plan, output) if output is not None else None


def _plan_details(plan, guide):
    """Show the reviewed data versions and selection without listing participant IDs."""
    spec = plan.specification
    sources = []
    for item in plan.local or ():
        record = guide.records.get(item.record_id)
        name = record["name"] if record else item.record_id
        version = item.version
        if record:
            version = guide.for_resource(item.record_id, version=version).source_version
        sources.append(f"{item.name} · {name} · {version}\n{item.path}")
    if plan.local is None:
        sources.extend(spec.get("registered_inputs") or ("All registered inputs",))
    rules = [describe_condition(rule) for rule in plan.criteria.get("filters", ())]
    if identifiers := plan.criteria.get("pinned_participants"):
        rules.append(f"{len(identifiers):,} participant IDs saved in the plan.")
    if plan.criteria.get("cohort") is not None:
        rules.append("Uses the cohort referenced by the plan.")
    if types := plan.criteria.get("require_types"):
        rules.append("Required measurements · " + ", ".join(types))
    if inputs := plan.criteria.get("require"):
        rules.append("Required inputs · " + ", ".join(inputs))
    sections = [
        "Study inputs\n" + ("\n\n".join(sources) or "No registered inputs in this plan."),
        "Participant selection\n" + ("\n".join(rules) or "All participants matching the inputs."),
    ]
    if columns := plan.output.get("columns"):
        fields = [
            f"{name} · {', '.join(names) if names else 'Participant ID only'}"
            for name, names in columns.items()
        ]
        sections.append("Export columns\n" + "\n".join(fields))
    return "\n\n".join(sections)


def review_plan(parent, path, plan, report, guide, *, queued=False):
    """Show what will run and ask the researcher to confirm source permissions."""
    lines = [f"Plan · {path.name}", f"Output · {report['output_destination']}"]
    table_format = plan.output.get("table_format", "csv").upper()
    container = "ZIP" if plan.output.get("container") == "zip" else "Folder"
    lines.append(f"Package · {container} · {table_format} tables")
    if report["participants"] is not None:
        lines.append(f"Participants selected · {report['participants']:,}")
    if "model_split" in report:
        lines.append(describe_split(report["model_split"]))
    elif "model_split" in plan.output:
        lines.append("Model split counts will be known when the inputs are ready.")
    if "join_coverage" in report:
        lines.append(describe_join(report["join_coverage"]))
    elif "anchor_join" in plan.output:
        lines.append(f"Primary table · {plan.output['anchor_join']['anchor']}. Match counts will follow input loading.")
    for source in report["downloads"]:
        record = guide.records[source["resource"]]
        size = format_bytes(source["known_download_bytes"])
        if source["unknown_download_files"]:
            size += f" plus {source['unknown_download_files']:,} files of unknown size"
        if reusable := source["reusable_files"]:
            noun = "file" if reusable == 1 else "files"
            size += f" to download, {reusable:,} {noun} to reuse from disk"
        lines.append(f"{record['name']} · {size}")
    if not report["downloads"]:
        lines.append("Uses the local HBN inputs in the plan. No files to download.")
    if report["output_estimate_pending"]:
        lines.append("The app will check the final dataset size when its inputs are ready.")
    for volume in report["volumes"]:
        lower_bound = "At least " if volume["unknown_download_files"] else ""
        lines.append(
            f"{lower_bound}{format_bytes(volume['estimated_peak_bytes'])} budgeted · "
            f"{format_bytes(volume['available_bytes'])} free near {volume['near']}"
        )
    box = QMessageBox(parent)
    box.setWindowTitle("Review study plan")
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setText("\n".join(lines))
    box.setInformativeText("Run this plan once you have permission to use its inputs and download sources.")
    box.setDetailedText(_plan_details(plan, guide))
    if details := box.findChild(QTextEdit):
        details.setFixedHeight(180)
    run = box.addButton("Queue study plan" if queued else "Run study plan", QMessageBox.ButtonRole.AcceptRole)
    cancel = box.addButton(QMessageBox.StandardButton.Cancel)
    box.setDefaultButton(cancel)
    box.exec()
    return box.clickedButton() is run
