"""Display a bounded view of the selected output without writing files."""

from PySide6.QtCore import QAbstractTableModel, Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QTableView, QVBoxLayout

from ..widgets import wrapped
from .primary_table import describe_join

PREVIEW_ROWS = 30


class TablePreviewModel(QAbstractTableModel):
    """Provide cells on demand even when the preview has thousands of columns."""

    def __init__(self, table, parent):
        super().__init__(parent)
        self.table = table

    def rowCount(self, parent=None):
        return len(self.table.rows)

    def columnCount(self, parent=None):
        return len(self.table.columns)

    def headerData(self, section, orientation, role):
        if orientation == Qt.Orientation.Horizontal and role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            return self.table.columns[section]
        return super().headerData(section, orientation, role)

    def data(self, index, role):
        if not index.isValid():
            return None
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            field = self.table.columns[index.column()]
            value = self.table.rows[index.row()].get(field)
            if value is not None:
                return str(value)
            if role == Qt.ItemDataRole.ToolTipRole:
                return "Missing value"
        return None


class TablePreviewDialog(QDialog):
    """Show the output rows, fields, and attachment coverage before export."""

    def __init__(self, title, table, parent):
        super().__init__(parent)
        self.setWindowTitle(f"Preview · {title}")
        self.resize(865, 510)
        layout = QVBoxLayout(self)
        count = table.provenance["row_count"]
        rows = len(table.rows)
        if count:
            scope = f"Showing the first {rows:,} of {count:,} rows." if rows < count else f"Showing all {count:,} rows."
        else:
            scope = "There are no rows for this table and selection."
        layout.addWidget(wrapped(f"{scope} {len(table.columns):,} columns. Blank cells are missing values."))
        if coverage := table.provenance.get("join_coverage"):
            layout.addWidget(wrapped(describe_join(coverage), "muted"))
        self.grid = QTableView()
        self.grid.setModel(TablePreviewModel(table, self.grid))
        header = self.grid.horizontalHeader()
        header.setDefaultSectionSize(155)
        header.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.grid.verticalHeader().setDefaultSectionSize(26)
        self.grid.setWordWrap(False)
        self.grid.setAlternatingRowColors(True)
        self.grid.setAccessibleName("Output table preview")
        self._size_first_columns()
        layout.addWidget(self.grid, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _size_first_columns(self):
        """Fit visible short fields without resizing every column of a wide table."""
        for index in range(min(20, self.grid.model().columnCount())):
            self.grid.resizeColumnToContents(index)
            self.grid.setColumnWidth(index, min(240, max(78, self.grid.columnWidth(index))))
