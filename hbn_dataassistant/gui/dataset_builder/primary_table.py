"""Choose which observations to keep and how to attach their context."""

from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGroupBox, QHBoxLayout,
    QLabel, QLayout, QMessageBox, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from ...research.anchor_join import validate_anchor_join
from ..widgets import wrapped
from .columns import ColumnField


class TableAttachment(QGroupBox):
    """Choose one table's role and any fields that locate the right source row."""

    def __init__(self, name, primary_columns, columns, saved):
        super().__init__(name)
        self.primary_columns = primary_columns
        self.columns = columns
        self.pairs = {}
        self.role = QComboBox()
        self.role.setAccessibleName(f"How to use {name}")
        self.role.addItem("Use for filtering only", "selection")
        self.role.addItem("Attach by participant ID", "participant")
        self.role.addItem("Attach by ID and matching fields", "fields")
        layout = QVBoxLayout(self)
        layout.addWidget(self.role)
        self.field_list = QWidget()
        self.field_layout = QVBoxLayout(self.field_list)
        self.field_layout.setContentsMargins(0, 0, 0, 0)
        self.field_layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        layout.addWidget(self.field_list)
        headings = QHBoxLayout()
        headings.addWidget(QLabel("Field in primary table"), 1)
        headings.addWidget(QLabel("Field in attached table"), 1)
        self.field_layout.addLayout(headings)
        self.add = QPushButton("Add matching field")
        self.add.clicked.connect(lambda: self._add_pair())
        self.field_layout.addWidget(self.add)
        for primary, attached in (saved or {}).items():
            self._add_pair(primary, attached)
        self.role.currentIndexChanged.connect(self._role_changed)
        if saved is not None:
            self.role.setCurrentIndex(self.role.findData("fields" if saved else "participant"))
        self._role_changed()

    def _role_changed(self):
        fields = self.role.currentData() == "fields"
        self.field_list.setVisible(fields)
        if fields and not self.pairs:
            self._add_pair()

    def _add_pair(self, primary="", attached=""):
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        first = ColumnField("Primary table field…")
        first.set_columns(self.primary_columns, preferred=primary)
        second = ColumnField("This table's field…")
        second.set_columns(self.columns, preferred=attached)
        remove = QPushButton("Remove")
        remove.clicked.connect(lambda: self._remove_pair(row))
        layout.addWidget(first, 1)
        layout.addWidget(second, 1)
        layout.addWidget(remove)
        self.field_layout.insertWidget(self.field_layout.count() - 1, row)
        self.pairs[row] = first, second

    def _remove_pair(self, row):
        del self.pairs[row]
        self.field_layout.removeWidget(row)
        row.deleteLater()

    def matching_fields(self):
        """Return None for a selection-only table or a mapping for an attachment."""
        mode = self.role.currentData()
        if mode == "selection":
            return None
        if mode == "participant":
            return {}
        fields = {}
        for primary, attached in self.pairs.values():
            if not primary.value or not attached.value:
                raise ValueError(f"{self.title()}: choose both columns for each matching field.")
            if primary.value in fields:
                raise ValueError(f"{self.title()}: choose each primary column once.")
            fields[primary.value] = attached.value
        if not fields:
            raise ValueError(f"{self.title()}: add at least one pair of matching columns.")
        return fields


class PrimaryTableDialog(QDialog):
    """Configure the primary export table and inspect the match for each source."""

    def __init__(self, headers, spec, parent):
        super().__init__(parent)
        self.setWindowTitle("Choose the rows to keep")
        self.resize(720, 555)
        self.headers = headers
        self.spec = spec
        self.attachments = {}
        box = QVBoxLayout(self)
        box.addWidget(wrapped(
            "The primary table supplies every output row. Attach one matching row per source, "
            "such as demographics by participant or scan quality by participant and session. "
            "When there is no match, the attached fields stay blank."
        ))
        form = QFormLayout()
        self.primary = ColumnField("Choose primary table…")
        self.primary.set_columns(headers, preferred=spec["anchor"] if spec else "")
        self.primary.changed.connect(self._show_attachments)
        form.addRow("Keep all rows from", self.primary)
        box.addLayout(form)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        box.addWidget(self.scroll, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.confirm = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.confirm.setText("Use this layout")
        self.confirm.setObjectName("primary")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        box.addWidget(buttons)
        self._show_attachments()

    def _show_attachments(self):
        primary = self.primary.value
        self.confirm.setEnabled(bool(primary))
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        self.attachments = {}
        if primary:
            self._add_attachments(primary, layout)
        else:
            layout.addWidget(wrapped("Choose which table supplies the rows of your analysis."))
        layout.addStretch()
        self.scroll.setWidget(panel)

    def _add_attachments(self, primary, layout):
        saved = self.spec["keys"] if self.spec and primary == self.spec["anchor"] else {}
        fields = tuple(field for field in self.headers[primary] if field != "participant_id")
        for name, headers in self.headers.items():
            if name != primary:
                other = tuple(field for field in headers if field != "participant_id")
                card = TableAttachment(name, fields, other, saved.get(name))
                self.attachments[name] = card
                layout.addWidget(card)

    def accept(self):
        """Validate all chosen fields before saving the dialog settings."""
        try:
            keys = {name: fields for name, card in self.attachments.items()
                    if (fields := card.matching_fields()) is not None}
            spec = {"anchor": self.primary.value, "keys": keys}
            validate_anchor_join(self.headers, spec)
        except ValueError as exc:
            QMessageBox.warning(self, "Check matching fields", str(exc))
            return
        self.spec = spec
        super().accept()


def describe_join(coverage):
    """Explain match counts in fresh and saved study reviews."""
    lines = [
        f"Primary table · {coverage['primary_table']}",
        f"{coverage['primary_rows']:,} rows from {coverage['participants_with_primary_rows']:,} "
        f"of {coverage['selected_participants']:,} selected participants.",
    ]
    attachments = sorted(coverage["attachments"], key=lambda row: row["unmatched_rows"], reverse=True)
    for row in attachments[:5]:
        line = f"{row['input']} · {row['matched_rows']:,} matched, {row['unmatched_rows']:,} unmatched"
        if missing := row["primary_rows_without_key"]:
            line += f" ({missing:,} missing a matching field)"
        lines.append(line)
    if len(attachments) > 5:
        lines.append(f"See join_coverage.tsv in the export for all {len(attachments):,} attachments.")
    return "\n".join(lines)
