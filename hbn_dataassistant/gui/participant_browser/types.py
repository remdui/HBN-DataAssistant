"""A checkable measurement picker shared by cohort controls."""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QMenu, QToolButton

from ..catalog.presentation import human_label, type_label


class MeasurementPicker(QToolButton):
    """Select multiple required measurements without typing catalog IDs."""

    changed = Signal()

    def __init__(self, data_types):
        super().__init__()
        self.setAccessibleName("Required measurements")
        self.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.setMenu(QMenu(self))
        self._options = {}
        self.set_types(data_types)

    def set_types(self, data_types):
        """Rebuild the menu and retain choices still present in the catalog."""
        previous = set(self.selected())
        self.menu().clear()
        self._options.clear()
        labels = {"MRI": "MRI", "EEG": "EEG", "phenotype": "Clinical"}
        for row in sorted(data_types, key=lambda row: (row["modality"], type_label(row["id"]))):
            modality = labels.get(row["modality"], human_label(row["modality"]))
            action = self.menu().addAction(f"{modality} · {type_label(row['id'])}")
            action.setCheckable(True)
            action.setChecked(row["id"] in previous)
            action.toggled.connect(self._selection_changed)
            self._options[row["id"]] = action
        self._selection_changed()

    def selected(self):
        """Return the catalog IDs that all participants must match."""
        return [key for key, action in self._options.items() if action.isChecked()]

    def _selection_changed(self):
        """Summarize the choices on the field and list them in its tooltip."""
        selected = self.selected()
        self.setText(f"{len(selected)} required" if selected else "Any measurement")
        self.setToolTip(", ".join(map(type_label, selected)) or "Choose required measurements")
        self.changed.emit()
