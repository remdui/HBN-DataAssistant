"""Cohort selection over registered local research inputs."""

from PySide6.QtCore import QSignalBlocker, Signal, Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLayout,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from ...research import Filter
from ...research.coverage import input_coverage
from ...research.field_values import profile_field
from ..condition_labels import add_comparisons, describe_condition
from ..filter_value import FilterValue
from ..models import RecordTableModel
from .columns import ColumnField
from .recode import RecodeDialog
from ..catalog.presentation import type_label
from ..widgets import label, wrapped


class FiltersPage(QWidget):
    """Select participants using local input requirements and table conditions."""

    prepare_requested = Signal()
    selection_changed = Signal(object)
    continue_requested = Signal()
    download_requested = Signal()
    numeric_requested = Signal(str, str, str)
    recode_requested = Signal(str, str, object)

    def __init__(self, study):
        """Set up input selection, filter controls, and the participant preview."""
        super().__init__()
        self.study = study
        self.data = None
        self.cohort = None
        self.rules = []
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea(self)
        scroll.setAccessibleName("Participant filters")
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        outer.addWidget(scroll)
        body = QWidget()
        scroll.setWidget(body)
        layout = QVBoxLayout(body)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        layout.setContentsMargins(15, 15, 15, 15)
        layout.setSpacing(11)
        layout.addLayout(self._input_choices())
        self.conditions = self._conditions()
        self.conditions.hide()
        layout.addWidget(self.conditions)
        preview = QHBoxLayout()
        preview.setContentsMargins(15, 0, 15, 12)
        self.summary = wrapped("Load your study inputs to see matching participants.", "muted")
        preview.addWidget(self.summary, 1)
        self.coverage = QPushButton("Input coverage…")
        self.coverage.setEnabled(False)
        self.coverage.clicked.connect(self.show_coverage)
        preview.addWidget(self.coverage)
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
        outer.addLayout(preview)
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
        self.table.setMinimumHeight(130)
        layout.addWidget(self.table, 1)
        self.source.currentTextChanged.connect(self.update_columns)
        self.column.changed.connect(self.update_field_summary)
        self.value.changed.connect(self._value_guidance)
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
        add_comparisons(self.operator)
        self.value = FilterValue()
        row = QHBoxLayout()
        for name, widget in (
            ("Input table", self.source),
            ("Column", self.column),
            ("Comparison", self.operator),
            ("Value", self.value),
        ):
            widget.setAccessibleName(name)
            row.addWidget(widget, 1)
        self.operator.currentIndexChanged.connect(
            lambda: self._set_comparison(self.operator.currentData())
        )
        add = QPushButton("Add condition")
        add.clicked.connect(self.add_rule)
        row.addWidget(add)
        layout.addLayout(row)
        self.field_summary = wrapped("", "muted")
        self.field_summary.hide()
        layout.addWidget(self.field_summary)
        self.rule_list = QListWidget()
        self.rule_list.setMinimumHeight(48)
        self.rule_list.setMaximumHeight(70)
        self.rule_list.hide()
        layout.addWidget(self.rule_list)
        actions = QHBoxLayout()
        self.remove_rule_button = QPushButton("Remove condition")
        self.remove_rule_button.clicked.connect(self.remove_rule)
        self.remove_rule_button.hide()
        actions.addWidget(self.remove_rule_button)
        self.convert = QPushButton("Convert selected column to numbers")
        self.convert.setToolTip("Use numeric output for this measurement without changing the source table.")
        self.convert.clicked.connect(self._convert_column)
        self.convert.setEnabled(False)
        actions.addWidget(self.convert)
        self.recode = QPushButton("Recode values…")
        self.recode.clicked.connect(self._recode_column)
        self.recode.setEnabled(False)
        actions.addWidget(self.recode)
        actions.addStretch()
        layout.addLayout(actions)
        return section

    def _set_comparison(self, operation):
        """Only show a comparison value when the condition uses one."""
        self.value.configure(self.value.profile, operation, keep_value=True)

    def set_cohort(self, cohort):
        """Limit local results to the cohort carried over from Participants."""
        self.cohort = cohort
        self.apply()

    def mark_dirty(self):
        """Invalidate export eligibility when selection criteria change."""
        if self.data is not None and not self.inputs_pending():
            self.selection_changed.emit(None)
            self.next.setEnabled(False)
            self.more_data.setEnabled(False)
            self.coverage.setEnabled(False)
            self.summary.setText("Filters changed. Apply filters before exporting.")

    def inputs_changed(self):
        """Require a reload before exporting with a different set of inputs."""
        selected = self.selected_inputs()
        self.load_button.setEnabled(bool(selected))
        if self.data is None:
            return
        pending = self.inputs_pending()
        for control in (self.required, self.types, self.conditions, self.apply_button):
            control.setEnabled(not pending)
        if not pending:
            self.apply()
            return
        self.selection_changed.emit(None)
        for button in (self.next, self.more_data, self.coverage):
            button.setEnabled(False)
        self.model.set_rows([])
        previous = {item.name for item in self.data.inputs}
        message = "Load selected data to include the new inputs."
        if not selected:
            message = "Choose at least one input to load."
        elif not previous.issubset(selected):
            message = "Loading without a current input will clear the table conditions and recodes."
        self.summary.setText(message)

    def inputs_pending(self):
        """Tell whether the input checklist differs from the loaded data."""
        return self.data is not None and set(self.selected_inputs()) != {
            item.name for item in self.data.inputs
        }

    def set_inputs(self, inputs):
        """Show available inputs and select them by default."""
        self.inputs.clear()
        self.add_inputs(inputs, checked=True)

    def add_inputs(self, inputs, *, checked):
        """Expose new downloads without clearing the current study or checkbox choices."""
        known = {self.inputs.item(index).text() for index in range(self.inputs.count())}
        with QSignalBlocker(self.inputs):
            for source in inputs:
                if source.name in known:
                    continue
                item = QListWidgetItem(source.name)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
                self.inputs.addItem(item)
        self.load_button.setEnabled(bool(self.selected_inputs()))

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
        self.coverage.setEnabled(False)
        self.required.clear()
        self.types.clear()
        self.source.clear()
        self.column.set_columns(())
        self.model.set_rows([])
        self.summary.setText("Inputs changed. Load registered data to begin.")

    def load(self, data, *, keep_filters=False):
        """Populate available fields and show the default participant selection."""
        rules = self.rules if keep_filters else []
        required = self._checked(self.required) if keep_filters else []
        types = self._checked(self.types, role=Qt.ItemDataRole.UserRole) if keep_filters else []
        self.reset()
        self.data = data
        self.conditions.setVisible(bool(data.tables))
        for control in (self.required, self.types, self.conditions):
            control.setEnabled(True)
        self.apply_button.setEnabled(True)
        with QSignalBlocker(self.required), QSignalBlocker(self.types):
            for name in data.membership():
                item = QListWidgetItem(name)
                item.setCheckState(Qt.CheckState.Checked if name in required else Qt.CheckState.Unchecked)
                self.required.addItem(item)
            for dtype in sorted(set(data.types) | set(types)):
                item = QListWidgetItem(type_label(dtype))
                item.setData(Qt.ItemDataRole.UserRole, dtype)
                item.setCheckState(Qt.CheckState.Checked if dtype in types else Qt.CheckState.Unchecked)
                self.types.addItem(item)
        self.rules = rules
        self.rule_list.addItems([describe_condition(rule) for rule in rules])
        self.rule_list.setVisible(bool(rules))
        self.remove_rule_button.setVisible(bool(rules))
        self.source.addItems(list(data.tables))
        self.update_columns()
        self.apply()

    def update_columns(self):
        """Offer the columns from the currently selected table."""
        table = self.data.tables.get(self.source.currentText()) if self.data else None
        self.column.set_columns(table.columns if table else ())
        self.update_field_summary()

    def update_field_summary(self):
        """Show observed and missing assessment rows for the selected field."""
        column = self.column.value
        table = self.data.tables.get(self.source.currentText()) if self.data else None
        profile = None
        if table and column:
            item = next((item for item in self.data.inputs if item.name == self.source.currentText()), None)
            profile = profile_field(table, column, item.record_id if item else "")
        self.value.configure(profile, self.operator.currentData())
        can_prepare = bool(profile and column != "participant_id")
        self.convert.setEnabled(can_prepare)
        self.recode.setEnabled(can_prepare)

    def _convert_column(self):
        profile = self.value.profile
        if not self.column.value or profile is None:
            return
        decimal = "."
        if profile.kind != "number":
            choices = ("Dot (.)", "Comma (,)")
            selected, accepted = QInputDialog.getItem(
                self, "Convert to numbers", "Decimal mark in the source column", choices, editable=False
            )
            if not accepted:
                return
            decimal = "." if selected == choices[0] else ","
        self.numeric_requested.emit(self.source.currentText(), self.column.value, decimal)

    def _recode_column(self):
        column = self.column.value
        if column and self.value.profile:
            dialog = RecodeDialog(column, self.value.profile, self)
            if dialog.exec() == QDialog.DialogCode.Accepted:
                self.recode_requested.emit(self.source.currentText(), column, dialog.options)

    def set_preprocessed(self, data, *, column=None):
        """Update value guidance and selection after preparing a measurement column."""
        self.data = data
        self.update_columns()
        if column is not None:
            self.column.select(column)
        self.apply()

    def _value_guidance(self):
        profile = self.value.profile
        self.field_summary.setVisible(bool(profile))
        if profile:
            self.field_summary.setText(profile.guidance(self.operator.currentData(), self.value.text()))

    def add_rule(self):
        """Add a valid condition to the pending selection criteria."""
        if not self.column.value:
            return
        try:
            rule = Filter(
                self.source.currentText(),
                self.column.value,
                self.operator.currentData(),
                self.value.validated(self.operator.currentData()),
            )
            self.rules.append(rule)
            self.rule_list.addItem(describe_condition(rule))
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

    @staticmethod
    def _checked(control, *, role=Qt.ItemDataRole.DisplayRole):
        return [
            item.data(role) for index in range(control.count())
            if (item := control.item(index)).checkState() == Qt.CheckState.Checked
        ]

    def apply(self):
        """Evaluate the current criteria and publish the selection for export."""
        if self.data is None or self.inputs_pending():
            return
        require = self._checked(self.required)
        types = self._checked(self.types, role=Qt.ItemDataRole.UserRole)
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
            self.coverage.setEnabled(bool(ids))
            self.selection_changed.emit(selection)
        except (ValueError, KeyError) as exc:
            QMessageBox.warning(self, "Cannot apply filters", str(exc))

    def show_coverage(self):
        """Show overlap and repeated assessments before a researcher exports."""
        ids = [
            self.model.record(self.model.index(index, 0))["participant_id"]
            for index in range(self.model.rowCount())
        ]
        fields = (
            ("input", "Input"), ("version", "Version"),
            ("participants_with_data", "With data"), ("participants_without_data", "Without data"),
            ("records", "Rows or files"), ("participants_with_repeated_rows", "With repeated rows"),
        )
        dialog = QDialog(self)
        dialog.setWindowTitle("Input coverage")
        dialog.resize(780, 330)
        layout = QVBoxLayout(dialog)
        layout.addWidget(wrapped(
            f"Loaded data for {len(ids):,} selected participants, before export row filtering."
        ))
        table = QTableView()
        model = RecordTableModel(fields, table)
        model.set_rows(input_coverage(self.data, ids))
        table.setModel(model)
        table.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
        table.verticalHeader().hide()
        table.horizontalHeader().resizeSection(0, 155)
        table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(table)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()
