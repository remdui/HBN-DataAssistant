"""Optional headless Qt smoke test. Run with QT_QPA_PLATFORM=offscreen on CI."""
import importlib.util
import os
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(importlib.util.find_spec("PySide6") is not None, "Optional PySide6 dependency not installed")
class GuiSmokeTest(unittest.TestCase):
    def test_window_and_filters(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from hbn_dataassistant.api import Application, Input, SettingsStore
        from hbn_dataassistant.gui.dataset_builder.data import DownloadDialog
        from hbn_dataassistant.gui.window import MainWindow
        from hbn_dataassistant.gui.theme import apply_theme
        from hbn_dataassistant.participants import distribution
        qt = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            application = Application(SettingsStore(Path(folder) / "settings.json"), catalog_dir=ROOT / "hbn_dataassistant" / "resources")
            apply_theme(qt, "light")
            with patch.object(distribution, 'BUNDLED_INDEX', Path(folder) / 'no-bundle'):
                window = MainWindow(application)
            window.show()
            qt.processEvents()
            self.assertEqual(window.stack.count(), 4)
            self.assertEqual(window.catalog_page.resources.model.rowCount(), 452)
            window.catalog_page.search.setText("metadata_r11_1")
            qt.processEvents()
            self.assertEqual(window.catalog_page.resources.model.rowCount(), 1)
            window.catalog_page.reset_filters()
            self.assertEqual(window.catalog_page.resources.model.rowCount(), 452)
            window.nav_group.button(1).click()
            self.assertEqual(window.stack.currentIndex(), 1)
            self.assertIn("No participant index", window.participants_page.status.text())
            window.nav_group.button(2).click()
            self.assertEqual(window.stack.currentIndex(), 2)
            self.assertEqual(window.research_page.tabs.count(), 3)
            path = Path(folder) / "synthetic.csv"
            path.write_text("ID,Age\nNDARAA123ABC,10\n", encoding="utf-8")
            data = application.study.prepare(
                inputs=[Input("demographics", "loris", str(path), "table", "synthetic", "ID")]
            )
            window.research_page.prepared(data)
            self.assertEqual(window.research_page.selected.participant_ids, ("NDARAA123ABC",))
            self.assertTrue(window.research_page.exports.button.isEnabled())
            window.research_page.filters.mark_dirty()
            self.assertFalse(window.research_page.exports.button.isEnabled())
            downloads = DownloadDialog(application, window)
            downloads.source.setCurrentIndex(downloads.source.findData("metadata_r11_1"))
            self.assertFalse(downloads.cohort.isEnabled())
            downloads.source.setCurrentIndex(downloads.source.findData("eeg_bids_r1"))
            self.assertTrue(downloads.cohort.isEnabled())
            window.nav_group.button(3).click()
            self.assertEqual(window.stack.currentIndex(), 3)
            apply_theme(qt, "dark")
            qt.processEvents()
            window.close()
