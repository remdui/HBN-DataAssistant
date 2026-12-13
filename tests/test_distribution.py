import hashlib
from io import BytesIO
import json
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from scripts import check_distribution as checks


class DistributionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.name = checks.RESOURCE + "catalog.json"
        self.body = b'{"example": true}'
        self.expected = {self.name: (len(self.body), hashlib.sha256(self.body).hexdigest())}

    def wheel(self, entries):
        path = self.root / "test.whl"
        with zipfile.ZipFile(path, "w") as archive:
            for name, body in entries:
                archive.writestr(name, body)
        return path

    def test_wheel_contents(self):
        checks.verify_distribution(self.wheel([(self.name, self.body)]), self.expected)

    def test_missing_modified_and_unexpected_resources(self):
        for entries, error in (
            ([], "Missing"),
            ([(self.name, b"changed")], "differs"),
            ([(self.name, self.body), (checks.RESOURCE + "private.json", b"x")], "Unexpected"),
        ):
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                checks.verify_distribution(self.wheel(entries), self.expected)

    def test_sdist_contents(self):
        path = self.root / "test.tar.gz"
        with tarfile.open(path, "w:gz") as archive:
            member = tarfile.TarInfo("test-1.0/" + self.name)
            member.size = len(self.body)
            archive.addfile(member, BytesIO(self.body))
        checks.verify_distribution(path, self.expected)

    def test_duplicate_resource(self):
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            checks.verify_members([self.name, self.name], lambda _: BytesIO(self.body),
                                  self.expected)

    def test_required_resource_missing(self):
        with self.assertRaisesRegex(ValueError, "not tracked"):
            checks.source_inventory(self.root, [])

    def test_source_manifest_and_checksum(self):
        for name in checks.REQUIRED:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"example")
        size, sha = checks.digest(BytesIO(b"example"))
        (self.root / checks.MANIFEST).write_text(json.dumps({
            "archive_bytes": size, "archive_sha256": sha,
        }), encoding="utf-8")
        (self.root / (checks.INDEX + ".sha256")).write_text(
            f"{sha}  {Path(checks.INDEX).name}\n", encoding="utf-8")
        result = checks.source_inventory(self.root, checks.REQUIRED)
        self.assertEqual(result[checks.INDEX], (size, sha))
        (self.root / checks.INDEX).write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "reviewed manifest"):
            checks.source_inventory(self.root, checks.REQUIRED)

    def test_file_over_github_limit(self):
        # Lower the threshold for a tiny fixture rather than allocating megabytes.
        for name in checks.REQUIRED | {"unreviewed.bin"}:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"x" * (101 if name == "unreviewed.bin" else 1))
        with patch.object(checks, "MIB", 1), self.assertRaisesRegex(ValueError, "GitHub's regular Git limit"):
            checks.source_inventory(self.root, checks.REQUIRED | {"unreviewed.bin"})
