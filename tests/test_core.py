import json
import shutil
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from hbn_dataassistant.api import Application, Catalog, CatalogError, Settings, SettingsError, SettingsStore

ROOT = Path(__file__).resolve().parents[1]
SEED = ROOT / "hbn_dataassistant" / "resources"


class CatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = Catalog(SEED)

    def test_summary(self):
        s = self.catalog.summary
        self.assertEqual((s.version, s.records, s.data_types, s.named_file_locators, s.documented_instruments),
                         ("1.0.0", 455, 33, 132, 43))

    def test_resolve(self):
        r = self.catalog.resolve("metadata_r11_1")
        self.assertEqual(r["route_definition"]["adapter"], "http_get")
        self.assertFalse(r["access_profile"]["dua_required"])
        self.assertTrue(r["source_url"].startswith("https://"))
        self.assertEqual(r["data_types"][0]["id"], "participant_metadata")

    def test_filters(self):
        self.assertEqual(len(self.catalog.search()), 455)
        results = self.catalog.search("Metadata", provider="nitrc", access="public")
        self.assertTrue(any(r["id"] == "metadata_r11_1" for r in results))
        self.assertTrue(all(r["provider"] == "nitrc" and r["access"] == "public" for r in results))
        self.assertEqual(self.catalog.search("this-resource-does-not-exist"), [])

    def test_defensive_copies(self):
        r = self.catalog.get("metadata_r11_1")
        r["name"] = "mutated"
        self.assertNotEqual(self.catalog.get("metadata_r11_1")["name"], "mutated")
        self.catalog.section("records").clear()
        self.assertEqual(len(self.catalog.search()), 455)

    def test_unknown_record(self):
        with self.assertRaises(KeyError):
            self.catalog.get("unknown")

    def test_catalog_negative_tests(self):
        self.assertEqual(self.catalog.self_test(), 10)

    def test_external_catalog_directory_and_bad_json(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "catalog"
            shutil.copytree(SEED, path)
            self.assertEqual(Catalog(path).summary.records, 455)
            records_file = path / "records" / "metadata-and-access.json"
            records = json.loads(records_file.read_text())
            records.append(records[0])
            records_file.write_text(json.dumps(records), encoding="utf-8")
            with self.assertRaisesRegex(CatalogError, "Duplicate id: metadata_r11_1"):
                Catalog(path)

    def test_external_catalog_uses_packaged_schema(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            assembled = {section: self.catalog.section(section) for section in self.catalog.sections}
            (path / "catalog.json").write_text(json.dumps(assembled), encoding="utf-8")
            self.assertEqual(Catalog(path).fingerprint, self.catalog.fingerprint)

    def test_fragment_cannot_escape_catalog_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            (path / "catalog.json").write_text('{"record_files": ["../outside.json"]}', encoding="utf-8")
            with self.assertRaisesRegex(CatalogError, "Unsafe relative path"):
                Catalog(path)


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.store = SettingsStore(self.base / "config" / "settings.json")
        self.settings = Settings(SEED, self.base / "data")

    def test_roundtrip(self):
        self.assertFalse(self.store.path.exists())
        self.store.save(self.settings)
        self.assertEqual(self.store.load(), self.settings)
        self.assertFalse(self.settings.data_dir.exists())

    def test_invalid_theme(self):
        with self.assertRaises(SettingsError):
            replace(self.settings, theme="invalid")

    def test_corrupt_config(self):
        self.store.path.parent.mkdir()
        self.store.path.write_text("{", encoding="utf-8")
        with self.assertRaises(SettingsError):
            self.store.load()

    def test_transactional_settings(self):
        self.store.save(self.settings)
        app = Application(self.store)
        old_catalog = app.catalog
        bad_settings = replace(self.settings, catalog_dir=self.base / "missing")
        with self.assertRaises(CatalogError):
            app.apply_settings(bad_settings)
        self.assertIs(app.catalog, old_catalog)
        self.assertEqual(app.settings, self.settings)
        self.assertEqual(self.store.load(), self.settings)
        updated = replace(self.settings, theme="dark")
        app.apply_settings(updated)
        self.assertEqual(self.store.load(), updated)
        self.assertEqual(app.settings, updated)

    def test_invalid_reload_keeps_catalog(self):
        path = self.base / "catalog"
        shutil.copytree(SEED, path)
        self.store.save(replace(self.settings, catalog_dir=path))
        app = Application(self.store)
        previous = app.catalog
        (path / "catalog.json").unlink()
        with self.assertRaises(CatalogError):
            app.reload_catalog()
        self.assertIs(app.catalog, previous)
