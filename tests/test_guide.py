"""Verify offline guidance and citation provenance for catalog entries."""

import csv
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from hbn_dataassistant.api import Application, Catalog, Input
from hbn_dataassistant.core.guide import ResearchGuide
from hbn_dataassistant.core.catalog.measurements import measurement_sources
from hbn_dataassistant.research.download_plan import direct_file_plan


class ResearchGuideTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.guide = ResearchGuide(Catalog())

    def test_iq_search_finds_documented_wisc_scores_before_access(self):
        with TemporaryDirectory() as root:
            app = Application(runtime_dir=Path(root))
            record = "assessment_wechsler_intelligence_scale_for_children_5_child"
            self.assertIn(record, {row["id"] for row in app.catalog.search("IQ")})
            field_list = app.field_inventory.for_resource(record)
            self.assertIn("WISC_FSIQ", field_list[-1].columns)
            source = next(item for item in measurement_sources(app.field_inventory, ())
                          if item.record_id == record)
            self.assertEqual(source.state, "LORIS export needed")
            self.assertIn("WISC_FSIQ", source.match("IQ"))
            self.assertEqual(
                set(source.match("WISC_FSIQ")),
                {"WISC_FSIQ", "WISC_FSIQ_Sum", "WISC_FSIQ_Percentile"},
            )

    def test_every_catalog_entry_has_offline_context_and_a_source(self):
        for record_id in self.guide.records:
            with self.subTest(resource=record_id):
                profile = self.guide.for_resource(record_id)
                self.assertIn(profile.topic_id, self.guide.topics)
                self.assertTrue(profile.sources)
                self.assertTrue(any(ref.relation == "HBN study descriptor" for ref in profile.references))
        for page in self.guide.pages():
            with self.subTest(topic=page["id"]):
                self.assertEqual(len(self.guide.links(page.get("sources", ()))), len(page.get("sources", ())))
                self.assertTrue(set(page.get("resources", ())) <= self.guide.records.keys())
                self.assertTrue(set(page.get("topics", ())) <= self.guide.topics.keys())

    def test_assessment_inventory_preserves_release_status_and_export_names(self):
        assessments = [record["assessment_protocol"] for record in self.guide.records.values()
                       if "assessment_protocol" in record]
        self.assertEqual({row["inventory_row"] for row in assessments}, set(range(2, 148)))
        self.assertEqual(sum(row["shared_release_11"] for row in assessments), 127)
        revised = "assessment_kaufman_brief_intelligence_test_2_revised_child"
        with TemporaryDirectory() as root:
            app = Application(runtime_dir=Path(root))
            self.assertFalse(app.field_inventory.for_resource(revised))
            source = next(item for item in measurement_sources(app.field_inventory, ())
                          if item.record_id == revised)
            self.assertEqual(source.state, "Not shared in Release 11")
        self.assertTrue(any("Apr2026.xlsx" in ref.url for ref in self.guide.for_resource(revised).sources))

    def test_related_nemar_files_cite_their_parent_and_its_pinned_version(self):
        document = self.guide.for_resource("nemar_r11_readme")
        parent = next(ref for ref in document.references if ref.relation == "Parent dataset")
        self.assertIn("nemar.on005516.v1.0.0", parent.url)
        self.assertTrue(document.sources[0].url.endswith("/README.md"))
        alternate = self.guide.export_links("eeg_bids_r11", "v2.0.0")
        self.assertEqual(alternate[0].url, "https://doi.org/10.82901/nemar.on005516")
        absent = self.guide.for_resource("nemar_nc_changes")
        self.assertTrue(absent.sources[0].url.endswith("/manifest.json"))
        member = "nemar_r11_participants"
        request = direct_file_plan(self.guide.catalog, member)
        downloaded = self.guide.for_resource(member, version=request.version)
        self.assertEqual(downloaded.source_version, "v1.0.0")
        self.assertTrue(downloaded.references[0].url.endswith("nemar.on005516.v1.0.0"))
        unverified = self.guide.export_links(member, "url-" + "0" * 16)
        self.assertTrue(unverified[0].url.endswith("nemar.on005516"))

    def test_instrument_papers_and_library_are_searchable(self):
        resource = "assessment_kiddie_schedule_for_affective_disorders_and_schizophrenia_clinician"
        refs = self.guide.for_resource(resource).references
        self.assertTrue(any(ref.url.endswith("10.1016/j.jaac.2019.05.009") for ref in refs))
        self.assertIn("papers", [page["id"] for page in self.guide.pages("Meisler reading")])
        self.assertNotIn("10.7554/eLife.82088", [ref.url for ref in refs])

    def test_release_cutoff_and_exact_provider_version_have_separate_dates(self):
        events = {entry.label: entry.date for entry in self.guide.timeline("eeg_bids_r11")}
        self.assertEqual(events["HBN data cutoff"], "2022-11-23")
        self.assertEqual(events["HBN release announcement"], "2024-06-04")
        self.assertEqual(events["NEMAR version published"], "2026-05-25")
        self.assertFalse(any(
            "NEMAR" in event.label for event in self.guide.timeline("eeg_bids_r11", version="v0.1.0")
        ))
        self.assertIn("tool_exports", [page["id"] for page in self.guide.pages("SPSS")])

    def test_study_export_records_source_version_and_references(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            app = Application(runtime_dir=root / "settings")
            table = root / "table.csv"
            table.write_text("ID,Age\nNDARAA123ABC,10\n", encoding="utf-8")
            source = Input("demo", "metadata_r11_1", table, "table", "Reviewed release", "ID")
            data = app.study.prepare(inputs=[source])
            selection = app.study.select(data)
            destination = app.study.save(selection, root / "export")
            with (destination / "references.tsv").open(newline="", encoding="utf-8") as file:
                rows = list(csv.DictReader(file, delimiter="\t"))
            self.assertEqual({row["source_version"] for row in rows}, {"Reviewed release"})
            self.assertIn("https://doi.org/10.1038/sdata.2017.181", {row["url"] for row in rows})
            self.assertTrue(any("Metadata_R11.1.csv" in row["url"] for row in rows))
