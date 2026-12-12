"""A compact, expandable tree for browsing HBN data families."""

from PySide6.QtCore import QRect, QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import QTreeWidget, QTreeWidgetItem, QTreeWidgetItemIterator

from .taxonomy import FAMILIES, TOPIC_ORDER


class TopicTree(QTreeWidget):
    """Display only the families and topics available in this view."""

    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAccessibleName("Browse data families")
        self.setHeaderHidden(True)
        self.setIndentation(13)
        self.setWordWrap(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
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
            self._fit_labels()

    def resizeEvent(self, event):
        """Keep long domain names visible as the sidebar changes width."""
        super().resizeEvent(event)
        self._fit_labels()

    def _fit_labels(self):
        """Give wrapped rows enough height to show the full HBN label."""
        metrics = self.fontMetrics()
        rows = QTreeWidgetItemIterator(self)
        flag = Qt.TextFlag.TextWordWrap.value
        while (item := rows.value()) is not None:
            levels = 2 if item.parent() else 1
            width = max(1, self.viewport().width() - levels * self.indentation() - 24)
            bounds = metrics.boundingRect(QRect(0, 0, width, 0), flag, item.text(0))
            size = bounds.size()
            size.setWidth(0)
            size.setHeight(bounds.height() + 7)
            if item.sizeHint(0) != size:
                item.setSizeHint(0, size)
            rows += 1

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

    def select_topic(self, path):
        """Expand and select a known family and topic."""
        rows = QTreeWidgetItemIterator(self)
        while (item := rows.value()) is not None:
            if tuple(item.data(0, Qt.ItemDataRole.UserRole)) == tuple(path):
                if parent := item.parent():
                    parent.setExpanded(True)
                self.setCurrentItem(item)
                self.scrollToItem(item)
                return
            rows += 1

    def _selection(self, current, previous):
        if current is not None and current.parent() is None:
            current.setExpanded(True)
        self.changed.emit()
