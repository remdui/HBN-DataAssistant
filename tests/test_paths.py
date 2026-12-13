"""Storage tests use temporary directories, never a user's HBN database."""
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from contextlib import closing
from unittest.mock import patch

from hbn_dataassistant.api import Application, CatalogError, Settings, SettingsStore
from hbn_dataassistant.core import paths


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.checkout = self.root / 'checkout'
        self.checkout.mkdir()
        self.old = self.root / 'old-config'
        self.runtime = self.checkout / 'runtime'
        env = patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop('HBN_RUNTIME_DIR', None)
        os.environ.pop('HBN_CONFIG_DIR', None)
        for name, result in [('project_root', self.checkout), ('user_directory', self.old)]:
            mock = patch.object(paths, name, return_value=result)
            mock.start()
            self.addCleanup(mock.stop)

    def test_checkout_default(self):
        self.assertEqual(paths.runtime_directory(), self.runtime)
        self.assertFalse(self.runtime.exists())
        store = SettingsStore()
        self.assertEqual(store.path, self.runtime / 'settings.json')
        self.assertEqual(store.load().data_dir, self.checkout / 'data')
        self.assertTrue(self.runtime.is_dir())
        self.assertFalse(store.load().data_dir.exists())

    def test_runtime_precedence_and_no_migration_on_override(self):
        self.old.mkdir()
        (self.old / 'settings.json').write_text('{}')
        os.environ['HBN_CONFIG_DIR'] = str(self.root / 'legacy-override')
        self.assertEqual(paths.runtime_directory(), self.root / 'legacy-override')
        os.environ['HBN_RUNTIME_DIR'] = str(self.root / 'new-override')
        self.assertEqual(paths.runtime_directory(), self.root / 'new-override')
        explicit = self.root / 'explicit'
        self.assertEqual(paths.prepare_runtime(explicit), explicit)
        self.assertFalse((explicit / 'settings.json').exists())
        self.assertFalse(self.runtime.exists())
        self.assertEqual(SettingsStore().path.parent, self.root / 'new-override')

    def test_installed_package_fallback(self):
        with patch.object(paths, 'project_root', return_value=None):
            self.assertEqual(paths.prepare_runtime(), self.old)

    def test_migration_copies_settings_and_committed_wal(self):
        old_store = SettingsStore(self.old / 'settings.json')
        settings = Settings(Settings.defaults().catalog_dir, self.root / 'external-data', 'dark')
        old_store.save(settings)
        with closing(sqlite3.connect(self.old / 'catalog.sqlite3')) as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('PRAGMA wal_autocheckpoint=0')
            db.execute('CREATE TABLE example (value TEXT)')
            db.execute("INSERT INTO example VALUES ('committed')")
            db.commit()
            self.assertTrue((self.old / 'catalog.sqlite3-wal').exists())
            self.assertEqual(SettingsStore().load(), settings)
            with closing(sqlite3.connect(self.runtime / 'catalog.sqlite3')) as copied:
                self.assertEqual(copied.execute('SELECT value FROM example').fetchone(), ('committed',))
        self.assertTrue(old_store.path.exists())
        self.assertFalse(paths.migrate_runtime(self.old, self.runtime))

    def test_failed_migration_leaves_original_and_no_runtime(self):
        self.old.mkdir()
        (self.old / 'catalog.sqlite3').write_bytes(b'not a database')
        with self.assertRaises(sqlite3.Error):
            paths.prepare_runtime()
        self.assertFalse(self.runtime.exists())
        self.assertEqual((self.old / 'catalog.sqlite3').read_bytes(), b'not a database')
        self.assertEqual(list(self.checkout.glob('.hbn-migration-*')), [])

    def test_existing_runtime_not_overwritten(self):
        SettingsStore(self.old / 'settings.json').save(Settings.defaults())
        self.runtime.mkdir()
        store = SettingsStore(self.runtime / 'settings.json')
        settings = Settings(Settings.defaults().catalog_dir, self.root / 'custom', 'dark')
        store.save(settings)
        self.assertEqual(SettingsStore().load(), settings)

    def test_application_runtime_override(self):
        directory = self.root / 'experiment'
        app = Application(runtime_dir=directory)
        self.assertEqual(app.runtime_dir, directory)
        self.assertEqual(app.repository.path, directory / 'catalog.sqlite3')
        self.assertEqual(app.participants.store.directory, directory / 'participants' / app.catalog.fingerprint)
        with self.assertRaises(ValueError):
            Application(app.store, runtime_dir=directory)

    def test_bundled_catalog_setting_is_portable(self):
        store = SettingsStore(runtime_dir=self.runtime)
        original = Settings.defaults(self.runtime)
        store.save(original)
        payload = json.loads(store.path.read_text(encoding="utf-8"))
        self.assertEqual(payload["catalog_dir"], "bundled")
        moved = self.root / "new-install" / "hbn_dataassistant" / "resources"
        with patch("hbn_dataassistant.core.settings.default_catalog_dir", return_value=moved):
            self.assertEqual(store.load().catalog_dir, moved)
            self.assertEqual(store.load().data_dir, original.data_dir)

    def test_moved_legacy_catalog_recovers_on_startup(self):
        store = SettingsStore(runtime_dir=self.runtime)
        old_catalog = self.root / "PycharmProjects" / "HBN-DataAssistant" / "catalog"
        data = self.root / "external-data"
        payload = Settings(old_catalog, data, "dark", show_unavailable_loris=False).as_dict()
        store.path.write_text(json.dumps(payload), encoding="utf-8")
        app = Application(runtime_dir=self.runtime)
        self.assertEqual(app.settings.catalog_dir, Settings.defaults().catalog_dir)
        self.assertGreater(app.catalog.summary.records, 0)
        self.assertEqual(app.settings.data_dir, data)
        self.assertEqual(app.settings.theme, "dark")
        self.assertFalse(app.settings.show_unavailable_loris)
        # Loading does not rewrite user settings; saving uses the portable form.
        self.assertEqual(json.loads(store.path.read_text(encoding="utf-8")), payload)
        store.save(app.settings)
        self.assertEqual(json.loads(store.path.read_text(encoding="utf-8"))["catalog_dir"], "bundled")

    def test_missing_catalog_from_previous_package(self):
        store = SettingsStore(runtime_dir=self.runtime)
        old_catalog = self.root / "old-install" / "hbn_dataassistant" / "resources"
        store.save(Settings(old_catalog, self.root / "data"))
        self.assertEqual(store.load().catalog_dir, Settings.defaults().catalog_dir)

    def test_legacy_catalog_in_current_checkout(self):
        store = SettingsStore(runtime_dir=self.runtime)
        store.save(Settings(self.checkout / "catalog", self.root / "data"))
        self.assertEqual(store.load().catalog_dir, Settings.defaults().catalog_dir)

    def test_custom_catalog_is_not_replaced(self):
        store = SettingsStore(runtime_dir=self.runtime)
        custom = self.root / "custom" / "catalog"
        store.save(Settings(custom, self.root / "data"))
        self.assertEqual(store.load().catalog_dir, custom)
        with self.assertRaisesRegex(CatalogError, "Check the saved catalog path"):
            Application(runtime_dir=self.runtime)
        app = Application(runtime_dir=self.runtime, catalog_dir=Settings.defaults().catalog_dir)
        self.assertEqual(app.settings.catalog_dir, Settings.defaults().catalog_dir)
        self.assertEqual(store.load().catalog_dir, custom)

    def test_existing_catalog_at_old_location_is_preserved(self):
        store = SettingsStore(runtime_dir=self.runtime)
        custom = self.root / "other" / "HBN-DataAssistant" / "catalog"
        custom.mkdir(parents=True)
        (custom / "catalog.json").write_text("{}", encoding="utf-8")
        store.save(Settings(custom, self.root / "data"))
        self.assertEqual(store.load().catalog_dir, custom)
        # An invalid custom catalog still fails instead of silently changing sources.
        with self.assertRaises(CatalogError):
            Application(runtime_dir=self.runtime)

    def test_empty_legacy_catalog_directory_recovers(self):
        store = SettingsStore(runtime_dir=self.runtime)
        old_catalog = self.root / "old" / "HBN-DataAssistant" / "catalog"
        old_catalog.mkdir(parents=True)
        store.save(Settings(old_catalog, self.root / "data"))
        self.assertEqual(store.load().catalog_dir, Settings.defaults().catalog_dir)

    def test_existing_catalog_in_current_checkout_is_preserved(self):
        store = SettingsStore(runtime_dir=self.runtime)
        custom = self.checkout / "catalog"
        custom.mkdir()
        (custom / "data_catalog.json").write_text("{}", encoding="utf-8")
        store.save(Settings(custom, self.root / "data"))
        self.assertEqual(store.load().catalog_dir, custom)
        with self.assertRaises(CatalogError):
            Application(runtime_dir=self.runtime)
