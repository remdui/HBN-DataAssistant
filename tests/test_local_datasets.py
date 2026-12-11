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
