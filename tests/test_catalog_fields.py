"""Verify catalog field provenance without reading participant values."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from hbn_dataassistant.api import Application, Input
from hbn_dataassistant.research.download_plan import is_public_table


class CatalogFieldTests(unittest.TestCase):
    def test_published_tables_and_release_dictionary_are_browsable(self):
        with TemporaryDirectory() as runtime:
            app = Application(runtime_dir=runtime)
            for record in app.catalog.search():
                if is_public_table(record) and record["id"] != "eeg_250hz_participant_list":
                    with self.subTest(resource=record["id"]):
                        self.assertTrue(app.field_inventory.for_resource(record["id"]))
            demographics = app.field_inventory.for_resource("metadata_r11_1")
            self.assertTrue(any("Commercial_Use" in group.columns for group in demographics))
            self.assertFalse(app.field_inventory.for_resource("eeg_250hz_participant_list"))
            dictionary = app.field_inventory.for_resource("pheno_dictionary_r11")
            self.assertTrue(any(group.title == "Basic_Demos" and "Sex" in group.columns for group in dictionary))
            reference = app.field_inventory.for_resource("rbc_freesurfer")
            self.assertTrue(any(
                "ThickAvg" in group.columns and "reference download" in group.evidence
                for group in reference
            ))

    def test_prepared_clinical_fields_keep_source_version_and_omit_values(self):
        with TemporaryDirectory() as runtime:
            app = Application(runtime_dir=runtime)
            path = Path(runtime) / "assessment.csv"
            path.write_text("ID,Visit,Score\nNDARAA123ABC,baseline,112\n", encoding="utf-8")
            item = Input("clinical", "loris", str(path), "table", "approved export", "ID")
            data = app.study.prepare(inputs=[item])
            app.field_inventory.observe_prepared(data)
            group, = app.field_inventory.for_resource("loris")
            self.assertEqual(tuple(group.columns), ("participant_id", "Visit", "Score"))
            self.assertEqual(group.version, "approved export")
            text = (app.field_inventory.directory / "loris.json").read_text()
            self.assertNotIn("NDARAA123ABC", text)
            self.assertNotIn("baseline", text)
