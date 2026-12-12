"""Choose cohort requirements from grouped HBN measurements."""

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QHeaderView,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from ..catalog.presentation import human_label, type_label
from ..catalog.taxonomy import FAMILIES
from ..widgets import wrapped

MODALITY_NAMES = {
    "MRI": "MRI",
    "EEG": "EEG",
    "eye_tracking": "Eye tracking",
    "phenotype": "Phenotypic assessments",
    "metadata": "Participant metadata",
    "actigraphy": "Actigraphy",
    "behavior_monitoring": "Behavioral monitoring",
    "biological": "Biological samples",
}


def _measurement_group(row):
    """Use HBN's data families and separate recordings from derived measures."""
    modality = row["modality"]
    if modality == "MRI":
        return "MRI", "Scans" if row["stage"] == "raw" else "Derived measurements"
    if modality in {"EEG", "eye_tracking"}:
        return "EEG and eye tracking", (
            "Recordings"
            if row["stage"] in {"raw", "curated_raw", "downsampled", "converted"}
            else "Events and derived measurements"
        )
    if modality == "phenotype":
        return "Phenotypic assessments", ""
    if modality in {"actigraphy", "behavior_monitoring"}:
        return "Behavioral monitoring", ""
    if modality == "biological":
        return "Biological samples", ""
    return "Study resources", human_label(modality)


