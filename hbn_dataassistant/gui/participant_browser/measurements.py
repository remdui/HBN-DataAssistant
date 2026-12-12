"""Browse fields across the HBN dictionaries and tables before choosing a filter."""

from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QHeaderView, QLineEdit, QTableView, QVBoxLayout,
)

from ..models import RecordTableModel
from ..widgets import wrapped


class MeasurementFieldsDialog(QDialog):
    """Search field names and guide researchers to a filter or the source access steps."""

    def __init__(self, sources, parent=None):
        super().__init__(parent)
        self.sources = tuple(sorted(sources, key=lambda source: (not source.source, source.title.casefold())))
        self.setWindowTitle("Participant measures")
        self.resize(840, 470)
        layout = QVBoxLayout(self)
        layout.addWidget(wrapped(
            "Search published fields and local inputs. An approved LORIS export is needed "
            "before you can filter by restricted assessment scores.", "muted",
        ))
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search by measure, assessment or field name, for example IQ")
        self.search.setClearButtonEnabled(True)
        layout.addWidget(self.search)

        self.model = RecordTableModel((("title", "HBN table or assessment"), ("state", "Access")), self)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSelectionMode(QTableView.SelectionMode.SingleSelection)
        self.table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(1, 180)
        layout.addWidget(self.table, 1)
        self.preview = wrapped("", "muted")
        layout.addWidget(self.preview)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.choose = buttons.button(QDialogButtonBox.StandardButton.Ok)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.table.doubleClicked.connect(lambda _index: self.accept())
        layout.addWidget(buttons)
        self.search.textChanged.connect(self._search)
        self.table.selectionModel().currentRowChanged.connect(self._preview)
        self._search()
        self.search.setFocus()

    def selection(self):
        """Return the selected source and its matching field names."""
        return self.model.record(self.table.currentIndex())

    def _search(self):
        query = self.search.text().strip()
        self.model.set_rows([
            {"title": source.title, "state": source.state, "source": source, "fields": fields}
            for source in self.sources if (fields := source.match(query)) is not None
        ])
        if self.model.rowCount():
            self.table.selectRow(0)
        self._preview()

    def _preview(self):
        choice = self.selection()
        self.choose.setEnabled(choice is not None)
        if choice is None:
            self.preview.setText("No matching measures.")
            return
        source, fields = choice["source"], choice["fields"]
        self.choose.setText(
            "Set condition…" if source.source else
            "View access and import…" if source.state == "LORIS export needed" else "View in Catalog"
        )
        if fields:
            shown = ", ".join(sorted(fields, key=len)[:7])
            remaining = f" · {len(fields) - 7:,} more" if len(fields) > 7 else ""
            self.preview.setText(shown + remaining)
        else:
            self.preview.setText("Open the source for its field details.")

    def accept(self):
        if self.selection() is not None:
            super().accept()
