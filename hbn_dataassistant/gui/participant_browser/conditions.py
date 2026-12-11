"""Build one condition on a loaded HBN field."""

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLineEdit,
    QMessageBox,
    QPushButton,
)

from ...participant_archive.field_tables import PUBLIC_SOURCE_PREFIX
from ...research import Filter
from ...research.tables import read_columns
from ..condition_labels import add_comparisons
from ..dataset_builder.columns import ColumnField
from ..widgets import wrapped
from ..workers import OperationWorker


class ConditionDialog(QDialog):
    """Offer the same comparisons for every available field."""

    def __init__(self, field_tables, inputs, parent, *, study, rule=None):
        super().__init__(parent)
        self.fields = field_tables
        self.study = study
        self.derived_fields = {}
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
        self.value = QLineEdit()
        self.status = wrapped("", "muted")
        self.load_fields = QPushButton("Load fields from HBN")
        self.load_fields.clicked.connect(self._download)
        layout.addRow("HBN table", self.source)
        layout.addRow(self.status)
        layout.addRow(self.load_fields)
        layout.addRow("Field", self.column)
        layout.addRow("Comparison", self.operator)
        layout.addRow("Value", self.value)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Use filter")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addRow(self.buttons)
        self.source.currentIndexChanged.connect(self._columns)
        self.column.changed.connect(self._enable_filter)
        self.operator.currentIndexChanged.connect(self._comparison)
        if rule is not None:
            for index in range(self.source.count()):
                if self._source_key(self.source.itemData(index)) == rule.source:
                    self.source.setCurrentIndex(index)
                    break
            self.operator.setCurrentIndex(self.operator.findData(rule.operator))
            self.value.setText(str(rule.value))
        self._columns()
        if rule is not None and self._source_key(self.source.currentData()) == rule.source:
            self.column.select(rule.column)

    @staticmethod
    def _source_key(source):
        return source if isinstance(source, str) else getattr(source, "name", "")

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
                fields = self.derived_fields.get(source.name, ())
                if not fields:
                    message = "Read the columns from the HBN measurements already on disk."
            elif source is not None:
                fields = tuple(
                    "participant_id" if field == source.id_column else field
                    for field in read_columns(source.path)
                )
        except (OSError, ValueError) as exc:
            message = str(exc)
        self.column.set_columns(fields)
        self.status.setText(message)
        self.status.setVisible(bool(message))
        derived = source is not None and not public and source.kind != "table"
        self.load_fields.setText("Load table from HBN" if public else "Read local HBN fields")
        self.load_fields.setVisible(self.needs_values or (derived and not fields))
        self._enable_filter()

    def _download(self):
        source = self.source.currentData()
        if source is None or self.worker:
            return
        self.worker = OperationWorker(lambda progress, cancelled: self._read_fields(source, progress, cancelled))
        self.status.setText("Reading HBN fields…")
        self.setEnabled(False)
        self.worker.completed.connect(self._fields_read)
        self.worker.failed.connect(self._failed)
        self.worker.finished.connect(self._loaded)
        self.worker.start()

    def _read_fields(self, source, progress, cancelled):
        if isinstance(source, str):
            self.fields.download(source.removeprefix(PUBLIC_SOURCE_PREFIX))
            return None
        prepared = self.study.prepare(names=[source.name], progress=progress, cancelled=cancelled)
        return source.name, prepared.tables[source.name].columns

    def _fields_read(self, result):
        if result is not None:
            self.derived_fields[result[0]] = result[1]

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
        uses_value = self.operator.currentData() not in {"present", "missing"}
        self.value.setEnabled(uses_value)
        if not uses_value:
            self.value.clear()

    def _enable_filter(self):
        enabled = bool(self.column.value) and not self.needs_values
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(enabled)

    def accept(self):
        """Check the selected field and comparison before applying the filter."""
        if not self.column.value or self.needs_values:
            return
        try:
            self.rule = Filter(
                self._source_key(self.source.currentData()),
                self.column.value,
                self.operator.currentData(),
                self.value.text(),
            )
        except ValueError as exc:
            QMessageBox.warning(self, "Cannot use filter", str(exc))
            return
        super().accept()