class MeasurementDialog(QDialog):
    """Keep checked measurements while searching and switching groups."""

    def __init__(self, data_types, selected, parent=None, *, modalities=None,
                 coverage=None, include_reported=True):
        super().__init__(parent)
        self.setWindowTitle("Choose required measurements")
        self.resize(620, 560)
        self.data_types = sorted(data_types, key=lambda row: type_label(row["id"]))
        self.selected = set(selected)
        self.modalities = None if modalities is None else set(modalities)
        self.coverage = coverage
        self.modality_choices = {row["modality"] for row in self.data_types} & MODALITY_NAMES.keys()
        layout = QVBoxLayout(self)
        prompt = (
            "Require a data group or a specific measurement."
            if self.modalities is not None
            else "Participants must have every measurement you choose."
        )
        layout.addWidget(wrapped(prompt))
        self.search = QLineEdit()
        self.search.setAccessibleName("Search measurements")
        self.search.setPlaceholderText("Search by measurement name")
        layout.addWidget(self.search)
        self.reported = QCheckBox("Include availability reported by HBN")
        self.reported.setChecked(include_reported)
        self.reported.setVisible(coverage is not None)
        self.reported.setToolTip("HBN’s metadata can report an acquisition before an individual file is verified.")
        layout.addWidget(self.reported)
        self.tree = QTreeWidget()
        if coverage is None:
            self.tree.setHeaderHidden(True)
        else:
            self.tree.setHeaderLabels(("Measurement", "Participants with evidence"))
            self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
            self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.setAccessibleName("Measurement groups")
        layout.addWidget(self.tree, 1)
        footer = QHBoxLayout()
        self.count = wrapped("", "muted")
        footer.addWidget(self.count, 1)
        clear = QPushButton("Clear requirements")
        clear.clicked.connect(self._clear)
        footer.addWidget(clear)
        layout.addLayout(footer)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        confirm = buttons.button(QDialogButtonBox.StandardButton.Ok)
        confirm.setText("Use requirements")
        confirm.setObjectName("primary")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.search.textChanged.connect(self._populate)
        self.reported.toggled.connect(self._populate)
        self.tree.itemChanged.connect(self._check)
        self._populate()

    def _populate(self):
        """Show matching measurements without losing hidden selections."""
        terms = self.search.text().casefold().split()
        groups = {}
        for row in self.data_types:
            family, topic = _measurement_group(row)
            text = " ".join((type_label(row["id"]), row["id"], family, topic)).casefold()
            if all(word in text for word in terms):
                groups.setdefault(family, {}).setdefault(topic, []).append(row)
        with QSignalBlocker(self.tree):
            self.tree.clear()
            if self.modalities is not None:
                root = QTreeWidgetItem(self.tree, ["Any data in a group"])
                root.setExpanded(True)
                for key in sorted(self.modality_choices, key=MODALITY_NAMES.get):
                    name = MODALITY_NAMES[key]
                    if all(word in ("any " + name).casefold() for word in terms):
                        self._add_option(root, key, name, self.modalities, Qt.ItemDataRole.UserRole + 1)
                root.setHidden(root.childCount() == 0)
            for family in FAMILIES:
                if family not in groups:
                    continue
                group = QTreeWidgetItem(self.tree, [family])
                for topic, rows in sorted(
                    groups[family].items(),
                    key=lambda entry: (entry[0] not in {"Scans", "Recordings"}, entry[0]),
                ):
                    branch = QTreeWidgetItem(group, [topic]) if topic else group
                    for row in rows:
                        self._add_measurement(branch, row["id"])
            if terms:
                self.tree.expandAll()
        self._show_count()

    def _add_measurement(self, branch, key):
        item = self._add_option(branch, key, type_label(key), self.selected, Qt.ItemDataRole.UserRole)
        if self.coverage is not None:
            evidence = self.coverage.get(key, {})
            observed = evidence.get("observed", 0)
            reported = evidence.get("reported_only", 0)
            if self.reported.isChecked():
                parts = ([f"{observed:,} observed"] if observed else [])
                if reported:
                    parts.append(f"{reported:,} reported")
                detail = " · ".join(parts) or "No indexed evidence"
            else:
                detail = f"{observed:,} observed" if observed else "Reports only" if reported else "No indexed evidence"
            item.setText(1, detail)
            item.setToolTip(1, "Counts are for this measurement across the archive. Your other filters may narrow the result.")

    @staticmethod
    def _add_option(branch, key, name, checked, role):
        item = QTreeWidgetItem(branch, [name])
        item.setData(0, role, key)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(
            0, Qt.CheckState.Checked if key in checked else Qt.CheckState.Unchecked
        )
        return item

    def _check(self, item, column):
        key = item.data(0, Qt.ItemDataRole.UserRole)
        choices = self.selected
        if modality := item.data(0, Qt.ItemDataRole.UserRole + 1):
            key, choices = modality, self.modalities
        if key and item.checkState(0) == Qt.CheckState.Checked:
            choices.add(key)
        elif key:
            choices.discard(key)
        self._show_count()

    def _clear(self):
        self.selected.clear()
        if self.modalities is not None:
            self.modalities.clear()
        self._populate()

    def _show_count(self):
        names = sorted([*map(type_label, self.selected), *map(MODALITY_NAMES.get, self.modalities or ())])
        short = ", ".join(names[:2])
        more = f" and {len(names) - 2} more" if len(names) > 2 else ""
        self.count.setText(f"{short}{more}" if names else "No requirements selected")
        self.count.setToolTip(", ".join(names))


class MeasurementPicker(QPushButton):
    """Keep the cohort form short and show the group browser on request."""

    changed = Signal()

    def __init__(self, data_types):
        super().__init__()
        self.setAccessibleName("Required measurements")
        self._selected = set()
        self.set_types(data_types)
        self.clicked.connect(self._choose)

    def set_types(self, data_types):
        """Retain requirements still defined after a catalog update."""
        self.data_types = tuple(data_types)
        self._selected.intersection_update(row["id"] for row in self.data_types)
        self._update()

    def selected(self):
        """Return the catalog IDs that all participants must match."""
        return sorted(self._selected)

    def _choose(self):
        dialog = MeasurementDialog(self.data_types, self._selected, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._selected = dialog.selected
            self._update()

    def _update(self):
        self.setText(
            f"{len(self._selected)} required…" if self._selected else "Choose measurements…"
        )
        self.changed.emit()
