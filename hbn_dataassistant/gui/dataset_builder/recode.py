"""Set exact category labels and missing codes for one prepared column."""

import math
import re

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHeaderView, QLineEdit,
    QMessageBox, QPushButton, QTableWidget, QVBoxLayout,
)

from ..widgets import wrapped


class RecodeDialog(QDialog):
    """Make a new measurement column using a visible mapping of source codes."""

    def __init__(self, column, profile, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Recode {column}")
        self.resize(540, 450)
        self.options = None
        layout = QVBoxLayout(self)
        layout.addWidget(wrapped("Add a new column using the codes from your assessment or source dictionary."))
        if profile and profile.choices:
            layout.addWidget(wrapped(f"Observed codes · {', '.join(profile.choices)}", "muted"))
        form = QFormLayout()
        self.output = QLineEdit(f"{column}_recoded")
        self.kind = QComboBox()
        self.kind.addItem("Text labels", "text")
        self.kind.addItem("Numbers", "numeric")
        form.addRow("New column", self.output)
        form.addRow("Values to write", self.kind)
        layout.addLayout(form)
        self.codes = QTableWidget(3, 2)
        self.codes.setAccessibleName("Recoding rules")
        self.codes.setHorizontalHeaderLabels(("Original code", "New value"))
        self.codes.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.codes, 1)
        more = QPushButton("Add a code")
        more.clicked.connect(lambda: self.codes.insertRow(self.codes.rowCount()))
        layout.addWidget(more)
        layout.addWidget(wrapped("Leave the new value blank to mark the original code as missing.", "muted"))
        self.keep = QCheckBox("Keep source codes without a rule")
        layout.addWidget(self.keep)
        actions = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Apply | QDialogButtonBox.StandardButton.Cancel
        )
        actions.button(QDialogButtonBox.StandardButton.Apply).clicked.connect(self.accept)
        actions.rejected.connect(self.reject)
        layout.addWidget(actions)

    def _value(self, row, column):
        cell = self.codes.item(row, column)
        return cell.text().strip() if cell else ""

    def _mapping(self):
        mapping = {}
        for row in range(self.codes.rowCount()):
            code, value = self._value(row, 0), self._value(row, 1)
            if not code and not value:
                continue
            if not code or code in mapping:
                raise ValueError(f"Rule {row + 1} needs an original code that appears once.")
            if value and self.kind.currentData() == "numeric":
                try:
                    value = int(value) if re.fullmatch(r"[+-]?\d+", value) else float(value)
                    if isinstance(value, float) and not math.isfinite(value):
                        raise ValueError
                except ValueError as exc:
                    raise ValueError(f"Rule {row + 1} needs a finite number.") from exc
            mapping[code] = value if value != "" else None
        return mapping

    def accept(self):
        """Check the form before sending the recode operation to the study."""
        try:
            mapping = self._mapping()
            if not mapping or not self.output.text().strip():
                raise ValueError("Choose a new column name and add at least one recode rule.")
        except ValueError as exc:
            QMessageBox.warning(self, "Check recode rules", str(exc))
            return
        self.options = {
            "output": self.output.text().strip(), "mapping": mapping,
            "unmapped": "keep" if self.keep.isChecked() else "error",
        }
        super().accept()
