"""Verify bounded inspection, offline estimates and metadata without raw data."""

import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.error import URLError
from zipfile import ZipFile

from hbn_dataassistant.api import Application
from hbn_dataassistant.participant_archive.audit.content import inspect_contents
from hbn_dataassistant.research.downloads import Downloader
from hbn_dataassistant.research.sizes import fill_sizes

METADATA = "metadata_r11_1"


class Response(io.BytesIO):
    status = 200

    def __init__(self, value, headers):
        super().__init__(value)
        self.headers = headers

    def geturl(self):
        return "https://data.example/file"


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.app = Application(runtime_dir=self.root / "settings")

    def test_size_probe_uses_total_range_without_reading_body(self):
        plan = self.app.study.plan_download(METADATA)

        def respond(request, **_):
            if request.get_method() == "HEAD":
                raise URLError("HEAD unavailable")
            self.assertEqual(request.get_header("Range"), "bytes=0-0")
            response = Response(b"X", {"Content-Length": "1", "Content-Range": "bytes 0-0/1234"})
            response.status = 206
            response.read = lambda *_: self.fail("Size checks must not read the file")
            return response, "test"

        with patch("hbn_dataassistant.research.sizes.open_public_https", side_effect=respond):
            self.assertEqual(fill_sizes(plan).files[0].size, 1234)

    def test_inspection_updates_fields_and_reuses_sizes_after_cleanup(self):
        raw = b"Identifier,Visit,Additional_field\nNDARAA123ABC,baseline,112\n"
        observation = self.app.file_audit
        record = self.app.catalog.get(METADATA)
        plan = self.app.study.plan_download(METADATA)

        def open_file(*_, **__):
            return Response(raw, {"Content-Length": str(len(raw)), "Content-Type": "text/csv"}), "test"

        with (
            patch("hbn_dataassistant.participant_archive.audit.fill_sizes", return_value=plan),
            patch("hbn_dataassistant.research.downloads.open_public_https", side_effect=open_file),
            patch("hbn_dataassistant.participant_archive.service.ParticipantArchive.observe_public_tables") as publish,
        ):
            result = observation.run([METADATA], authorized=True, refresh=True, max_bytes=1024, per_file_bytes=1024)
        self.assertEqual(result["downloaded_bytes"], len(raw))
        publish.assert_called_once()
        self.assertFalse(list(observation.store.path.parent.glob("file-inspection-*")))
        saved = observation.direct_observation(record)
        self.assertEqual(saved["hbn_participant_rows"], 1)
        for value in ("NDARAA123ABC", "baseline", "112"):
            self.assertNotIn(value, str(saved.get("fields")))
        self.assertIn("Additional_field", self.app.archive.field_tables.fields(METADATA))
        self.assertFalse(self.app.archive.field_tables.has_values(METADATA))
        with patch("hbn_dataassistant.research.sizes.fill_sizes", side_effect=AssertionError("network")):
            size = self.app.study.estimate_download(plan, self.root / "output")
        self.assertEqual(size["known_download_bytes"], len(raw))

    def test_unknown_file_stops_at_byte_limit(self):
        plan = self.app.study.plan_download(METADATA)
        target = self.root / plan.files[0].path
        response = Response(b"unexpectedly long file", {})
        downloader = Downloader(byte_limit=7)
        with patch("hbn_dataassistant.research.downloads.open_public_https", return_value=(response, "test")):
            with self.assertRaisesRegex(OSError, "inspection byte limit"):
                downloader.fetch(plan.files[0], target)
        self.assertEqual(downloader.bytes_received, 7)
        self.assertFalse(target.exists())
        self.assertFalse(list(self.root.glob(".download-*")))

    def test_inspection_excludes_headerless_ids_and_counts_archive_formats(self):
        source = self.root / "id-list.csv"
        source.write_text("NDARAA123ABC\nNDARBB456DEF\n", encoding="utf-8")
        observed = inspect_contents(source, [], lambda: False)
        self.assertFalse(observed["header_present"])
        self.assertEqual(observed["participant_list_rows"], 2)
        archive = self.root / "signals.zip"
        with ZipFile(archive, "w") as stream:
            stream.writestr("sub-NDARAA123ABC/eeg/signal.bdf", b"eeg")
            stream.writestr("sub-NDARAA123ABC/eeg/task-rest_events.tsv", "onset\tduration\n0\t1\n")
        result = inspect_contents(archive, ["eeg_downsampled"], lambda: False)
        self.assertEqual(result["measurements"], {"eeg_downsampled": 1})
        self.assertEqual(result["fields"], {"Event tables": ["onset", "duration"]})
        self.assertNotIn("NDARAA123ABC", str(result))

    def test_headerless_participant_filter_keeps_the_first_id(self):
        resource = "eeg_250hz_participant_list"
        plan = self.app.study.plan_download(resource)
        raw = b"NDARAA123ABC\nNDARBB456DEF\n"
        audit = self.app.file_audit
        record = self.app.catalog.get(resource)

        with (
            patch("hbn_dataassistant.participant_archive.audit.fill_sizes", return_value=plan),
            patch(
                "hbn_dataassistant.research.downloads.open_public_https",
                return_value=(Response(raw, {"Content-Length": str(len(raw))}), "test"),
            ),
            patch("hbn_dataassistant.participant_archive.service.ParticipantArchive.observe_public_tables") as publish,
        ):
            audit.run([resource], authorized=True, refresh=True, max_bytes=1024, per_file_bytes=1024)
        self.assertEqual(len(publish.call_args.args[0][0]["entries"]), 2)
        fields = self.app.archive.field_tables
        fields.store(record, raw)
        self.assertEqual(fields.fields(resource), ("participant_id",))
        self.assertEqual(fields.read(resource).participants, {"NDARAA123ABC", "NDARBB456DEF"})
