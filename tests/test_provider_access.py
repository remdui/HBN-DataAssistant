"""Exercise provider sessions and coverage without real credentials."""

from contextlib import contextmanager
import gzip
import json
from http.cookiejar import Cookie
import io
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError
from urllib.request import Request

from hbn_dataassistant.api import Application
from hbn_dataassistant.providers.nitrc import (
    ACCOUNT,
    DASHBOARD,
    LOGIN,
    NITRC_PASSWORD_ENV,
    NITRC_USERNAME_ENV,
    SESSION_KEY,
    SERVICE,
    SessionStatus,
    Archive,
    NitrcSession,
    _AccountRedirects,
    _archives,
    _parse,
)
from hbn_dataassistant.research.access import access_gaps
from hbn_dataassistant.research.downloads import Downloader
from hbn_dataassistant.research import Input

A = "NDARAB683CYD"
B = "NDARAC296UCB"
FORM = b"""<form method="post" action="/account/login.php/">
<input name="form_loginname"><input name="form_pw"></form>"""
DASH = b'<a href="/account/logout.php">Log Out</a>'
MEMBER = DASH + b'<h2>My Projects</h2><a href="/projects/fcon_1000/">FCP</a>'
ARCHIVE = f"""<input type="checkbox" name="file1"
 value="https://fcp-indi.s3.amazonaws.com/data/Archives/HBN/MRI/Site-CBIC/sub-{A}.tar.gz">""".encode()


class Store:
    def __init__(self):
        self.items = {}

    def set_password(self, service, key, value):
        self.items[service, key] = value

    def get_password(self, service, key):
        return self.items.get((service, key))

    def delete_password(self, service, key):
        del self.items[service, key]


