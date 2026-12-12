"""Choose and review a saved plan using the desktop export workflow."""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox

from ...research.storage import format_bytes


def choose_plan(parent, directory):
    """Choose a JSON plan and a new export folder without editing the saved file."""
    path, _ = QFileDialog.getOpenFileName(parent, "Open study plan", str(directory), "Study plan (*.json)")
    if not path:
        return None
    home = Path(path).parent
    destination = QFileDialog.getExistingDirectory(parent, "Choose export parent directory", str(home))
    if not destination:
        return None
    name, ok = QInputDialog.getText(parent, "Study plan output", "New folder name", text=Path(path).stem + "-dataset")
    name = name.strip()
    if not ok:
        return None
    if not name or Path(name).name != name or name in (".", ".."):
        QMessageBox.warning(parent, "Choose a folder name", "Enter a single name for the new export folder.")
        return None
    output = Path(destination) / name
    if output.exists():
        QMessageBox.warning(parent, "Folder already exists", "Choose a new folder for this export.")
        return None
    return Path(path), output


def review_plan(parent, path, report, catalog):
    """Show what will run and ask the researcher to confirm source permissions."""
    lines = [f"Plan · {path.name}", f"Output · {report['output_destination']}"]
    if report["participants"] is not None:
        lines.append(f"Participants selected · {report['participants']:,}")
    for source in report["downloads"]:
        record = catalog.get(source["resource"])
        size = format_bytes(source["known_download_bytes"])
        if source["unknown_download_files"]:
            size += f" plus {source['unknown_download_files']:,} files of unknown size"
        lines.append(f"{record['name']} · {size}")
    if not report["downloads"]:
        lines.append("Uses the local HBN inputs in the plan.")
    if report["output_estimate_pending"]:
        lines.append("The app will check the final dataset size when its inputs are ready.")
    for volume in report["volumes"]:
        lines.append(
            f"{format_bytes(volume['estimated_peak_bytes'])} budgeted · "
            f"{format_bytes(volume['available_bytes'])} free near {volume['near']}"
        )
    box = QMessageBox(parent)
    box.setWindowTitle("Review study plan")
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setText("\n".join(lines))
    box.setInformativeText("Run this plan once you have permission to use its inputs and download sources.")
    run = box.addButton("Run study plan", QMessageBox.ButtonRole.AcceptRole)
    cancel = box.addButton(QMessageBox.StandardButton.Cancel)
    box.setDefaultButton(cancel)
    box.exec()
    return box.clickedButton() is run
