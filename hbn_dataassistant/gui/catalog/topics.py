"""A compact, expandable tree for browsing HBN data families."""

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import QTreeWidget, QTreeWidgetItem

from .taxonomy import FAMILIES, TOPIC_ORDER


class TopicTree(QTreeWidget):
    """Display only the families and topics available in this view."""

    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAccessibleName("Browse data families")
        self.setHeaderHidden(True)
        self.setIndentation(13)
        self.setUniformRowHeights(True)
        self.currentItemChanged.connect(self._selection)

    def set_topics(self, topic_pairs):
        """Rebuild the tree without emitting intermediate selection changes."""
        available = set(topic_pairs)
        with QSignalBlocker(self):
            self.clear()
            all_items = self._item(self, "All resources", ())
            for family in FAMILIES:
                topics = {topic for group, topic in available if group == family}
                if not topics:
                    continue
                group = self._item(self, family, (family,))
                for name in sorted(topics, key=self._order):
                    self._item(group, name, (family, name))
            self.setCurrentItem(all_items)

    @staticmethod
    def _order(name):
        return (TOPIC_ORDER.index(name), name) if name in TOPIC_ORDER else (len(TOPIC_ORDER), name)

    @staticmethod
    def _item(parent, name, path):
        item = QTreeWidgetItem(parent, [name])
        item.setData(0, Qt.ItemDataRole.UserRole, path)
        item.setToolTip(0, name)
        return item

    def current_path(self):
        """Return the chosen family and optional topic."""
        item = self.currentItem()
        return tuple(item.data(0, Qt.ItemDataRole.UserRole)) if item is not None else ()

    def select_all(self):
        """Return to the All resources row."""
        self.setCurrentItem(self.topLevelItem(0))

    def _selection(self, current, previous):
        if current is not None and current.parent() is None:
            current.setExpanded(True)
        self.changed.emit()
