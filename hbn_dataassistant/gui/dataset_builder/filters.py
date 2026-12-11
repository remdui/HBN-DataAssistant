"""Cohort selection over registered local research inputs."""

from PySide6.QtCore import Signal, Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from ...research import Filter
from ...research.filters import OPERATORS
from ..models import RecordTableModel
from .columns import ColumnField
from ..catalog.presentation import type_label
from ..widgets import label, wrapped


class FiltersPage(QWidget):
    """Select participants using local input requirements and table conditions."""

    prepare_requested = Signal()
    selection_changed = Signal(object)
    continue_requested = Signal()
    download_requested = Signal()

    def __init__(self, study):
        """Set up input selection, filter controls, and the participant preview."""
        super().__init__()
        self.study = study
        self.data = None
        self.cohort = None
        self.rules = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(15, 15, 15, 15)
        layout.setSpacing(11)
        layout.addLayout(self._input_choices())
        self.conditions = self._conditions()
        self.conditions.hide()
        layout.addWidget(self.conditions)
        preview = QHBoxLayout()
        self.summary = wrapped("Load your study inputs to see matching participants.", "muted")
        preview.addWidget(self.summary, 1)
        self.apply_button = QPushButton("Apply filters")
        self.apply_button.setEnabled(False)
        self.apply_button.clicked.connect(self.apply)
        preview.addWidget(self.apply_button)
        self.more_data = QPushButton("Find more data…")
        self.more_data.setEnabled(False)
        self.more_data.clicked.connect(self.download_requested)
        preview.addWidget(self.more_data)
        self.next = QPushButton("Continue to export")
        self.next.setObjectName("primary")
        self.next.setEnabled(False)
        self.next.clicked.connect(self.continue_requested)
        preview.addWidget(self.next)
        layout.addLayout(preview)
        self.model = RecordTableModel(
            (("participant_id", "Participant ID"), ("inputs", "Available inputs")),
            self,
        )
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.horizontalHeader().resizeSection(0, 170)
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        layout.addWidget(self.table, 1)
        self.source.currentTextChanged.connect(self.update_columns)
        self.inputs.itemChanged.connect(self.inputs_changed)
        self.required.itemChanged.connect(self.mark_dirty)
        self.types.itemChanged.connect(self.mark_dirty)

    def _input_choices(self):
        """Keep data to load separate from data each participant must have."""
        row = QHBoxLayout()
        self.inputs = QListWidget()
        self.required = QListWidget()
        self.types = QListWidget()
        for title, field in (
            ("Inputs to load", self.inputs),
            ("Require these inputs", self.required),
            ("Require these measurements", self.types),
        ):
            column = QVBoxLayout()
            column.addWidget(label(title, "muted"))
            field.setMaximumHeight(78)
            column.addWidget(field)
            row.addLayout(column, 1)
        self.load_button = QPushButton("Load selected data")
        self.load_button.setObjectName("primary")
        self.load_button.clicked.connect(self.prepare_requested)
        row.addWidget(self.load_button, alignment=Qt.AlignmentFlag.AlignBottom)
        return row

    def _conditions(self):
        """Build the table condition editor and the apply action."""
        section = QFrame()
        section.setObjectName("card")
        layout = QVBoxLayout(section)
        layout.addWidget(label("Table conditions", "subheading"))
        self.source = QComboBox()
        self.column = ColumnField("Choose column…")
        self.operator = QComboBox()
        self.operator.addItems(OPERATORS)
        self.value = QLineEdit()
        self.value.setPlaceholderText("Value")
        row = QHBoxLayout()
        for name, widget in (
            ("Input table", self.source),
            ("Column", self.column),
            ("Comparison", self.operator),
            ("Value", self.value),
        ):
            widget.setAccessibleName(name)
            row.addWidget(widget, 1)
        self.operator.currentTextChanged.connect(self._set_comparison)
        add = QPushButton("Add condition")
        add.clicked.connect(self.add_rule)
        row.addWidget(add)
        layout.addLayout(row)
        self.rule_list = QListWidget()
        self.rule_list.setMaximumHeight(70)
        self.rule_list.hide()
        layout.addWidget(self.rule_list)
        actions = QHBoxLayout()
        self.remove_rule_button = QPushButton("Remove condition")
        self.remove_rule_button.clicked.connect(self.remove_rule)
        self.remove_rule_button.hide()
        actions.addWidget(self.remove_rule_button)
        actions.addStretch()
        layout.addLayout(actions)
        return section

    def _set_comparison(self, operation):
        """Only show a comparison value when the condition uses one."""
        needs_value = operation not in {"present", "missing"}
        self.value.setEnabled(needs_value)
        if not needs_value:
            self.value.clear()

    def set_cohort(self, cohort):
        """Limit local results to the cohort carried over from Participants."""
        self.cohort = cohort
        self.apply()

    def mark_dirty(self):
        """Invalidate export eligibility when selection criteria change."""
        if self.data is not None:
            self.selection_changed.emit(None)
            self.next.setEnabled(False)
            self.more_data.setEnabled(False)
            self.summary.setText("Filters changed. Apply filters before exporting.")

    def inputs_changed(self):
        """Discard the loaded selection when the chosen inputs change."""
        self.load_button.setEnabled(bool(self.selected_inputs()))
        self.reset()
        self.selection_changed.emit(None)

    def set_inputs(self, inputs):
        """Show available inputs and select them by default."""
        self.inputs.clear()
        self.load_button.setEnabled(bool(inputs))
        for source in inputs:
            item = QListWidgetItem(source.name)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked)
            self.inputs.addItem(item)

    def selected_inputs(self):
        """List the inputs the researcher chose to load."""
        return [
            self.inputs.item(i).text()
            for i in range(self.inputs.count())
            if self.inputs.item(i).checkState() == Qt.CheckState.Checked
        ]

    def reset(self):
        """Clear loaded data, criteria, and results."""
        self.data = None
        self.rules = []
        self.rule_list.clear()
        self.rule_list.hide()
        self.remove_rule_button.hide()
        self.conditions.hide()
        self.apply_button.setEnabled(False)
        self.next.setEnabled(False)
        self.more_data.setEnabled(False)
        self.required.clear()
        self.types.clear()
        self.source.clear()
        self.column.set_columns(())
        self.model.set_rows([])
        self.summary.setText("Inputs changed. Load registered data to begin.")

    def load(self, data):
        """Populate available fields and show the default participant selection."""
        self.reset()
        self.data = data
        self.conditions.setVisible(bool(data.tables))
        self.apply_button.setEnabled(True)
        for name in data.membership():
            item = QListWidgetItem(name)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.required.addItem(item)
        for dtype in sorted(data.types):
            item = QListWidgetItem(type_label(dtype))
            item.setData(Qt.ItemDataRole.UserRole, dtype)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.types.addItem(item)
        self.source.addItems(list(data.tables))
        self.update_columns()
        self.apply()

    def update_columns(self):
        """Offer the columns from the currently selected table."""
        table = self.data.tables.get(self.source.currentText()) if self.data else None
        self.column.set_columns(table.columns if table else ())

    def add_rule(self):
        """Add a valid condition to the pending selection criteria."""
        if not self.column.value:
            return
        try:
            rule = Filter(
                self.source.currentText(),
                self.column.value,
                self.operator.currentText(),
                self.value.text(),
            )
            self.rules.append(rule)
            comparison = (
                f"is {rule.operator}"
                if rule.operator in {"present", "missing"}
                else f"{rule.operator} {rule.value}"
            )
            self.rule_list.addItem(f"{rule.source} · {rule.column} {comparison}")
            self.rule_list.show()
            self.remove_rule_button.show()
            self.mark_dirty()
        except ValueError as exc:
            QMessageBox.warning(self, "Invalid filter", str(exc))

    def remove_rule(self):
        """Remove the highlighted condition from the pending criteria."""
        index = self.rule_list.currentRow()
        if index >= 0:
            self.rules.pop(index)
            self.rule_list.takeItem(index)
            self.rule_list.setVisible(bool(self.rules))
            self.remove_rule_button.setVisible(bool(self.rules))
            self.mark_dirty()

    def apply(self):
        """Evaluate the current criteria and publish the selection for export."""
        if self.data is None:
            return
        require = [
            self.required.item(i).text()
            for i in range(self.required.count())
            if self.required.item(i).checkState() == Qt.CheckState.Checked
        ]
        types = [
            self.types.item(i).data(Qt.ItemDataRole.UserRole)
            for i in range(self.types.count())
            if self.types.item(i).checkState() == Qt.CheckState.Checked
        ]
        try:
            selection = self.study.select(
                self.data,
                require=require,
                require_types=types,
                filters=self.rules,
                cohort=self.cohort,
            )
            ids = selection.participant_ids
            membership = self.data.membership()
            self.model.set_rows(
                [
                    {
                        "participant_id": pid,
                        "inputs": [name for name, members in membership.items() if pid in members],
                    }
                    for pid in ids
                ]
            )
            count = len(ids)
            noun = "participant" if count == 1 else "participants"
            total = len(set().union(*membership.values()))
            self.summary.setText(f"{count:,} {noun} selected from {total:,}.")
            self.next.setEnabled(bool(ids))
            self.more_data.setEnabled(bool(ids))
            self.selection_changed.emit(selection)
        except (ValueError, KeyError) as exc:
            QMessageBox.warning(self, "Cannot apply filters", str(exc))
