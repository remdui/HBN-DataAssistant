"""Shared input control for observed codes and free-form filter values."""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QComboBox, QLineEdit, QSizePolicy, QStackedWidget


class FilterValue(QStackedWidget):
    """Offer a list when the source has codes and an editor for other comparisons."""

    changed = Signal()

    def __init__(self):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.profile = None
        self.editor = QLineEdit()
        self.editor.setPlaceholderText("Enter a value")
        self.editor.setAccessibleName("Comparison value")
        self.options = QComboBox()
        self.options.setAccessibleName("Observed values")
        self.addWidget(self.editor)
        self.addWidget(self.options)
        self.editor.textChanged.connect(self.changed)
        self.options.currentIndexChanged.connect(self.changed)

    def configure(self, profile, operator, *, keep_value=False):
        """Refresh the editor when the field or comparison changes."""
        previous = self.text() if keep_value else ""
        self.profile = profile
        choices = profile.choices if profile and operator in {"=", "!="} else ()
        if choices:
            self.options.blockSignals(True)
            self.options.clear()
            self.options.addItem("Choose a value…", "")
            for value in choices:
                label = f"{profile.labels[value]} ({value})" if value in profile.labels else value
                self.options.addItem(label, value)
            self.options.blockSignals(False)
        placeholder = {"date": "YYYY-MM-DD", "number": "Enter a number"}
        kind = profile.kind if profile else None
        self.editor.setPlaceholderText(placeholder.get(kind, "Enter a value"))
        widget = self.options if choices else self.editor
        self.setCurrentWidget(widget)
        self.setFocusProxy(widget)
        takes_value = operator not in {"present", "missing"}
        self.setEnabled(takes_value)
        self.setText(previous if takes_value else "")
        self.changed.emit()

    def text(self):
        """Return the raw source code, independent of the displayed label."""
        return (self.options.currentData() or "") if self.currentWidget() is self.options else self.editor.text()

    def setText(self, value):
        """Restore a raw value from a saved or edited condition."""
        if self.currentWidget() is self.options:
            self.options.setCurrentIndex(max(0, self.options.findData(value)))
        else:
            self.editor.setText(value)

    def clear(self):
        self.setText("")

    def validated(self, operator):
        """Validate the value against the selected field profile."""
        value = self.text()
        if self.profile:
            self.profile.validate(operator, value)
        return value
