"""Verify the mapping from a pinned RBC pointer to a public object."""

import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from hbn_dataassistant.providers.annex import public_annex_object


class PublicAnnexTests(unittest.TestCase):
    def test_pinned_pointer_establishes_size_and_checks_bytes(self):
        body = b"subject_id\tthickness\n"
        checksum = hashlib.sha256(body).hexdigest()
        key = f"SHA256E-s{len(body)}--{checksum}.tsv"
        client = Mock()
        client.get.return_value = f"../../.git/annex/objects/test/{key}/{key}".encode()
        obj = public_annex_object(
            "https://github.com/ReproBrainChart/HBN_FreeSurfer.git",
            "a" * 40,
            "freesurfer/example.tsv",
            client=client,
        )
        self.assertIn("/" + "a" * 40 + "/", client.get.call_args.args[0])
        self.assertEqual(obj.locator["bucket"], "fcp-indi")
        self.assertTrue(obj.locator["key"].endswith("/" + key))
        self.assertEqual(obj.size, len(body))
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "table.tsv"
            path.write_bytes(body)
            obj.verify(path)
            path.write_bytes(b"other")
            with self.assertRaisesRegex(ValueError, "annex checksum"):
                obj.verify(path)
