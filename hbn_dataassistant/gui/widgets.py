"""Reusable presentation widgets."""

import json
from PySide6.QtCore import QSortFilterProxyModel, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QFontDatabase
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFrame,
    QHeaderView,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTableView,
    QVBoxLayout,
    QWidget,
)
from .models import RecordTableModel


def label(text, role=None):
    """Create a label with an optional role for the shared theme."""
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    if role:
        widget.setObjectName(role)
    return widget


def wrapped(text, role=None):
    """Create a word-wrapped label for researcher-facing text."""
    widget = label(text, role)
    widget.setWordWrap(True)
    return widget


def json_view():
    """Create a read-only monospace view for structured details."""
    edit = QPlainTextEdit()
    edit.setReadOnly(True)
    edit.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
    edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
    return edit


class TableInspector(QWidget):
    """Sortable table with a selected-record inspector, usable by multiple tabs."""

    def __init__(self, columns, resolver=lambda row: row, parent=None):
        """Pair a sortable record table with an inspector panel."""
        super().__init__(parent)
        self.resolver = resolver
        self.model = RecordTableModel(columns, self)
        self.proxy = QSortFilterProxyModel(self)
        self.proxy.setSourceModel(self.model)
        self.proxy.setSortCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(32)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setDefaultSectionSize(130)
        header.resizeSection(0, 290)
        header.setStretchLastSection(True)
        self.table.setMinimumWidth(270)
        self.inspector = QFrame()
        self.inspector.setObjectName("inspector")
        self.inspector.setMinimumWidth(265)
        detail = QVBoxLayout(self.inspector)
        detail.setContentsMargins(12, 12, 12, 12)
        self.title = wrapped("Select a record", "subheading")
        self.description = wrapped("Select a row to inspect the registered metadata.", "muted")
        self.json = json_view()
        self.copy = QPushButton("Copy JSON")
        self.open = QPushButton("Open source")
        self.copy.clicked.connect(self._copy)
        self.open.clicked.connect(self._open)
        actions = QHBoxLayout()
        actions.addWidget(self.copy)
        actions.addWidget(self.open)
        detail.addWidget(self.title)
        detail.addWidget(self.description)
        detail.addLayout(actions)
        detail.addWidget(self.json, 1)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(self.table)
        splitter.addWidget(self.inspector)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        splitter.setSizes([650, 400])
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(splitter)
        self.table.selectionModel().currentRowChanged.connect(self._selection)
        self._url = None
        self.clear_detail()

    def set_rows(self, rows):
        """Replace the records and clear details from the previous selection."""
        self.model.set_rows(rows)
        self.clear_detail()
        if self.proxy.rowCount():
            self.table.selectRow(0)
            self.table.setCurrentIndex(self.proxy.index(0, 0))
            self._selection(self.proxy.index(0, 0), self.proxy.index(-1, -1))

    def clear_detail(self):
        """Clear the inspector and disable actions that need a record."""
        self.title.setText("No record selected")
        self.description.setText("Select a row to inspect the registered metadata.")
        self.json.clear()
        self._url = None
        self.copy.setEnabled(False)
        self.open.setEnabled(False)

    def _selection(self, current, previous):
        """Resolve the selected table row and display its details."""
        row = self.model.record(self.proxy.mapToSource(current))
        if row is None:
            self.clear_detail()
            return
        detail = self.resolver(row)
        self.title.setText(str(row.get("name") or row.get("id") or row.get("release") or "Details"))
        desc = row.get("description", "")
        # Avoid allowing long catalog strings to expand the entire inspector.
        self.description.setText(str(desc)[:420] + ("…" if len(str(desc)) > 420 else ""))
        self.json.setPlainText(json.dumps(detail, indent=2, ensure_ascii=False))
        self.copy.setEnabled(True)
        self._url = None
        for candidate in (detail.get("source_url"), row.get("url")):
            if isinstance(candidate, str):
                url = QUrl(candidate)
                if url.isValid() and url.scheme() in ("http", "https") and url.host():
                    self._url = url
                    break
        self.open.setEnabled(self._url is not None)

    def _copy(self):
        """Copy the current record details to the clipboard."""
        QApplication.clipboard().setText(self.json.toPlainText())

    def _open(self):
        """Open the selected record's source URL in the default browser."""
        if self._url is not None and not QDesktopServices.openUrl(self._url):
            QMessageBox.warning(self, "Cannot open source", self._url.toString())
