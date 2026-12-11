"""Browse field names without opening participant records."""

from PySide6.QtCore import QStringListModel, QSortFilterProxyModel, Qt
from PySide6.QtWidgets import (
    QComboBox,
    QCompleter,
    QDialog,
    QDialogButtonBox,
    QLineEdit,
    QListView,
    QVBoxLayout,
)

from ..widgets import wrapped


class FieldsDialog(QDialog):
    """Keep long headers searchable and distinguish the evidence sources."""

    def __init__(self, record, field_sets, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Resource fields")
        self.resize(790, 560)
        self.field_sets = field_sets
        layout = QVBoxLayout(self)
        layout.addWidget(wrapped(record["name"], "subheading"))
        if field_sets:
            self._field_list(layout)
        else:
            layout.addWidget(wrapped(
                "A field list hasn’t been recorded for this resource. "
                "Check the provider’s documentation or load an approved HBN table to see its columns."
            ))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _field_list(self, layout):
        self.edition = QComboBox()
        self.edition.setAccessibleName("Field list source")
        for group in self.field_sets:
            self.edition.addItem(f"{group.title} · {group.evidence}")
        if len(self.field_sets) > 8:
            self.edition.setEditable(True)
            self.edition.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
            self.edition.completer().setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
            self.edition.completer().setFilterMode(Qt.MatchFlag.MatchContains)
        layout.addWidget(self.edition)
        self.description = wrapped("", "muted")
        layout.addWidget(self.description)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search field names")
        self.search.setClearButtonEnabled(True)
        layout.addWidget(self.search)
        self.model = QStringListModel(self)
        self.filter = QSortFilterProxyModel(self)
        self.filter.setSourceModel(self.model)
        self.filter.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        view = QListView()
        view.setModel(self.filter)
        view.setUniformItemSizes(True)
        layout.addWidget(view, 1)
        self.count = wrapped("", "muted")
        layout.addWidget(self.count)
        self.edition.currentIndexChanged.connect(self._select)
        self.search.textChanged.connect(self._search)
        self._select()

    def _select(self):
        index = self.edition.currentIndex()
        if index < 0:
            return
        group = self.field_sets[index]
        label = " · ".join(filter(None, (group.evidence, group.version)))
        self.description.setText(label)
        self.description.setToolTip(group.source)
        self.model.setStringList([
            f"{name} · {group.types[name]}" if name in group.types else name
            for name in group.columns
        ])
        self._search(self.search.text())

    def _search(self, text):
        self.filter.setFilterFixedString(text)
        self.count.setText(f"{self.filter.rowCount():,} of {self.model.rowCount():,} fields")
