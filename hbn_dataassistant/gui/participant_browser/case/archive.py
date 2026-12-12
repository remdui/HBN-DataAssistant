"""Browse an archive's participant files without extracting them."""

from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLineEdit, QVBoxLayout

from ....research.storage import format_bytes
from ...widgets import wrapped
from .panels import _table


class ArchiveContentsDialog(QDialog):
    """Show file names and sizes recorded in the archive's headers."""

    def __init__(self, filename, entries, parent):
        super().__init__(parent)
        self.setWindowTitle("Participant archive contents")
        self.resize(820, 460)
        self.entries = entries
        layout = QVBoxLayout(self)
        layout.addWidget(wrapped(filename, "subheading"))
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find a file or sequence")
        self.search.textChanged.connect(self._filter)
        layout.addWidget(self.search)
        grid, self.model = _table((("member", "File inside archive"), ("size", "Uncompressed size")), (620,))
        layout.addWidget(grid, 1)
        self.summary = wrapped("", "muted")
        layout.addWidget(self.summary)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._filter()

    def _filter(self):
        terms = self.search.text().casefold().split()
        rows = [{"member": row["member"], "size": format_bytes(row["size_bytes"])} for row in self.entries
                if all(word in row["member"].casefold() for word in terms)]
        self.model.set_rows(rows)
        self.summary.setText(f"{len(rows):,} of {len(self.entries):,} participant files")