class SessionTests(unittest.TestCase):
    def test_headless_release_reports_missing_credentials(self):
        with TemporaryDirectory() as temporary, patch.dict(os.environ, clear=True):
            app = Application(runtime_dir=temporary)
            app.nitrc._store_factory = lambda: None
            with self.assertRaisesRegex(ValueError, f"{NITRC_USERNAME_ENV} and {NITRC_PASSWORD_ENV}"):
                app.study.release_participants("nitrc_mri_r11")
            os.environ[NITRC_USERNAME_ENV] = "example-user"
            with self.assertRaisesRegex(ValueError, f"set {NITRC_PASSWORD_ENV}"):
                app.study.release_participants("nitrc_mri_r11")

    def test_headless_release_uses_environment_without_saving_session(self):
        with TemporaryDirectory() as temporary:
            app = Application(runtime_dir=temporary)
            session = app.nitrc
            store = Store()
            session._store_factory = lambda: store
            opener = Mock()
            opener.open.return_value = io.BytesIO(ARCHIVE)
            credentials = {NITRC_USERNAME_ENV: "example-user", NITRC_PASSWORD_ENV: "example-pass"}
            with (
                patch.dict(os.environ, credentials),
                patch.object(session, "_open", side_effect=lambda *a, **kw: io.BytesIO(FORM)) as login,
                patch.object(session, "_verify", return_value="project_confirmed"),
                patch.object(session, "_opener_factory", return_value=opener),
            ):
                self.assertEqual(app.study.release_participants("nitrc_mri_r11"), (A,))
            self.assertIn(b"form_loginname=example-user", login.call_args.kwargs["data"])
            self.assertIn(b"form_pw=example-pass", login.call_args.kwargs["data"])
            self.assertEqual(session.status, SessionStatus("project_confirmed"))
            self.assertIsNone(store.get_password(SERVICE, SESSION_KEY))

    def test_outage_and_unexpected_login_page_preserve_saved_session(self):
        store = Store()
        store.set_password(SERVICE, SESSION_KEY, "[]")
        session = NitrcSession(store_factory=lambda: store)
        offline = URLError(TimeoutError())
        outage = HTTPError(DASHBOARD, 503, "Service Unavailable", {}, None)
        for error, notice in ((offline, "Could not reach"), (outage, "HTTP 503")):
            with self.subTest(notice=notice), patch.object(session, "_open", side_effect=error):
                status = session.restore()
                self.assertEqual(status.state, "unavailable")
                self.assertTrue(status.remembered)
                self.assertIn(notice, status.notice)
                self.assertEqual(store.get_password(SERVICE, SESSION_KEY), "[]")
        maintenance = io.BytesIO(b"<h1>Maintenance</h1>")
        maintenance.geturl = lambda: LOGIN
        with patch.object(session, "_open", return_value=maintenance):
            self.assertEqual(session.restore().state, "unavailable")
            self.assertEqual(store.get_password(SERVICE, SESSION_KEY), "[]")

    def test_browser_verification_preserves_saved_session(self):
        store = Store()
        store.set_password(SERVICE, SESSION_KEY, "[]")
        session = NitrcSession(store_factory=lambda: store)

        def challenge(url, *, data=None):
            self.assertIsNone(data)
            response = io.BytesIO(b'<script type="application/json" id="anubis_challenge">{}</script>')
            response.geturl = lambda: url
            return response

        with patch.object(session, "_open", side_effect=challenge):
            for status in (session.restore(), session.sign_in("researcher", "example")):
                self.assertEqual(status.state, "unavailable")
                self.assertTrue(status.browser_required)
                self.assertTrue(status.remembered)
                self.assertIn("browser verification", status.notice)
            self.assertEqual(store.get_password(SERVICE, SESSION_KEY), "[]")

    def test_remember_restore_expire_and_remove_session(self):
        store = Store()
        session = NitrcSession(store_factory=lambda: store)
        cookie = Cookie(
            0,
            "Session",
            "synthetic-token",
            None,
            False,
            ".nitrc.org",
            True,
            True,
            "/",
            True,
            True,
            None,
            True,
            None,
            None,
            {},
        )

        @contextmanager
        def provider(url, *, data=None):
            if data is not None:
                self.assertIn(b"form_pw=example-password", data)
                self.assertIn(b"return_to=%2Fmy%2F", data)
                session._jar.set_cookie(cookie)
            response = io.BytesIO(FORM if url == LOGIN else MEMBER)
            response.geturl = lambda: url
            with response:
                yield response

        with patch.object(session, "_open", side_effect=provider):
            result = session.sign_in("example", "example-password")
        self.assertEqual(result.state, "project_confirmed")
        self.assertTrue(result.remembered)
        self.assertNotIn("example-password", store.get_password(SERVICE, SESSION_KEY))
        other = NitrcSession(store_factory=lambda: store)
        with patch.object(other, "_open", side_effect=provider):
            self.assertEqual(other.restore(), result)
        self.assertEqual(other.sign_out().state, "signed_out")
        self.assertIsNone(store.get_password(SERVICE, SESSION_KEY))
        with patch.object(session, "_open", side_effect=provider):
            session.sign_in("example", "example-password")
        with patch.object(other, "_verify", return_value="signed_out"):
            status = other.restore()
            self.assertEqual(status.state, "signed_out")
            self.assertIn("Sign in again", status.notice)
        self.assertIsNone(store.get_password(SERVICE, SESSION_KEY))

    def test_revocation_removes_inventory_and_failed_signout_can_be_retried(self):
        store = Store()
        store.set_password(SERVICE, SESSION_KEY, "synthetic-cookie")
        session = NitrcSession(store_factory=lambda: store)
        session.status = SessionStatus("project_confirmed", True)
        session.inventories["nitrc_mri_r11"] = (Archive(A, "example"),)
        with patch.object(session, "_verify", return_value="project_unconfirmed"):
            self.assertEqual(session._refresh(remembered=True).state, "project_unconfirmed")
        self.assertEqual(session.inventories, {})
        with patch.object(store, "delete_password", side_effect=OSError("Locked")):
            with self.assertRaises(OSError):
                session.sign_out()
        self.assertEqual(session.status, SessionStatus("signed_out", True))
        self.assertEqual(session.sign_out(), SessionStatus("signed_out"))
        self.assertIsNone(store.get_password(SERVICE, SESSION_KEY))

    def test_dashboard_distinguishes_sign_in_from_project_access(self):
        session = NitrcSession()

        for url, body, state in (
            (DASHBOARD, DASH, "project_unconfirmed"),
            (LOGIN, FORM, "signed_out"),
            (DASHBOARD, MEMBER, "project_confirmed"),
        ):
            with self.subTest(state=state), patch.object(session, "_open") as opener:
                response = io.BytesIO(body)
                response.geturl = lambda: url
                opener.return_value = response
                self.assertEqual(session._verify(), state)

    def test_account_redirects_refuse_downgrade_and_other_hosts(self):
        redirect = _AccountRedirects()
        for target in (
            "http://www.nitrc.org/my/",
            "https://example.org/my/",
            "https://www.nitrc.org.evil.example/my/",
        ):
            with self.subTest(target=target), self.assertRaises(URLError):
                redirect.redirect_request(Request(LOGIN), None, 302, "", {}, target)
        with self.assertRaises(URLError):
            redirect.redirect_request(
                Request(LOGIN, data=b"secret"), None, 307, "", {}, ACCOUNT + "/my/"
            )

    def test_archive_listing_accepts_only_reviewed_host_and_modality(self):
        suspicious = ARCHIVE.replace(b"fcp-indi.s3.amazonaws.com", b"example.org")
        signed = ARCHIVE.replace(b".tar.gz", b".tar.gz?token=example")
        data = ARCHIVE + ARCHIVE + suspicious + signed
        records = _archives(_parse(io.BytesIO(data)), "MRI")
        self.assertEqual(records, (Archive(A, f"data/Archives/HBN/MRI/Site-CBIC/sub-{A}.tar.gz"),))
        self.assertEqual(_archives(_parse(io.BytesIO(data)), "EEG"), ())

    def test_signed_in_session_can_check_supported_release_without_dashboard_membership(self):
        with TemporaryDirectory() as temporary:
            app = Application(runtime_dir=temporary)
            session = app.nitrc
            session.status = SessionStatus("project_unconfirmed")
            opener = Mock()
            opener.open.return_value = io.BytesIO(ARCHIVE)
            with patch.object(session, "_verify", return_value="project_unconfirmed"):
                with patch.object(session, "_opener_factory", return_value=opener):
                    self.assertEqual(app.study.release_participants("nitrc_mri_r11"), (A,))
            self.assertEqual(session.status.state, "project_unconfirmed")
            self.assertIn("nitrc_mri_r11", session.inventories)


