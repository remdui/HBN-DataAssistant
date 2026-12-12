"""Verify bounded inspection, offline estimates and metadata without raw data."""

import io
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.error import URLError
from zipfile import ZipFile

from hbn_dataassistant.api import Application
from hbn_dataassistant.participant_archive.audit import file_key
from hbn_dataassistant.participant_archive.audit.content import inspect_contents
from hbn_dataassistant.participant_archive.audit.repository_sizes import RepositorySizes, path_key
from hbn_dataassistant.research.download_plan import DownloadFile, DownloadPlan, Location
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

    def test_pinned_git_sizes_follow_relative_links_only_within_the_tree(self):
        from scripts.bundle_repository_sizes import _relative_sizes

        links = [
            {"path": "anat/link.nii.gz", "sha": "direct"},
            {"path": "other/link.nii.gz", "sha": "second"},
            {"path": "unsafe", "sha": "outside"},
            {"path": "cycle", "sha": "cycle"},
        ]
        relative = {
            "direct": "original.nii.gz", "second": "../anat/link.nii.gz",
            "outside": "../unknown.nii.gz", "cycle": "cycle",
        }
        ordinary = [{"path": "anat/original.nii.gz", "sha": "data"}]
        self.assertEqual(
            _relative_sizes(links, relative, {}, ordinary, {"data": 4200}),
            {"anat/link.nii.gz": 4200, "other/link.nii.gz": 4200},
        )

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

    def test_annex_sizes_apply_only_to_the_bundled_revision(self):
        record_id = "rbc_freesurfer"
        path = "freesurfer/sub-example/sub-example_regionsurfacestats.tsv"
        size = 12345
        metadata = {
            "commit": "a" * 40, "known_files": 1,
            "repository": self.app.catalog.get(record_id)["url"],
        }
        bundled = RepositorySizes(metadata, path_key(path) + size.to_bytes(8, "big"))
        location = Location(
            record_id, metadata["commit"], {"kind": "repository", "commit": metadata["commit"]},
            repository_url=metadata["repository"],
        )
        files = tuple(
            DownloadFile(name, None, None, (location,)) for name in (
                path, "freesurfer/not-a-file.tsv",
            )
        )
        request = DownloadPlan(record_id, metadata["commit"], files, {}, ())
        with (
            patch("hbn_dataassistant.participant_archive.audit.repository_sizes.size_metadata", return_value=metadata),
            patch("hbn_dataassistant.participant_archive.audit.repository_sizes.published_sizes", return_value=bundled),
        ):
            estimate = self.app.study.estimate_download(request, self.root / "output")
            self.assertEqual(estimate["known_download_bytes"], size)
            self.assertEqual(estimate["unknown_download_files"], 1)
            revised = replace(request, version="another-commit")
            self.assertEqual(self.app.study.estimate_download(revised, self.root)["unknown_download_files"], 2)

    def test_actual_download_updates_advisory_size_and_preserves_receipt_reuse(self):
        plan = self.app.study.plan_download(METADATA)
        destination = self.root / "download"
        before = self.app.study.estimate_download(plan, destination)
        self.assertGreater(before["known_download_bytes"], 11)
        progress = []
        with patch("hbn_dataassistant.research.downloads.open_public_https", return_value=(
            Response(b"actual data", {"Content-Length": "11"}), "test",
        )):
            self.app.study.transfer(
                plan, destination, authorized=True, remember=True, transfer_progress=progress.append,
            )
        self.assertEqual(progress[0].total_bytes, before["known_download_bytes"])
        self.assertEqual(progress[-1].total_bytes, 11)
        self.assertEqual(self.app.study.estimate_download(plan, self.root / "new")["known_download_bytes"], 11)
        self.assertEqual(self.app.study.estimate_download(plan, destination)["reusable_files"], 1)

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

    def test_large_zip_is_counted_with_ranges_and_keeps_paths_local(self):
        record_id = "eeg_bdf_r1_mini"
        stream = io.BytesIO()
        name = "sub-NDARAA123ABC/eeg/signal.bdf"
        with ZipFile(stream, "w") as archive:
            archive.writestr(name, b"0" * (256 * 1024))
        data = stream.getvalue()
        plan = self.app.study.plan_download(record_id)
        planned = replace(plan, files=(replace(plan.files[0], size=len(data)),))

        def partial(request, **_):
            start, end = map(int, request.get_header("Range").removeprefix("bytes=").split("-"))
            response = Response(data[start:end + 1], {
                "Content-Range": f"bytes {start}-{end}/{len(data)}", "ETag": '"release"',
            })
            response.status = 206
            return response, "test"

        audit = self.app.file_audit
        with (
            patch("hbn_dataassistant.participant_archive.audit.fill_sizes", return_value=planned),
            patch("hbn_dataassistant.participant_archive.audit.remote.open_public_https", side_effect=partial),
        ):
            result = audit.run([record_id], authorized=True, refresh=True, max_bytes=4096, per_file_bytes=4096)
        inspected, = result["results"]
        self.assertEqual(inspected["status"], "metadata_inspected")
        self.assertLess(result["downloaded_bytes"], 4096)
        self.assertEqual(inspected["observation"]["size_bytes"], len(data))
        self.assertEqual(inspected["observation"]["members"], 1)
        self.assertNotIn(name, str(inspected))
        self.assertEqual(audit.store.members(record_id, file_key(plan.files[0]))[0][:2], [name, 256 * 1024])

    def test_batch_zip_headers_validate_multipart_ranges_and_member_crc(self):
        from zipfile import ZIP_DEFLATED
        from hbn_dataassistant.participant_archive.audit.remote import RangeReader
        from scripts.audit_zip_headers import fetch_group, table_windows, unpack_member

        source = io.BytesIO()
        with ZipFile(source, "w", compression=ZIP_DEFLATED) as archive:
            archive.writestr("first.tsv", "onset\tduration\n0\t1\n")
            archive.writestr("recording.bdf", b"unrequested signal bytes")
            archive.writestr("second.tsv", "onset\ttrial_type\n1\trest\n")
        raw = source.getvalue()
        with ZipFile(source) as archive:
            group = list(table_windows(archive))
        self.assertEqual(len(group), 2)
        locator = Location("test", "test", {"kind": "http", "url": "https://data.example/file"})
        reader = RangeReader(locator, len(raw), 16_384, lambda: False)
        reader.etag = '"release"'
        body = b""
        for info, (start, end) in group:
            body += f"--marker\r\nContent-Range: bytes {start}-{end}/{len(raw)}\r\n\r\n".encode()
            body += raw[start:end + 1] + b"\r\n"
        body += b"--marker--\r\n"
        response = Response(body, {
            "ETag": reader.etag, "Content-Type": "multipart/byteranges; boundary=marker",
        })
        response.status = 206
        with patch("scripts.audit_zip_headers.open_public_https", return_value=(response, "test")):
            result = [(info.filename, unpack_member(info, chunk).readline())
                      for info, chunk in fetch_group(reader, group)]
        self.assertEqual(result, [("first.tsv", b"onset\tduration\n"), ("second.tsv", b"onset\ttrial_type\n")])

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
            stream.writestr("__MACOSX/._participant-list.csv", b"\x00\x05\x16\x07\xff")
            stream.writestr("participant-list.csv", "NDARAA123ABC\nNDARBB456DEF\n")
        result = inspect_contents(archive, ["eeg_downsampled"], lambda: False)
        self.assertEqual(result["measurements"], {"eeg_downsampled": 1})
        self.assertEqual(result["fields"], {"Event tables": ["onset", "duration"]})
        self.assertEqual(result["header_failures"], 0)
        self.assertEqual(result["headerless_tables"], 1)
        self.assertEqual(result["resource_forks"], 1)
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
