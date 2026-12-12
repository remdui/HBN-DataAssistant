"""Find columns by their actual table headers."""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLineEdit,
    QListWidget,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
)


class ColumnPicker(QDialog):
    """Search real headers in a scrollable list, including wide tables."""

    def __init__(self, columns, parent=None, *, selected=None, title="Choose a column"):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(490, 430)
        self.columns = columns
        self.selection = selected
        layout = QVBoxLayout(self)
        self.search = QLineEdit()
        self.search.setAccessibleName("Search column names")
        self.search.setPlaceholderText("Search column names")
        layout.addWidget(self.search)
        self.results = QListWidget()
        self.results.setAccessibleName("Matching columns")
        layout.addWidget(self.results, 1)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.confirm = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.confirm.setText("Use column")
        self.confirm.setObjectName("primary")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.search.textChanged.connect(self._filter)
        self.results.currentTextChanged.connect(self._select)
        self.results.itemDoubleClicked.connect(lambda _item: self.accept())
        self._filter()

    def _filter(self):
        previous = self.selection
        terms = self.search.text().casefold().split()
        matching = [name for name in self.columns if all(term in name.casefold() for term in terms)]
        self.results.clear()
        self.results.addItems(matching)
        if matching:
            self.results.setCurrentRow(matching.index(previous) if previous in matching else 0)
        else:
            self._select("")

    def _select(self, value):
        self.selection = value
        self.confirm.setEnabled(bool(value))


class ColumnField(QPushButton):
    """Show one chosen column and open the searchable header list on request."""

    changed = Signal()

    def __init__(self, title):
        super().__init__()
        self.prompt = title
        self.setAccessibleName(title.removesuffix("…"))
        self.setMinimumWidth(128)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.columns = ()
        self.value = ""
        self.setText(title)
        self.setEnabled(False)
        self.clicked.connect(self._choose)

    def set_columns(self, columns, *, preferred=""):
        """Retain a valid previous selection or use an explicit preferred header."""
        self.columns = tuple(columns)
        value = self.value if self.value in self.columns else preferred
        self.select(value)
        self.setEnabled(bool(self.columns))

    def select(self, value):
        """Set a valid column or return the field to its prompt."""
        selected = value if value in self.columns else ""
        if self.value == selected:
            return
        self.value = selected
        self.setText(self.value or self.prompt)
        self.setToolTip(self.value)
        self.changed.emit()

    def _choose(self):
        dialog = ColumnPicker(
            self.columns, self, selected=self.value, title=self.prompt.removesuffix("…")
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.select(dialog.selection)
