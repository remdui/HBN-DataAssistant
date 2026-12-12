"""Build one condition on a loaded HBN field."""

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QMessageBox,
    QPushButton,
)

from ...participant_archive.field_tables import PUBLIC_SOURCE_PREFIX
from ...research import Filter
from ...research.field_values import profile_field
from ...research.tables import read_input_columns
from ..condition_labels import add_comparisons
from ..filter_value import FilterValue
from ..dataset_builder.columns import ColumnField
from ..widgets import wrapped
from ..workers import OperationWorker


class ConditionDialog(QDialog):
    """Offer the same comparisons for every available field."""

    def __init__(self, field_tables, inputs, parent, *, study, rule=None, initial=None):
        super().__init__(parent)
        self.fields = field_tables
        self.study = study
        self.loaded_tables = {}
        self.download_error = ""
        self.worker = None
        self.rule = None
        self.needs_values = False
        self.setWindowTitle("Participant field filter")
        self.resize(690, 300)
        layout = QFormLayout(self)
        self.source = QComboBox()
        for item in inputs:
            self.source.addItem(item.name, item)
        for record in field_tables.records():
            self.source.addItem(record["name"], PUBLIC_SOURCE_PREFIX + record["id"])
        self.column = ColumnField("Choose field…")
        self.operator = QComboBox()
        add_comparisons(self.operator)
        self.value = FilterValue()
        self.profile_hint = wrapped("", "muted")
        self.status = wrapped("", "muted")
        self.load_fields = QPushButton("Load fields from HBN")
        self.load_fields.clicked.connect(self._download)
        layout.addRow("HBN table", self.source)
        layout.addRow(self.status)
        layout.addRow(self.load_fields)
        layout.addRow("Field", self.column)
        layout.addRow("Comparison", self.operator)
        layout.addRow("Value", self.value)
        layout.addRow(self.profile_hint)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Use filter")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addRow(self.buttons)
        self.source.currentIndexChanged.connect(self._source_changed)
        self.column.changed.connect(self._field_changed)
        self.value.changed.connect(self._guidance)
        self.operator.currentIndexChanged.connect(self._comparison)
        selected = (rule.source, rule.column) if rule is not None else initial
        if selected:
            for index in range(self.source.count()):
                if self._source_key(self.source.itemData(index)) == selected[0]:
                    self.source.setCurrentIndex(index)
                    break
        if rule is not None:
            self.operator.setCurrentIndex(self.operator.findData(rule.operator))
        self._columns()
        if selected and self._source_key(self.source.currentData()) == selected[0]:
            self.column.select(selected[1])
            if rule is not None:
                self.value.setText(str(rule.value))

    @staticmethod
    def _source_key(source):
        return source if isinstance(source, str) else getattr(source, "name", "")

    def _source_changed(self):
        self.value.clear()
        self._columns()

    def _columns(self):
        source = self.source.currentData()
        fields = ()
        message = ""
        public = isinstance(source, str)
        self.needs_values = False
        try:
            if public:
                record_id = source.removeprefix(PUBLIC_SOURCE_PREFIX)
                self.needs_values = not self.fields.has_values(record_id)
                fields = self.fields.fields(record_id)
                if self.needs_values:
                    message = "Load the public table once to apply this filter offline."
            elif source is not None and source.kind != "table":
                table = self.loaded_tables.get(source.name)
                fields = table.columns if table else ()
                if not fields:
                    message = "Read the columns from the HBN measurements already on disk."
            elif source is not None:
                fields = tuple(
                    "participant_id" if field == source.id_column else field
                    for field in read_input_columns(source)
                )
        except (OSError, ValueError) as exc:
            message = str(exc)
        self.status.setText(message)
        self.status.setVisible(bool(message))
        derived = source is not None and not public and source.kind != "table"
        self.load_fields.setText("Load table from HBN" if public else "Read local HBN fields")
        self.load_fields.setVisible(self.needs_values or (derived and not fields))
        self.column.set_columns(fields)
        self._refresh_profile()
        self._ensure_profile()
        self._enable_filter()

    def _download(self, *, fetch=True):
        source = self.source.currentData()
        if source is None or self.worker:
            return
        self.worker = OperationWorker(
            lambda progress, cancelled: self._read_fields(source, fetch, progress, cancelled)
        )
        self.status.setText("Reading HBN fields…")
        self.status.show()
        self.setEnabled(False)
        self.worker.completed.connect(self._fields_read)
        self.worker.failed.connect(self._failed)
        self.worker.finished.connect(self._loaded)
        self.worker.start()

    def _read_fields(self, source, fetch, progress, cancelled):
        if isinstance(source, str):
            rid = source.removeprefix(PUBLIC_SOURCE_PREFIX)
            if fetch and not self.fields.has_values(rid):
                self.fields.download(rid)
            return source, self.fields.read(rid)
        prepared = self.study.prepare(names=[source.name], progress=progress, cancelled=cancelled)
        return source.name, prepared.tables[source.name]

    def _fields_read(self, result):
        if result is not None:
            self.loaded_tables[result[0]] = result[1]

    def _failed(self, message):
        self.download_error = message

    def _loaded(self):
        worker, self.worker = self.worker, None
        worker.deleteLater()
        self.setEnabled(True)
        self._columns()
        if message := self.download_error:
            self.status.setText(message)
            self.status.show()
            self.download_error = ""

    def done(self, result):
        """Keep the dialog alive until its table reader has finished."""
        if self.worker is None:
            super().done(result)

    def _comparison(self):
        self.value.configure(self.value.profile, self.operator.currentData(), keep_value=True)

    def _field_changed(self):
        self.value.clear()
        self._refresh_profile()
        self._ensure_profile()
        self._enable_filter()

    def _ensure_profile(self):
        key = self._source_key(self.source.currentData())
        if (
            self.column.value and not self.needs_values
            and not self.download_error and key not in self.loaded_tables
        ):
            self._download(fetch=False)

    def _refresh_profile(self):
        source = self.source.currentData()
        table = self.loaded_tables.get(self._source_key(source))
        field = self.column.value
        profile = None
        if table and field in table.columns:
            rid = (
                source.removeprefix(PUBLIC_SOURCE_PREFIX) if isinstance(source, str)
                else source.record_id
            )
            profile = profile_field(table, field, rid)
        self.value.configure(profile, self.operator.currentData(), keep_value=True)
        self._guidance()

    def _guidance(self):
        profile = self.value.profile
        self.profile_hint.setVisible(bool(profile))
        if profile:
            self.profile_hint.setText(profile.guidance(self.operator.currentData(), self.value.text()))

    def _enable_filter(self):
        enabled = bool(self.column.value and self.value.profile) and not self.needs_values
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(enabled)

    def accept(self):
        """Check the selected field and comparison before applying the filter."""
        if not self.column.value or self.needs_values or not self.value.profile:
            return
        try:
            self.rule = Filter(
                self._source_key(self.source.currentData()),
                self.column.value,
                self.operator.currentData(),
                self.value.validated(self.operator.currentData()),
            )
        except ValueError as exc:
            QMessageBox.warning(self, "Cannot use filter", str(exc))
            return
        super().accept()
