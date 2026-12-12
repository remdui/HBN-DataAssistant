"""Search and read the bundled HBN documentation inside the desktop app."""

from PySide6.QtCore import QSignalBlocker, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QPalette
from PySide6.QtWidgets import (
    QApplication, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QPushButton,
    QSplitter, QTextBrowser, QVBoxLayout, QWidget,
)

from ...core.guide.references import web_url
from ..catalog.fields import FieldsDialog
from ..catalog.presentation import resource_action
from ..widgets import label, wrapped
from .articles import resource_html, topic_html


class DocumentationPage(QWidget):
    """Help readers move between offline topics, resource references and the workspace."""

    navigate = Signal(str)
    catalog_requested = Signal(str)
    download_requested = Signal(str)

    def __init__(self, guide, field_resolver=None, *, browse=None):
        super().__init__()
        self.guide = guide
        self.field_resolver = field_resolver
        self.browse = browse
        self.current = ("topic", "start")
        self.references = ()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 22, 26, 18)
        layout.addWidget(label("Documentation", "heading"))
        layout.addWidget(wrapped("Study guides, release notes and sources for your research.", "muted"))
        self.search = QLineEdit()
        self.search.setAccessibleName("Search documentation")
        self.search.setPlaceholderText("Search guides, dataset names or papers")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._search)
        layout.addWidget(self.search)

        body = QSplitter()
        body.setChildrenCollapsible(False)
        body.setHandleWidth(12)
        self.contents = QListWidget()
        self.contents.setObjectName("guideContents")
        self.contents.setAccessibleName("Documentation results")
        self.contents.setWordWrap(True)
        self.contents.setMinimumWidth(204)
        self.contents.currentItemChanged.connect(self._select)
        body.addWidget(self.contents)
        self.article = QTextBrowser()
        self.article.setAccessibleName("Documentation article")
        self.article.setOpenLinks(False)
        self.article.setOpenExternalLinks(False)
        self.article.document().setDocumentMargin(24)
        self.article.anchorClicked.connect(self._open_link)
        self.article.highlighted.connect(self._highlight_link)
        body.addWidget(self.article)
        body.setStretchFactor(1, 1)
        body.setSizes([242, 790])
        layout.addWidget(body, 1)

        actions = QHBoxLayout()
        self.show_catalog = QPushButton("View in Catalog")
        self.show_catalog.clicked.connect(lambda: self.catalog_requested.emit(self.current[1]))
        actions.addWidget(self.show_catalog)
        self.fields = QPushButton("Browse fields")
        self.fields.clicked.connect(self._browse_fields)
        actions.addWidget(self.fields)
        self.copy = QPushButton("Copy citations")
        self.copy.clicked.connect(self._copy_citations)
        actions.addWidget(self.copy)
        self.status = label("", "muted")
        actions.addWidget(self.status, 1)
        self.download = QPushButton()
        self.download.setObjectName("primary")
        self.download.clicked.connect(lambda: self.download_requested.emit(self.current[1]))
        actions.addWidget(self.download)
        layout.addLayout(actions)
        self._search()

    def set_guide(self, guide):
        """Keep documentation in sync with the active catalog."""
        self.guide = guide
        if self.current[0] == "resource" and self.current[1] not in self.guide.records:
            self.current = ("topic", "start")
        self._search(keep_page=True)

    def open_topic(self, key):
        """Open an article directly from a workflow or another guide."""
        self._open(("topic", key))

    def open_resource(self, key):
        """Open the research notes for a catalog entry."""
        self._open(("resource", key))

    def _open(self, selection):
        self.current = selection
        with QSignalBlocker(self.search):
            self.search.clear()
        self._search(keep_page=True)

    def _search(self, _text=None, *, keep_page=False):
        """List matches while preserving an active article whenever it still matches."""
        query = self.search.text().strip()
        topics = list(self.guide.pages(query))
        choices = [("topic", row["id"], row["title"]) for row in topics]
        if query:
            choices.extend(("resource", row["id"], row["name"])
                           for row in (self.browse or self.guide.catalog.search)(query))
        if keep_page and self.current[0] == "resource" and not any(
            (kind, key) == self.current for kind, key, _title in choices
        ):
            key = self.current[1]
            choices = [("resource", key, self.guide.records[key]["name"]), *choices]
        with QSignalBlocker(self.contents):
            self.contents.clear()
            for index, (kind, key, title) in enumerate(choices):
                item = QListWidgetItem(title)
                item.setData(Qt.ItemDataRole.UserRole, (kind, key))
                self.contents.addItem(item)
                if (kind, key) == self.current:
                    self.contents.setCurrentRow(index)
            if self.contents.currentRow() < 0 and choices:
                self.contents.setCurrentRow(0)
        self._select(self.contents.currentItem())

    def _select(self, item, _previous=None):
        """Render a matching topic or one resource without fetching external content."""
        self.status.clear()
        self.references = ()
        resource = False
        action = ""
        fields = ()
        if item is None:
            self.current = ("topic", "start")
            html = "<h1>No matches</h1><p>Try a measurement, assessment name or paper author.</p>"
        else:
            self.current = item.data(Qt.ItemDataRole.UserRole)
            kind, key = self.current
            resource = kind == "resource"
            if resource:
                profile = self.guide.for_resource(key)
                self.references = profile.references
                action = resource_action(profile.record)
                fields = self.field_resolver(key) if self.field_resolver else ()
                html = resource_html(self.guide, profile)
            else:
                topic = self.guide.topics[key]
                if topic.get("show_library"):
                    self.references = self.guide.library()
                html = topic_html(self.guide, topic)
        self.show_catalog.setVisible(resource)
        self.fields.setVisible(bool(fields))
        self.copy.setVisible(bool(self.references))
        self.download.setVisible(bool(action))
        self.download.setText(action)
        self._display(html)

    def _display(self, html):
        """Use the current application palette for the offline article."""
        palette = self.palette()
        text = palette.color(QPalette.ColorRole.Text).name()
        accent = palette.color(QPalette.ColorRole.Link).name()
        panel = palette.color(QPalette.ColorRole.AlternateBase).name()
        self.article.document().setDefaultStyleSheet(
            f"body {{ color: {text}; font-size: 15px; }} "
            f"a {{ color: {accent}; }} .workflow td {{ background-color: {panel}; }} "
            "h1 { font-size: 27px; } h2 { font-size: 18px; margin-top: 20px; } "
            "p { margin-bottom: 12px; } li { margin-bottom: 7px; } "
            ".intro { font-size: 16px; }"
        )
        self.article.setHtml(html)
        self.article.verticalScrollBar().setValue(0)

    def _copy_citations(self):
        """Copy DOI links and citation text as plain text."""
        QApplication.clipboard().setText("\n\n".join(ref.plain_text() for ref in self.references))
        self.status.setText("Citations copied.")

    def _browse_fields(self):
        """Use the same field browser as Catalog for the current resource."""
        key = self.current[1]
        FieldsDialog(self.guide.records[key], self.field_resolver(key), self).exec()

    def _open_link(self, url):
        """Route local links within the app and open cited sources only on request."""
        scheme = url.scheme()
        key = url.path()
        if scheme == "hbn-topic" and key in self.guide.topics:
            self.open_topic(key)
        elif scheme == "hbn-resource" and key in self.guide.records:
            self.open_resource(key)
        elif scheme == "hbn-nav":
            self.navigate.emit(key)
        elif web_url(url.toString()):
            QDesktopServices.openUrl(url)

    def _highlight_link(self, url):
        """Make destination URLs inspectable without opening a browser."""
        self.article.setToolTip(url.toString() if url.scheme() in {"http", "https"} else "")
