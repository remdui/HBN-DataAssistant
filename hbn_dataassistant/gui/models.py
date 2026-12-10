"""Qt view models; domain records remain plain Python objects."""

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt


class RecordTableModel(QAbstractTableModel):
    """Adapt dictionaries to the column order and labels of a Qt table."""

    def __init__(self, columns: tuple[tuple[str, str], ...], parent=None):
        """Define the record keys and headings shown by this table."""
        super().__init__(parent)
        self.columns = columns
        self._rows: list[dict] = []

    def set_rows(self, rows: list[dict]) -> None:
        """Replace the records and notify attached views."""
        self.beginResetModel()
        self._rows = rows
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        """Report the number of records at the root of the table."""
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent=QModelIndex()):
        """Report the configured columns for a flat table."""
        return 0 if parent.isValid() else len(self.columns)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        """Format one display cell from its underlying record."""
        if not index.isValid() or not (0 <= index.row() < len(self._rows)):
            return None
        value = self._rows[index.row()].get(self.columns[index.column()][0], "")
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            if isinstance(value, (tuple, list)):
                return ", ".join(map(str, value))
            return "" if value is None else str(value)
        return None

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        """Return the configured label for a horizontal heading."""
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.columns[section][1]
        return super().headerData(section, orientation, role)

    def record(self, index: QModelIndex) -> dict | None:
        """Return the underlying record for a valid model row."""
        return (
            self._rows[index.row()]
            if index.isValid() and 0 <= index.row() < len(self._rows)
            else None
        )