class CoverageTests(unittest.TestCase):
    def test_reviewed_release_transfers_only_matched_archives(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            app = Application(runtime_dir=root)
            record = app.catalog.get("nitrc_mri_r11")
            cohort = Mock(participant_ids=(A,), snapshots={})
            cohort.index.repository.catalog = app.catalog
            archives = _archives(_parse(io.BytesIO(ARCHIVE)), "MRI") + (
                Archive(B, f"data/Archives/HBN/MRI/Site-CBIC/sub-{B}.tar.gz"),
            )
            with (
                patch.dict(os.environ, clear=True),
                patch.object(app.nitrc, "restore"),
                self.assertRaisesRegex(ValueError, "Sign in"),
            ):
                app.study.plan_download(record["id"], cohort=cohort)
            payload = gzip.compress(b"example")
            with patch.object(app.nitrc, "discover_release", return_value=archives):
                with patch("hbn_dataassistant.providers.nitrc.open_public_https") as head:
                    def metadata(*args, **kwargs):
                        response = io.BytesIO()
                        response.headers = {"Content-Length": str(len(payload))}
                        return response, "standard"

                    head.side_effect = metadata
                    request = app.study.plan_download(record["id"], cohort=cohort)
                    self.assertEqual(
                        app.study.plan_download(record["id"], participant_ids=[A]), request
                    )
                    self.assertEqual(head.call_count, 2)
                    for call in head.call_args_list:
                        self.assertEqual(call.args[0].get_method(), "HEAD")
                        self.assertIsNone(call.args[0].get_header("Cookie"))
                self.assertEqual(request.participants, (A,))
                self.assertEqual(len(request.files), 1)
                self.assertEqual(request.files[0].size, len(payload))
                with patch("hbn_dataassistant.providers.nitrc.open_public_https", side_effect=URLError("offline")):
                    unsized = app.study.plan_download(record["id"], cohort=cohort)
                self.assertIsNone(unsized.files[0].size)
                response = io.BytesIO(payload)
                response.headers = {"Content-Type": "application/gzip"}
                response.geturl = lambda: "https://fcp-indi.s3.amazonaws.com/example"
                opener = Mock()
                opener.open.return_value = response
                destination = app.study.transfer(
                    request, root / "gated", authorized=True, downloader=Downloader(opener=opener)
                )
                self.assertEqual((destination / request.files[0].path).read_bytes(), payload)
                urllib_request = opener.open.call_args.args[0]
                self.assertIsNone(urllib_request.get_header("Cookie"))
                receipt = json.loads((destination / ".hbn-download.json").read_text())
                self.assertEqual(receipt["participants"], [A])
                opener.reset_mock()
                app.study.transfer(unsized, destination, authorized=True, downloader=Downloader(opener=opener))
                opener.open.assert_not_called()
            with patch.object(app.nitrc, "discover_release", return_value=archives[:1]):
                with self.assertRaisesRegex(ValueError, "listing changed"):
                    app.study.transfer(request, root / "stale", authorized=True)

    def test_release_total_is_separate_from_selected_cohort_and_export(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            app = Application(runtime_dir=root)
            rows = access_gaps(app, participants=(A, B))

            def release(rows):
                return next(row for row in rows if row["record_id"] == "nitrc_mri_r11")

            self.assertEqual(release(rows)["provider_reported_release_participants"], 459)
            self.assertIsNone(release(rows)["observed_cohort_participants"])
            app.nitrc.public_membership["nitrc_mri_r11"] = frozenset((A,))
            self.assertEqual(
                release(access_gaps(app, participants=(A, B)))["observed_cohort_participants"], 1
            )
            path = root / "assessments.csv"
            path.write_text(f"Identifiers,Score\n{A},1\n", encoding="utf-8")
            instrument = next(
                row["id"]
                for row in app.catalog.search(access="dua_and_loris_account")
                if row.get("loris_instrument")
            )
            item = Input("assessments", instrument, str(path), "table", "approved", "Identifiers")
            app.workspace.register(item)
            local = app.study.prepare()
            local_rows = access_gaps(app, participants=(A, B), prepared=local)
            row = next(row for row in local_rows if row["record_id"] == instrument)
            self.assertEqual(row["observed_cohort_participants"], 1)
            self.assertEqual(row["observed_count_source"], "loaded_local_table")
            output = app.study.save(app.study.select(local), root / "study")
            provenance = json.loads((output / "provenance.json").read_text())
            self.assertEqual(provenance["access_coverage"], [])
            partial = access_gaps(app, participants=(A, B), prepared=local, record_ids=(instrument,))
            self.assertEqual([gap["record_id"] for gap in partial], [instrument])
            generic = Input("phenotype", "loris", str(path), "table", "approved", "Identifiers")
            loaded = app.study.prepare(inputs=[generic])
            row, = access_gaps(app, participants=(A, B), prepared=loaded, record_ids=("loris",))
            self.assertEqual(row["reason"], "local_csv_loaded_check_instruments")
            self.assertEqual(row["observed_cohort_participants"], 1)
            record = app.catalog.get("nitrc_mri_r11")
            self.assertTrue(app.nitrc.supports_release(record))
            self.assertFalse(
                app.nitrc.supports_release(dict(record, target_url="https://example.org"))
            )


if __name__ == "__main__":
    unittest.main()
