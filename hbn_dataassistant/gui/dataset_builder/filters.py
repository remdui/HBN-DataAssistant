"""Cohort selection over registered local research inputs."""

from PySide6.QtCore import Signal, Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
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
from ..widgets import wrapped


class FiltersPage(QWidget):
    """Select participants using local input requirements and table conditions."""

    prepare_requested = Signal()
    selection_changed = Signal(object)

    def __init__(self, study):
        """Set up input selection, filter controls, and the participant preview."""
        super().__init__()
        self.study = study
        self.data = None
        self.rules = []
        layout = QVBoxLayout(self)
        layout.addWidget(
            wrapped(
                "By default all participants represented in registered inputs are included. Require input membership or add conditions on table variables."
            )
        )
        self.inputs = QListWidget()
        self.inputs.setMaximumHeight(100)
        layout.addWidget(wrapped("Local inputs to use (all selected by default)"))
        layout.addWidget(self.inputs)
        prepare = QPushButton("Load selected data")
        prepare.clicked.connect(self.prepare_requested)
        layout.addWidget(prepare)
        self.required = QListWidget()
        self.required.setMaximumHeight(120)
        layout.addWidget(wrapped("Require data from each checked input"))
        layout.addWidget(self.required)
        self.types = QListWidget()
        self.types.setMaximumHeight(100)
        layout.addWidget(wrapped("Require recognized local measurement types"))
        layout.addWidget(self.types)
        form = QFormLayout()
        self.source = QComboBox()
        self.column = QComboBox()
        self.operator = QComboBox()
        self.operator.addItems(OPERATORS)
        self.value = QLineEdit()
        row = QHBoxLayout()
        for widget in (self.source, self.column, self.operator, self.value):
            row.addWidget(widget)
        add = QPushButton("Add condition")
        add.clicked.connect(self.add_rule)
        row.addWidget(add)
        form.addRow("Filter", row)
        layout.addLayout(form)
        self.rule_list = QListWidget()
        self.rule_list.setMaximumHeight(110)
        layout.addWidget(self.rule_list)
        actions = QHBoxLayout()
        remove = QPushButton("Remove selected condition")
        remove.clicked.connect(self.remove_rule)
        apply = QPushButton("Apply filters")
        apply.clicked.connect(self.apply)
        actions.addWidget(remove)
        actions.addWidget(apply)
        actions.addStretch()
        layout.addLayout(actions)
        self.summary = wrapped("Load registered data to begin.")
        layout.addWidget(self.summary)
        self.model = RecordTableModel(
            (("participant_id", "Participant ID"), ("inputs", "Available local inputs")), self
        )
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table, 1)
        self.source.currentTextChanged.connect(self.update_columns)
        self.inputs.itemChanged.connect(self.inputs_changed)
        self.required.itemChanged.connect(self.mark_dirty)
        self.types.itemChanged.connect(self.mark_dirty)

    def mark_dirty(self):
        """Invalidate export eligibility when selection criteria change."""
        if self.data is not None:
            self.selection_changed.emit(None)
            self.summary.setText("Filters changed. Apply filters before exporting.")

    def inputs_changed(self):
        """Discard the loaded selection when the chosen inputs change."""
        self.reset()
        self.selection_changed.emit(None)

    def set_inputs(self, inputs):
        """Show available inputs and select them by default."""
        self.inputs.clear()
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
        self.required.clear()
        self.types.clear()
        self.source.clear()
        self.column.clear()
        self.model.set_rows([])
        self.summary.setText("Inputs changed. Load registered data to begin.")

    def load(self, data):
        """Populate available fields and show the default participant selection."""
        self.reset()
        self.data = data
        for name in data.membership():
            item = QListWidgetItem(name)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.required.addItem(item)
        for dtype in sorted(data.types):
            item = QListWidgetItem(dtype)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.types.addItem(item)
        self.source.addItems(list(data.tables))
        self.update_columns()
        self.apply()

    def update_columns(self):
        """Offer the columns from the currently selected table."""
        self.column.clear()
        if self.data and self.source.currentText() in self.data.tables:
            self.column.addItems(list(self.data.tables[self.source.currentText()].columns))

    def add_rule(self):
        """Add a valid condition to the pending selection criteria."""
        if not self.column.currentText():
            return
        try:
            rule = Filter(
                self.source.currentText(),
                self.column.currentText(),
                self.operator.currentText(),
                self.value.text(),
            )
            self.rules.append(rule)
            self.rule_list.addItem(f"{rule.source}.{rule.column} {rule.operator} {rule.value}")
            self.mark_dirty()
        except ValueError as exc:
            QMessageBox.warning(self, "Invalid filter", str(exc))

    def remove_rule(self):
        """Remove the highlighted condition from the pending criteria."""
        index = self.rule_list.currentRow()
        if index >= 0:
            self.rules.pop(index)
            self.rule_list.takeItem(index)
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
            self.types.item(i).text()
            for i in range(self.types.count())
            if self.types.item(i).checkState() == Qt.CheckState.Checked
        ]
        try:
            selection = self.study.select(
                self.data, require=require, require_types=types, filters=self.rules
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
            self.summary.setText(
                f"{len(ids):,} participants selected from {len(set().union(*membership.values())):,}."
            )
            self.selection_changed.emit(selection)
        except (ValueError, KeyError) as exc:
            QMessageBox.warning(self, "Cannot apply filters", str(exc))
