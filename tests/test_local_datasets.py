"""Verify that deleting a recorded dataset preserves research files added later."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from hbn_dataassistant.research.local_datasets import LocalDatasets


class LocalDatasetTests(unittest.TestCase):
    def test_only_the_recorded_files_can_be_deleted(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary) / "download"
            root.mkdir()
            receipt = root / ".hbn-download.json"
            receipt.write_text(json.dumps({"files": {"table.csv": {}}}))
            table = root / "table.csv"
            table.write_text("original")
            unrelated = root / "notes.txt"
            unrelated.write_text("researcher's notes")
            library = LocalDatasets(Path(temporary))
            library.record(root, "A table", downloaded=True)
            table.write_text("replacement")
            with self.assertRaisesRegex(ValueError, "changed"):
                library.delete(root)
            self.assertTrue(receipt.exists())
            library.record(root, "A table", downloaded=True)
            library.delete(root)
            self.assertEqual(list(root.iterdir()), [unrelated])
            self.assertEqual(library.entries(), {})

    def test_delete_accepts_parent_alias_but_not_dataset_symlink(self):
        with TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            original = base / "original"
            root = original / "download"
            root.mkdir(parents=True)
            receipt = root / ".hbn-download.json"
            receipt.write_text(json.dumps({"files": {"table.csv": {}}}))
            (root / "table.csv").write_text("original")
            library = LocalDatasets(base)
            library.record(root, "A table", downloaded=True)
            alias = base / "alias"
            link = base / "linked-download"
            try:
                alias.symlink_to(original, target_is_directory=True)
                link.symlink_to(root, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("Directory symlinks are unavailable")
            with self.assertRaisesRegex(ValueError, "changed"):
                library.delete(link)
            self.assertTrue(receipt.exists())
            library.delete(alias / "download")
            self.assertFalse(root.exists())
            self.assertEqual(library.entries(), {})
