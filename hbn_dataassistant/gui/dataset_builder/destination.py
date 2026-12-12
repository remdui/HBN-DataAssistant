"""Choose a new study destination consistently for fresh exports and saved plans."""

from pathlib import Path

from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox


def choose_destination(parent, *, container, directory=Path(), name="dataset"):
    """Return a new folder or archive name selected by the researcher."""
    if container == "zip":
        filename, _ = QFileDialog.getSaveFileName(
            parent, "Export dataset", str(directory / (name + ".zip")), "ZIP (*.zip)",
            options=QFileDialog.Option.DontConfirmOverwrite,
        )
        if not filename:
            return None
        output = Path(filename)
        if output.suffix.lower() != ".zip":
            output = output.with_name(output.name + ".zip")
    else:
        folder = QFileDialog.getExistingDirectory(parent, "Choose export parent directory", str(directory))
        if not folder:
            return None
        new_name, ok = QInputDialog.getText(parent, "Export dataset", "New folder name", text=name)
        if not ok:
            return None
        new_name = new_name.strip()
        if not new_name or Path(new_name).name != new_name or new_name in (".", ".."):
            QMessageBox.warning(parent, "Choose a folder name", "Enter a single name for the new export folder.")
            return None
        output = Path(folder) / new_name
    if output.exists():
        QMessageBox.warning(parent, "Output already exists", "Choose a new name for this export.")
        return None
    return output
