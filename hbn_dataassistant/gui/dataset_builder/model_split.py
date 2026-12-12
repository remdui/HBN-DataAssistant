"""Configure and review participant-level model splits."""

from pathlib import Path

from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QMessageBox,
    QPushButton, QSpinBox, QVBoxLayout,
)

from ...research.partitions import DEFAULT_SEED, DEFAULT_TEST_PERCENT, DEFAULT_TUNE_PERCENT, participant_split
from ..widgets import wrapped
from .columns import ColumnField


def describe_split(details):
    """Display actual participant counts in an export or saved plan review."""
    counts = details["counts"]
    summary = f"Model split · {counts['train']:,} training, {counts['tune']:,} tuning, {counts['test']:,} test"
    if "holdout" in details:
        summary += f"\nHeld-out group · {details['holdout']['value']}"
    if "assignment_file" in details:
        summary += f"\nReused assignments · {details['assignment_file']}"
    return summary


class ModelSplitDialog(QDialog):
    """Choose a seeded split or reserve an entire recorded group for testing."""

    def __init__(self, data, ids, settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Split participants for model evaluation")
        self.setMinimumWidth(490)
        self.data = data
        self.ids = set(ids)
        self.settings = settings
        options = settings or {}
        group = options.get("holdout", {})
        self.assignment_file = options.get("assignment_file", "")
        self.assignment_sha256 = options.get("assignment_sha256")
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.mode = QComboBox()
        self.mode.addItem("No split", "none")
        self.mode.addItem("Split by participant", "random")
        self.mode.addItem("Hold out a group", "holdout")
        self.mode.addItem("Reuse saved assignments", "saved")
        previous = "saved" if self.assignment_file else "holdout" if group else "random" if settings is not None else "none"
        self.mode.setCurrentIndex(self.mode.findData(previous))
        form.addRow("Method", self.mode)
        self.tune = self._percent(DEFAULT_TUNE_PERCENT, 0, 98, options.get("tune_percent"))
        self.tune.setToolTip("Use tuning participants to choose model settings. Set 0 to skip this split.")
        self.test = self._percent(DEFAULT_TEST_PERCENT, 1, 99, options.get("test_percent"))
        self.seed = QSpinBox()
        self.seed.setRange(0, 2**31 - 1)
        self.seed.setValue(options.get("seed", DEFAULT_SEED))
        self.seed.setToolTip("Use the same cohort and seed to reproduce a generated split.")
        form.addRow("Tuning share", self.tune)
        form.addRow("Test share", self.test)
        form.addRow("Split seed", self.seed)
        self.input = QComboBox()
        self.input.addItems(data.tables)
        self.input.setCurrentText(group.get("input", self.input.currentText()))
        self.column = ColumnField("Choose group column…")
        self.value = QComboBox()
        self.value.setEditable(True)
        self.value.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.value.lineEdit().setPlaceholderText("Choose or type a value from the table")
        form.addRow("Group table", self.input)
        form.addRow("Group column", self.column)
        form.addRow("Group to test", self.value)
        self.assignment_picker = QPushButton()
        self.assignment_picker.setAccessibleName("Saved participant assignments")
        self.assignment_picker.clicked.connect(self._choose_assignment_file)
        self._show_assignment_file()
        form.addRow("Assignments", self.assignment_picker)
        self.note = wrapped("", "muted")
        layout.addLayout(form)
        layout.addWidget(self.note)
        layout.addStretch()
        actions = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Apply | QDialogButtonBox.StandardButton.Cancel
        )
        actions.button(QDialogButtonBox.StandardButton.Apply).clicked.connect(self.accept)
        actions.rejected.connect(self.reject)
        layout.addWidget(actions)
        self.mode.currentIndexChanged.connect(lambda: self._show_method(form))
        self.input.currentTextChanged.connect(lambda: self._choose_input())
        self.column.changed.connect(self._show_values)
        self._choose_input(group.get("column", ""))
        self.value.setEditText(group.get("value", ""))
        self._show_method(form)

    @staticmethod
    def _percent(default, minimum, maximum, saved):
        field = QSpinBox()
        field.setRange(minimum, maximum)
        field.setSuffix("%")
        field.setValue(default if saved is None else saved)
        return field

    def _show_method(self, form):
        mode = self.mode.currentData()
        for field in (self.tune, self.seed):
            form.setRowVisible(field, mode in {"random", "holdout"})
        form.setRowVisible(self.test, mode == "random")
        for field in (self.input, self.column, self.value):
            form.setRowVisible(field, mode == "holdout")
        form.setRowVisible(self.assignment_picker, mode == "saved")
        self.note.setText({
            "none": "Export the selected cohort without model assignments.",
            "random": "All visits and recordings from a participant stay together. Training gets the remaining participants.",
            "holdout": "For a scanner-site test, choose a field with one confirmed site per participant. The tuning percentage applies to the remaining cohort.",
            "saved": "Use the same participant assignments when exporting another set of measurements.",
        }[mode])

    def _choose_assignment_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Open participant assignments", self.assignment_file, "Participant assignments (*.tsv *.csv)"
        )
        if path:
            self.assignment_file = path
            self.assignment_sha256 = None
            self._show_assignment_file()

    def _show_assignment_file(self):
        name = Path(self.assignment_file).name if self.assignment_file else "Choose assignment file…"
        self.assignment_picker.setText(name)
        self.assignment_picker.setToolTip(self.assignment_file)

    def _choose_input(self, preferred=""):
        table = self.data.tables.get(self.input.currentText())
        fields = tuple(field for field in table.columns if field != "participant_id") if table else ()
        self.column.set_columns(fields, preferred=preferred)
        self._show_values()

    def _show_values(self):
        """List short code sets and accept typed values for wide-ranging fields."""
        self.value.clear()
        field = self.column.value
        table = self.data.tables.get(self.input.currentText())
        if not field or table is None:
            return
        values = set()
        for row in table.rows:
            if row["participant_id"] in self.ids and (value := row.get(field)) is not None:
                values.add(str(value).strip())
                if len(values) > 30:
                    return
        self.value.addItems(sorted(values - {""}))
        self.value.setCurrentIndex(-1)

    def accept(self):
        """Check feasibility with the selected cohort before applying the settings."""
        mode = self.mode.currentData()
        if mode == "none":
            self.settings = None
        else:
            settings = self._settings_for_method(mode)
            try:
                _, details = participant_split(self.data.tables, self.ids, settings)
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, "Check model split", str(exc))
                return
            if "assignment_sha256" in details:
                settings["assignment_sha256"] = details["assignment_sha256"]
            self.settings = settings
        super().accept()

    def _settings_for_method(self, mode):
        if mode == "saved":
            settings = {"assignment_file": self.assignment_file}
            if self.assignment_sha256:
                settings["assignment_sha256"] = self.assignment_sha256
            return settings
        settings = {"seed": self.seed.value(), "tune_percent": self.tune.value()}
        if mode == "holdout":
            settings["holdout"] = {
                "input": self.input.currentText(), "column": self.column.value,
                "value": self.value.currentText().strip(),
            }
        else:
            settings["test_percent"] = self.test.value()
        return settings
