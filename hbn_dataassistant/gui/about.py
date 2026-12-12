"""Show the installed software version, license and data credits."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QTabWidget, QTextBrowser, QVBoxLayout

from .. import __version__
from ..project_info import APP_NAME, ARCHIVE_NOTICE, AUTHOR, LICENSE_NAME, project_notice
from .widgets import label, wrapped


class AboutDialog(QDialog):
    """Keep author, licensing and citation information available offline."""

    def __init__(self, catalog_version, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"About {APP_NAME}")
        self.resize(680, 520)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 16)
        layout.addWidget(label(APP_NAME, "heading"))
        layout.addWidget(wrapped("Build research datasets from the Healthy Brain Network."))

        license_text = project_notice("LICENSE")
        credit = next(
            (line.replace("Copyright (c)", "©", 1) for line in license_text.splitlines()
             if line.startswith("Copyright (c) ")),
            f"Created by {AUTHOR}",
        )
        for text in (
            f"Software version {__version__}  ·  Catalog {catalog_version}",
            f"{credit}  ·  {LICENSE_NAME}",
        ):
            line = label(text, "muted")
            line.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            layout.addWidget(line)

        self.tabs = QTabWidget()
        self.credits = self._credits_panel()
        self.tabs.addTab(self.credits, "Data and credits")
        self.license = self._license_panel(license_text)
        self.tabs.addTab(self.license, "Software license")
        layout.addWidget(self.tabs, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        buttons.button(QDialogButtonBox.StandardButton.Close).setFocus()

    @staticmethod
    def _credits_panel():
        panel = QTextBrowser()
        panel.setAccessibleName("Data rights and project acknowledgments")
        panel.setOpenExternalLinks(True)
        panel.document().setDocumentMargin(14)
        # Resolve offline notice links even when launched outside the checkout.
        document = project_notice("NOTICE.md")
        if document:
            _, section, details = document.partition("\n## ")
            body = (section + details if section else document).lstrip()
            archive = project_notice(ARCHIVE_NOTICE)
            if archive:
                body = body.replace(
                    f"[attribution and source notices]({ARCHIVE_NOTICE})",
                    "attribution and source notices below",
                )
                archive_heading, _, archive_body = archive.partition("\n")
                body = f"{body}\n\n#{archive_heading}\n{archive_body}"
            panel.setMarkdown(body)
        else:
            panel.setPlainText("See Documentation for HBN source terms and dataset citations.")
        return panel

    @staticmethod
    def _license_panel(text):
        panel = QTextBrowser()
        panel.setAccessibleName("Complete MIT software license")
        panel.setOpenExternalLinks(True)
        panel.document().setDocumentMargin(14)
        if text:
            paragraphs = (" ".join(part.splitlines()) for part in text.strip().split("\n\n"))
            panel.setPlainText("\n\n".join(paragraphs))
        else:
            panel.setMarkdown("[Read the MIT License](https://opensource.org/license/mit).")
        return panel
