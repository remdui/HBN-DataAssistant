"""Choose corresponding visit and informant fields for a merged export."""

from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QGridLayout, QMessageBox,
    QScrollArea, QVBoxLayout, QWidget,
)

from ...research.table_join import validate_join
from ..widgets import label, wrapped
from .columns import ColumnField


class ObservationJoinDialog(QDialog):
    """Keep observation matching explicit for each table."""

    def __init__(self, headers, mapping, parent):
        super().__init__(parent)
        self.setWindowTitle("Match assessment rows")
        self.resize(770, 425)
        self.headers = headers
        self.mapping = mapping
        self.controls = {}
        layout = QVBoxLayout(self)
        layout.addWidget(wrapped(
            "Choose corresponding fields in the same order across tables. "
            "For example, match visit first and informant second. "
            "Participant-level tables supply the same values for each matched observation."
        ))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        rows = QGridLayout(body)
        for column, title in enumerate(("Table", "Participant-level data", "First matching field", "Second field (optional)")):
            rows.addWidget(label(title, "muted"), 0, column)
        for row, (name, columns) in enumerate(headers.items(), 1):
            fields = mapping.get(name, ()) if mapping else ()
            context = QCheckBox()
            context.setAccessibleName(f"{name} has one row per participant")
            context.setChecked(not fields)
            first = ColumnField("Choose field…")
            second = ColumnField("Optional field…")
            for index, field in enumerate((first, second)):
                field.set_columns(
                    [column for column in columns if column != "participant_id"],
                    preferred=fields[index] if index < len(fields) else "",
                )
                field.setEnabled(not context.isChecked())
                context.toggled.connect(lambda checked, control=field: control.setEnabled(not checked))
            self.controls[name] = context, first, second
            for column, control in enumerate((label(name), context, first, second)):
                rows.addWidget(control, row, column)
        rows.setColumnStretch(2, 1)
        rows.setColumnStretch(3, 1)
        rows.setRowStretch(len(headers) + 1, 1)
        scroll.setWidget(body)
        layout.addWidget(scroll, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Use observation keys")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def accept(self):
        """Check that the proposed keys identify the same level of observation."""
        mapping = {}
        try:
            for name, (context, first, second) in self.controls.items():
                if not context.isChecked() and not first.value:
                    raise ValueError(f"{name}: choose the first matching field.")
                mapping[name] = [] if context.isChecked() else [value for value in (first.value, second.value) if value]
            validate_join(self.headers, mapping)
        except ValueError as exc:
            QMessageBox.warning(self, "Check observation keys", str(exc))
            return
        self.mapping = mapping
        super().accept()
