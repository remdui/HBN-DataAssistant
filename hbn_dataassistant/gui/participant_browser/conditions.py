"""Build conditions from the headers of approved local participant tables."""

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QLineEdit,
    QMessageBox,
)

from ...research import Filter
from ...research.filters import OPERATORS
from ...research.tables import read_columns
from ..dataset_builder.columns import ColumnField
from ..widgets import wrapped


class AgeDialog(QDialog):
    """Use the age reported in HBN’s public demographics table."""

    def __init__(self, value, parent):
        super().__init__(parent)
        self.setWindowTitle("Age range")
        form = QFormLayout(self)
        form.addRow(
            wrapped("Age in HBN’s public demographics table, in years. Both limits are included.")
        )
        self.minimum = QDoubleSpinBox()
        self.maximum = QDoubleSpinBox()
        for field, number in zip((self.minimum, self.maximum), value or (0, 120)):
            field.setRange(0, 120)
            field.setValue(number)
        form.addRow("Minimum age", self.minimum)
        form.addRow("Maximum age", self.maximum)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    @property
    def years(self):
        return (self.minimum.value(), self.maximum.value())

    def accept(self):
        if self.minimum.value() > self.maximum.value():
            QMessageBox.warning(
                self, "Check age range", "The minimum must be at or below the maximum."
            )
            return
        super().accept()


class ConditionDialog(QDialog):
    """Choose one table column and comparison for the participant search."""

    def __init__(self, inputs, parent):
        super().__init__(parent)
        self.setWindowTitle("Add a table condition")
        self.rule = None
        layout = QFormLayout(self)
        self.source = QComboBox()
        for item in inputs:
            self.source.addItem(item.name, item.path)
        self.column = ColumnField("Choose column…")
        self.operator = QComboBox()
        self.operator.addItems(OPERATORS)
        self.value = QLineEdit()
        layout.addRow("Local table", self.source)
        layout.addRow("Column", self.column)
        layout.addRow("Comparison", self.operator)
        layout.addRow("Value", self.value)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)
        self.source.currentIndexChanged.connect(self._columns)
        self.operator.currentTextChanged.connect(self._comparison)
        self._columns()

    def _columns(self):
        try:
            self.column.set_columns(read_columns(self.source.currentData()))
        except (OSError, ValueError):
            self.column.set_columns(())

    def _comparison(self, operator):
        self.value.setEnabled(operator not in {"present", "missing"})
        if not self.value.isEnabled():
            self.value.clear()

    def accept(self):
        """Check the condition before passing it to the shared selection engine."""
        try:
            self.rule = Filter(
                self.source.currentText(),
                self.column.value,
                self.operator.currentText(),
                self.value.text(),
            )
        except ValueError as exc:
            QMessageBox.warning(self, "Cannot use condition", str(exc))
            return
        if not self.column.value:
            QMessageBox.warning(self, "Choose a column", "Choose a column from the local table.")
            return
        super().accept()
