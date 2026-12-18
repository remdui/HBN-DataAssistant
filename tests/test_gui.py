"""Optional headless Qt smoke test. Run with QT_QPA_PLATFORM=offscreen on CI."""
import importlib.util
import os
import tempfile
import unittest
from threading import Event
from time import monotonic, sleep
from unittest.mock import Mock, patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(importlib.util.find_spec("PySide6") is not None, "Optional PySide6 dependency not installed")
class GuiSmokeTest(unittest.TestCase):
    def test_download_paths_overlap_after_normalization(self):
        from hbn_dataassistant.gui.download_manager.queue import overlaps

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            target = root / "download"
            self.assertTrue(overlaps(root / "sub" / ".." / "download", target))
            self.assertTrue(overlaps(target / "file.csv", target))
            self.assertFalse(overlaps(root / "other", target))

    def test_saving_display_settings_keeps_the_study_selection(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from hbn_dataassistant.api import Application, Input
        from hbn_dataassistant.gui.window import MainWindow
        from hbn_dataassistant.participants import Cohort

        qt = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            app = Application(runtime_dir=root / "state", data_dir=root / "data")
            app.nitrc._store_factory = lambda: None
            source = root / "assessment.csv"
            source.write_text("ID,Score\nNDARAA123ABC,10\nNDARBB456DEF,20\n", encoding="utf-8")
            app.workspace.register(Input("assessment", "loris", str(source), "table", "test", "ID"))
            window = MainWindow(app)
            cohort = Cohort(app.archive.index, ("NDARAA123ABC",), {}, {})
            research = window.research_page
            research.set_cohort(cohort)
            research.prepared(app.study.prepare())
            expected = research.selected
            window.settings_page.theme.setCurrentIndex(window.settings_page.theme.findData("dark"))
            window.settings_page.show_nitrc.setChecked(False)
            window.settings_page._save()
            self.assertEqual(app.settings.theme, "dark")
            self.assertFalse(app.settings.show_unavailable_nitrc)
            self.assertIs(research.data_page.cohort, cohort)
            self.assertIs(research.selected, expected)
            self.assertEqual(research.selected.participant_ids, ("NDARAA123ABC",))
            qt.processEvents()
            if window.provider_access.worker is not None:
                window.provider_access.worker.wait()
                qt.processEvents()
            window.close()

    def test_adding_an_input_preserves_conditions_and_recodes(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication
        from hbn_dataassistant.api import Application, Input
        from hbn_dataassistant.gui.dataset_builder.page import ResearchPage

        QApplication.instance() or QApplication([])
        pid = "NDARAA123ABC"
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            app = Application(runtime_dir=root / "state", data_dir=root / "data")
            page = ResearchPage(app)
            source = root / "assessment.csv"
            source.write_text(f"ID,Code\n{pid},01\nNDARBB456DEF,02\n", encoding="utf-8")
            app.workspace.register(Input("assessment", "loris", str(source), "table", "test", "ID"))
            page.invalidate()
            data = app.study.prepare(preprocessing=[{
                "operation": "recode_values", "input": "assessment", "column": "Code",
                "output": "Group", "mapping": {"01": "include", "02": "exclude"},
            }])
            page.prepared(data)
            page.filters.column.select("Group")
            page.filters.value.setText("include")
            page.filters.add_rule()
            page.filters.apply()
            self.assertEqual(page.selected.participant_ids, (pid,))
            with patch.object(page.data_page, "download") as download:
                page.filters.more_data.click()
            self.assertEqual(download.call_args.kwargs["participant_selection"].participant_ids, (pid,))
            self.assertIsNone(page.data_page.cohort)
            self.assertEqual(page.selected.participant_ids, (pid,))
            page.filters.required.item(0).setCheckState(Qt.CheckState.Checked)
            page.filters.apply()

            new_source = root / "demographics.csv"
            new_source.write_text(f"ID,Age\n{pid},11\n", encoding="utf-8")
            app.workspace.register(Input("demographics", "loris", str(new_source), "table", "test", "ID"))
            page.data_page.inputs_added.emit()
            page.filters.inputs.item(1).setCheckState(Qt.CheckState.Checked)
            self.assertIsNone(page.selected)
            self.assertFalse(page.exports.button.isEnabled())
            self.assertEqual(page.filters.rule_list.count(), 1)

            with patch.object(page, "_start", side_effect=lambda run, done, **_: done(run(None, lambda: False))):
                page.prepare()
            self.assertEqual(page.selected.participant_ids, (pid,))
            self.assertEqual(page.selected.criteria["require"], ["assessment"])
            self.assertIn("Group", page.data.tables["assessment"].columns)
            self.assertIn("demographics", page.data.tables)

    def test_downloads_queue_without_disabling_the_builder(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication, QPushButton
        from hbn_dataassistant.api import Application
        from hbn_dataassistant.gui.download_manager.queue import DownloadTask
        from hbn_dataassistant.gui.window import MainWindow

        qt = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            app = Application(runtime_dir=root / "state", data_dir=root / "data")
            app.nitrc._store_factory = lambda: None
            window = MainWindow(app)
            window.show()
            window.open_page("dataset")
            research = window.research_page
            queue, manager = research.downloads, research.download_manager
            release = Event()
            worked = []

            def wait_for_transfer(_progress, _cancelled, _updates):
                if not release.wait(5):
                    raise TimeoutError("Test download did not receive its release signal")

            def task(name, run):
                target = root / name
                return DownloadTask(name, target, run, lambda _: "", writes=(target,))

            queue.enqueue(task("first", wait_for_transfer))
            second = task("second", lambda *_: worked.append("second"))
            removed = task("removed", lambda *_: worked.append("removed"))
            try:
                download = next(button for button in research.data_page.findChildren(QPushButton)
                                if button.text() == "Download HBN data…")
                self.assertTrue(download.isEnabled())
                self.assertTrue(window.participants_page.isEnabled())
                self.assertIsNone(queue.enqueue(second))
                self.assertIsNone(queue.enqueue(removed))
                self.assertIn("already using that location", queue.enqueue(second))
                self.assertEqual(manager.queue_status.text(), "1 active · 2 queued")
                manager.history.setCurrentRow(2)
                manager.remove.click()
                self.assertEqual(manager.jobs[2].status, "Removed")
                self.assertFalse(worked)
            finally:
                release.set()
                deadline = monotonic() + 6
                while (queue.busy or window.provider_access.busy) and monotonic() < deadline:
                    qt.processEvents()
                    sleep(0.01)
                manager.hide()
                window.close()
            self.assertEqual(worked, ["second"])
            self.assertEqual([job.status for job in manager.jobs], ["Complete", "Complete", "Removed"])

    def test_download_review_offers_existing_files_when_transfer_is_zero(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from hbn_dataassistant.api import Application
        from hbn_dataassistant.gui.dataset_builder.data import DownloadDialog
        from hbn_dataassistant.research.download_plan import DownloadFile, DownloadPlan

        qt = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            app = Application(runtime_dir=Path(folder) / "state", data_dir=Path(folder))
            dialog = DownloadDialog(app)
            self.assertTrue(dialog.source.select("metadata_r11_1"))
            plan = DownloadPlan("metadata_r11_1", "test", (DownloadFile("metadata.csv", 12, None, ()),), {}, ())
            space = {"known_download_bytes": 0, "available_bytes": 100,
                     "unknown_download_files": 0, "reusable_files": 1}
            dialog.plan_worker = Mock()
            dialog.plan_review = plan, [], None, space
            with patch("hbn_dataassistant.gui.dataset_builder.data.show_access_review", return_value=False) as review:
                dialog._show_download_review()
            self.assertEqual(review.call_args.kwargs["confirm_label"], "Use existing files")
            self.assertIn("Use existing files in", review.call_args.kwargs["summary"])
            qt.processEvents()

    def test_case_archive_review_rejects_a_different_matching_suffix(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from hbn_dataassistant.api import Application
        from hbn_dataassistant.controllers.study import StudyController
        from hbn_dataassistant.gui.dataset_builder.data import DownloadDialog
        from hbn_dataassistant.participants import Cohort
        from hbn_dataassistant.research.download_plan import DownloadFile, DownloadPlan

        qt = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            app = Application(runtime_dir=Path(folder) / "state", data_dir=Path(folder))
            pid = "NDARAA123ABC"
            cohort = Cohort(app.archive.index, (pid,), {}, {"archive_selection": True})
            dialog = DownloadDialog(app, cohort=cohort)
            self.assertTrue(dialog.source.select("archive_s3"))
            path = f"release/{pid}.tar.gz"
            dialog.use_case_archive(path)
            self.assertFalse(dialog.source.isEnabled())
            wrong = DownloadFile("other/" + path, 12, None, ())
            plan = DownloadPlan("archive_s3", "test", (wrong,), {}, (pid,))
            with patch.object(StudyController, "plan_download", return_value=plan) as build:
                with self.assertRaisesRegex(ValueError, "exact archive could not be confirmed"):
                    dialog._plan("archive_s3", cohort, None, False, Path(folder))
            self.assertEqual(build.call_args.kwargs["suffixes"], (path,))
            qt.processEvents()

    def test_window_and_filters(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication, QLabel
        from PySide6.QtCore import Qt
        from hbn_dataassistant import __version__
        from hbn_dataassistant.api import Application, SettingsStore
        from hbn_dataassistant.gui.about import AboutDialog
        from hbn_dataassistant.gui.catalog.fields import FieldsDialog
        from hbn_dataassistant.gui.dataset_builder.data import DownloadDialog, InputDialog
        from hbn_dataassistant.gui.dataset_builder.release_picker import ReleasePicker
        from hbn_dataassistant.gui.participant_browser.types import MeasurementDialog
        from hbn_dataassistant.gui.window import MainWindow
        from hbn_dataassistant.gui.theme import apply_theme
        from hbn_dataassistant.participants import distribution
        from hbn_dataassistant.providers.nitrc import SessionStatus
        qt = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            application = Application(SettingsStore(Path(folder) / "settings.json"), catalog_dir=ROOT / "hbn_dataassistant" / "resources")
            application.nitrc._store_factory = lambda: None
            apply_theme(qt, "light")
            with patch.object(distribution, 'BUNDLED_INDEX', Path(folder) / 'no-bundle'):
                window = MainWindow(application)
            window.show()
            qt.processEvents()
            self.assertEqual(window.stack.count(), 5)
            self.assertIsNone(window.updates_page)
            self.assertIsNone(window.participants_page.update)
            self.assertFalse(hasattr(window.settings_page, "startup_check"))
            shown = []
            with patch.object(AboutDialog, "exec", new=lambda dialog: shown.append(dialog)):
                window.about_button.click()
            dialog, = shown
            self.assertTrue(any(f"Software version {__version__}" in line.text()
                                for line in dialog.findChildren(QLabel)))
            self.assertIn("Copyright (c) 2026 Remy Duijsens", dialog.license.toPlainText())
            self.assertIn("Child Mind Institute", dialog.credits.toPlainText())
            self.assertIn("CC BY-NC-SA", dialog.credits.toPlainText())
            self.assertEqual(window.stack.currentIndex(), 0)
            catalog = window.catalog_page
            self.assertEqual(catalog.results.records.rowCount(), len(application.catalog.search()))
            eeg = next(
                catalog.topics.topLevelItem(index)
                for index in range(catalog.topics.topLevelItemCount())
                if catalog.topics.topLevelItem(index).text(0) == "EEG and eye tracking"
            )
            downsampled = next(eeg.child(i) for i in range(eeg.childCount()) if eeg.child(i).text(0) == "Downsampled EEG")
            catalog.topics.setCurrentItem(downsampled)
            self.assertGreater(catalog.results.records.rowCount(), 0)
            self.assertTrue(catalog.details.title.text().startswith("100 Hz EEG"))
            self.assertEqual(catalog.details.action.text(), "Set up download…")
            catalog.results.select_resource("eeg_bdf_r11_mini")
            catalog.reset_filters()
            qt.processEvents()
            selected = catalog.results.currentIndex()
            self.assertIn("11 (mini)", selected.data())
            self.assertTrue(catalog.results.viewport().rect().intersects(catalog.results.visualRect(selected)))
            window.resize(920, 640)
            qt.processEvents()
            self.assertTrue(catalog.results.viewport().rect().intersects(catalog.results.visualRect(selected)))
            window.catalog_page.search.setText("metadata_r11_1")
            qt.processEvents()
            self.assertEqual(catalog.results.records.rowCount(), 1)
            self.assertTrue(catalog.details.fields_button.isVisible())
            fields = FieldsDialog(catalog.details.record, application.field_inventory.for_resource("metadata_r11_1"))
            fields.search.setText("commercial_use")
            self.assertEqual(fields.filter.rowCount(), 1)
            with patch.object(window.participants_page, "find_field") as find_field:
                catalog.details.participants.click()
                find_field.assert_called_once_with(record_id="metadata_r11_1")
            window.open_page("catalog")
            with patch.object(window.research_page.data_page, "download") as download:
                catalog.details.action.click()
                download.assert_called_once_with(record_id="metadata_r11_1")
            window.catalog_page.reset_filters()
            self.assertEqual(catalog.results.records.rowCount(), len(application.catalog.search()))
            catalog.show_resource("eeg_bids_r11")
            catalog.details.guide.click()
            guide = window.documentation
            self.assertEqual(window.stack.currentWidget(), guide)
            self.assertIn("10.82901/nemar.on005516.v1.0.0", guide.article.toHtml())
            guide.copy.click()
            self.assertIn("10.1038/sdata.2017.181", qt.clipboard().text())
            guide.show_catalog.click()
            self.assertEqual(window.stack.currentWidget(), catalog)
            self.assertEqual(catalog.details.record["id"], "eeg_bids_r11")
            window.open_guide_topic("releases")
            self.assertIn("hbn-resource:notes_r11", guide.article.toHtml())
            window.open_resource_guide("notes_r11")
            self.assertIn("HBN data cutoff · 2022-11-23", guide.article.toPlainText())
            self.assertIn("2024-06-04", guide.article.toPlainText())
            window.nav_group.button(1).click()
            self.assertEqual(window.stack.currentIndex(), 1)
            self.assertIn("offline archive is empty", window.participants_page.status.text())
            self.assertFalse(window.participants_page.search_button.isEnabled())
            requirements = MeasurementDialog(application.catalog.section("data_types"), {"t1w"})
            requirements.search.setText("BIDS EEG recordings")
            group = requirements.tree.topLevelItem(0)
            eeg = group.child(0).child(0)
            eeg.setCheckState(0, Qt.CheckState.Checked)
            self.assertEqual(requirements.selected, {"t1w", "bids_eeg"})
            window.nav_group.button(2).click()
            self.assertEqual(window.stack.currentIndex(), 2)
            self.assertEqual(window.research_page.tabs.count(), 3)
            path = Path(folder) / "synthetic.csv"
            path.write_text("ID,Age\nNDARAA123ABC,10\nNDARBB456DEF,9\n", encoding="utf-8")
            form = InputDialog(application, window)
            form.source.select("loris")
            form.name.setText("demographics")
            form.version.setText("synthetic")
            form.path.setText(str(path))
            form.refresh_columns()
            form.authorized.setChecked(True)
            with self.assertRaisesRegex(ValueError, "participant ID column"):
                form.item()
            form.identifier.select("ID")
            self.assertEqual(form.item().id_column, "ID")
            research = window.research_page
            application.workspace.register(form.item())
            research.data_page.refresh()
            research.data_page.changed.emit()
            research.filters.load_button.click()
            self.assertIsNotNone(research.worker)
            self.assertTrue(research.worker.wait(30_000))
            qt.processEvents()
            self.assertIsNotNone(research.selected, research.status.text())
            self.assertEqual(research.selected.participant_ids, ("NDARAA123ABC", "NDARBB456DEF"))
            self.assertTrue(research.exports.button.isEnabled())
            export_field = window.research_page.exports.columns.item(0)
            export_field.setCheckState(Qt.CheckState.Unchecked)
            filters = window.research_page.filters
            filters.column.select("Age")
            filters.value.setText("8")
            filters.operator.setCurrentIndex(filters.operator.findData("present"))
            filters.add_rule()
            self.assertEqual(filters.rule_list.item(0).text(), "demographics · Age is present")
            self.assertEqual(filters.rules[0].value, "")
            window.research_page.filters.mark_dirty()
            self.assertFalse(window.research_page.exports.button.isEnabled())
            filters.apply()
            self.assertEqual(export_field.checkState(), Qt.CheckState.Unchecked)
            from hbn_dataassistant.api import Cohort
            cohort = Cohort(application.participants, ("NDARAA123ABC",), {}, {})
            window.participants_page.show_cohort((cohort, {"NDARAA123ABC": {"bids_eeg": ["file_observed"]}}))
            with patch.object(window.research_page.data_page, "download") as download:
                window.participants_page.use.click()
                download.assert_called_once_with()
            self.assertIs(window.research_page.filters.cohort, cohort)
            self.assertIs(window.research_page.data_page.cohort, cohort)
            self.assertEqual(window.research_page.selected.participant_ids, cohort.participant_ids)
            downloads = DownloadDialog(application, window)
            self.assertEqual(len(downloads.source.records), len(application.catalog.search()))
            self.assertTrue(downloads.source.select("loris"))
            self.assertEqual(downloads.review_button.text(), "Access and import…")
            self.assertTrue(downloads.source.select("nitrc_mri_r11"))
            self.assertEqual(downloads.review_button.text(), "Sign in to NITRC…")
            self.assertTrue(downloads.source.select("metadata_r11_1"))
            self.assertFalse(downloads.cohort.isEnabled())
            self.assertTrue(downloads.source.select("eeg_bids_r1"))
            self.assertEqual(downloads.scope.currentData(), "full")
            downloads.scope.setCurrentIndex(downloads.scope.findData("saved"))
            self.assertTrue(downloads.cohort.isEnabled())
            from hbn_dataassistant.gui.dataset_builder.download_options import FSLR, TABLES
            self.assertTrue(downloads.source.select("rbc_freesurfer"))
            self.assertEqual(downloads.contents.currentData(), TABLES)
            self.assertEqual(downloads.scope.currentText(), "Everyone with these files")
            destination = str(Path(folder) / "my-surfaces")
            downloads.restore_choices(FSLR, destination)
            self.assertEqual(downloads.contents.currentData(), FSLR)
            self.assertEqual(downloads.destination.text(), destination)
            window.find_download_participants("rbc_freesurfer", FSLR, destination)
            self.assertIn("rbc_freesurfer", window.participants_page.records)
            with patch.object(window.research_page.data_page, "download") as download:
                window.open_cohort(cohort)
                download.assert_called_once_with(
                    record_id="rbc_freesurfer", file_choice=FSLR, destination=destination,
                )
            with patch.object(application.study.__class__, "release_participants", return_value=("NDARAA123ABC",)):
                picker = ReleasePicker(application.study, "nitrc_mri_r11", window)

                def choose_participant():
                    if picker.list.count():
                        picker.list.item(0).setCheckState(Qt.CheckState.Checked)
                        picker.accept()
                    else:
                        picker.reject()

                picker.worker.finished.connect(choose_participant)
                self.assertEqual(picker.exec(), picker.DialogCode.Accepted)
                self.assertEqual(picker.selected, {"NDARAA123ABC"})
            application.nitrc.status = SessionStatus(
                "unavailable", remembered=True, notice="NITRC sign-in returned a server error (HTTP 503)."
            )
            window.nav_group.button(3).click()
            self.assertEqual(window.stack.currentIndex(), 3)
            self.assertTrue(window.provider_access.retry_button.isVisible())
            self.assertIn("HTTP 503", window.provider_access.status.text())
            self.assertIn("Your saved sign-in is still available.", window.provider_access.status.text())
            with patch.object(application.nitrc, "restore") as retry:
                window.provider_access.retry_button.click()
                window.provider_access.worker.wait()
                qt.processEvents()
                retry.assert_called_once_with()
            application.nitrc.status = SessionStatus(
                "unavailable", remembered=True, notice="NITRC is asking for browser verification.",
                browser_required=True,
            )
            window.provider_access.refresh()
            self.assertTrue(window.provider_access.browser_button.isVisible())
            self.assertFalse(window.provider_access.sign_in_button.isVisible())
            self.assertTrue(downloads.source.select("metadata_r11_1"))
            self.assertTrue(downloads.source.select("nitrc_mri_r11"))
            self.assertEqual(downloads.review_button.text(), "Open NITRC in browser…")
            apply_theme(qt, "dark")
            qt.processEvents()
            window.close()
