"""Download progress follows verified files, unknown sizes and interrupted retries."""

from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from hbn_dataassistant.research.download_plan import DownloadFile, DownloadPlan, Location
from hbn_dataassistant.research.downloads import Downloader


class Response(BytesIO):
    """Return small chunks and optionally advertise the total length."""

    def __init__(self, path, content, length=True):
        super().__init__(content)
        self.url = "https://data.example/" + path
        self.headers = {"Content-Length": str(len(content))} if length else {}

    def geturl(self):
        return self.url

    def read1(self, size):
        return self.read(min(2, size))


class Opener:
    def __init__(self, lengths):
        self.lengths = lengths
        self.calls = []

    def open(self, request, timeout):
        name = request.full_url.rsplit("/", 1)[-1]
        self.calls.append(name)
        return Response(name, b"abcdef", self.lengths.get(name, True))


def plan(sizes):
    files = []
    for name, size in sizes.items():
        location = Location("eeg", "v1", {"kind": "http", "url": "https://data.example/" + name})
        files.append(DownloadFile(name, size, None, (location,)))
    return DownloadPlan("eeg", "v1", tuple(files), {}, ())


class DownloadProgressTest(unittest.TestCase):
    def test_sizes_discovered_at_response_and_completion(self):
        request = plan({"advertised": None, "unknown": None})
        downloader = Downloader(Opener({"unknown": False}))
        events = []
        with TemporaryDirectory() as directory:
            with patch("hbn_dataassistant.research.transfer_progress.monotonic", side_effect=range(100)):
                downloader.execute(request, directory, transfer_progress=events.append)
        begin = events[0]
        self.assertEqual(begin.files, (("advertised", None), ("unknown", None)))
        self.assertIsNone(begin.total_bytes)
        receiving = [event for event in events if event.phase == "receiving"]
        self.assertTrue(any(event.file_index == 0 and event.file_size == 6 and event.bytes_per_second
                            for event in receiving))
        self.assertTrue(all(event.total_bytes is None and event.seconds_remaining is None for event in receiving))
        done = events[-1]
        self.assertEqual((done.files_done, done.total_bytes, done.bytes_ready), (2, 12, 12))

    def test_interruption_retains_verified_files_for_retry(self):
        request = plan({"first": 6, "second": 6})
        opener = Opener({})
        downloader = Downloader(opener)
        stop = False

        def update(event):
            nonlocal stop
            if event.file_index == 1 and event.file_bytes:
                stop = True

        with TemporaryDirectory() as directory:
            folder = Path(directory)
            with self.assertRaises(InterruptedError):
                downloader.execute(request, folder, cancelled=lambda: stop, transfer_progress=update)
            self.assertEqual((folder / "first").read_bytes(), b"abcdef")
            self.assertFalse((folder / "second").exists())
            self.assertFalse(list(folder.glob(".download-*")))
            events = []
            with patch("hbn_dataassistant.research.transfer_progress.monotonic", side_effect=range(100)):
                downloader.execute(request, folder, transfer_progress=events.append)
            self.assertEqual(opener.calls, ["first", "second", "second"])
            self.assertTrue(any(event.phase == "reused" and event.bytes_ready == 6 for event in events))
            self.assertTrue(any(event.seconds_remaining is not None for event in events))
            self.assertEqual((events[-1].reused_files, events[-1].bytes_ready), (1, 12))
