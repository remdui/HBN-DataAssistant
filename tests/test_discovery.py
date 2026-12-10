import json
from pathlib import Path
import tempfile
import unittest
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

from hbn_dataassistant.api import Application, Input, SettingsStore, SnapshotConflict
from hbn_dataassistant.core.discovery import CheckResult, Observation
from hbn_dataassistant.providers import portal, s3, repository
from hbn_dataassistant.providers.urls import public_locator_url


class FixtureClient:
    def __init__(self, responses):
        self.responses = responses

    def get(self, url):
        value = self.responses[url]
        if isinstance(value, Exception):
            raise value
        return value if isinstance(value, bytes) else json.dumps(value).encode()

    def json(self, url):
        return json.loads(self.get(url))


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.app = Application(SettingsStore(Path(self.temp.name) / 'settings.json'))
        self.target = 'eeg_bids_r6'
        self.api = 'https://api.nemar.org/datasets/on005510'
        self.manifest = 'https://data.nemar.org/on005510/v1.1.0/manifest.json'

    def client(self, files=None, version='v1.1.0'):
        return FixtureClient({self.api: {'dataset': {'dataset_id': 'on005510',
                         'latest_version_doi': '10.82901/nemar.on005510.' + version}},
                         self.manifest: files if files is not None else [{'path': 'sub-01/eeg/sub-01_eeg.set', 'size_bytes': 400}]})

    def check(self, client=None, inventory=False):
        return self.app.check_updates(targets=[self.target], inventory=inventory, client=client or self.client())

    def test_offline_initialization(self):
        self.assertEqual(self.app.catalog.summary.records, 452)
        self.assertEqual(self.app.repository.observations(), [])
        self.assertEqual(len(self.app.repository.history()), 1)

    def test_preview_commit_idempotence_and_restore(self):
        repo = self.app.repository
        original = repo.active
        report = self.check()
        self.assertFalse(report.errors)
        self.assertEqual(repo.active, original)
        self.assertEqual(repo.changes(report)[0]['change'], 'added')
        updated = self.app.synchronize(report)
        self.assertNotEqual(updated, original)
        self.assertEqual(self.app.catalog.get(self.target)['version'], 'v1.0.0')
        self.assertEqual(self.app.resolve(self.target)['observations'][0]['metadata']['version'], 'v1.1.0')
        repeat = self.check()
        self.assertEqual(repo.changes(repeat)[0]['change'], 'unchanged')
        self.assertEqual(self.app.synchronize(repeat), updated)
        repo.restore(original)
        self.assertEqual(repo.observations(), [])
        self.assertEqual(repo.observations(updated)[0]['metadata']['version'], 'v1.1.0')
        self.assertEqual(len(repo.baseline(updated)['records']), 452)
        self.assertEqual(len(repo.history()), 2)

    def test_inventory_and_lightweight_check_do_not_replace_each_other(self):
        report = self.check(inventory=True)
        self.assertFalse(report.errors, report.errors)
        snapshot = self.app.synchronize(report)
        files = list(self.app.repository.files(self.target + ':files', snapshot))
        self.assertEqual(files[0]['size_bytes'], 400)
        self.assertEqual(files[0]['version_or_snapshot'], 'v1.1.0')
        self.assertEqual(files[0]['commercial_use'], 'unknown')
        self.app.synchronize(self.check(client=self.client(version='v1.2.0')))
        self.assertEqual(list(self.app.repository.files(self.target + ':files')), files)
        self.assertEqual(self.app.repository.observations()[0]['metadata']['version'], 'v1.2.0')

    def test_catalog_can_move_a_nemar_archive_and_describe_a_new_file_type(self):
        path = Path(self.temp.name) / "catalog"
        path.mkdir()
        catalog = self.app.catalog
        document = {key: catalog.section(key) for key in catalog.sections}
        manifest_id = catalog.get(self.target)["manifest_record_id"]
        document["data_types"].append({
            "id": "task_scores",
            "modality": "EEG",
            "stage": "derived",
            "grain": "participant",
            "description": "Synthetic task scores",
            "primary_file_suffixes": ["_taskscores.tsv", "_taskscores.json"],
        })
        for record in document["records"]:
            if record["id"] == manifest_id:
                record["url"] = "https://archive.example/hbn/on005510/v1.0.0/manifest.json"
            elif record["id"] == self.target:
                record["data_type_ids"].append("task_scores")
        (path / "catalog.json").write_text(json.dumps(document), encoding="utf-8")
        app = Application(runtime_dir=path / "runtime", catalog_dir=path)
        relative = "sub-NDARAA123ABC/eeg/sub-NDARAA123ABC_taskscores.tsv"
        companion = "sub-NDARBB456DEF/eeg/sub-NDARBB456DEF_taskscores.json"
        archive = "https://archive.example/hbn/on005510/v1.1.0"
        client = FixtureClient({
            self.api: {"latest_version": "v1.1.0"},
            archive + "/manifest.json": [
                {"path": relative, "size_bytes": 100},
                {"path": companion, "size_bytes": 30},
            ],
        })
        report = app.check_updates(targets=[self.target], inventory=True, client=client)
        self.assertFalse(report.errors, report.errors)
        app.synchronize(report)
        app.participants.build(targets=[self.target])
        cohort_path = path / "cohort.json"
        cohort = app.participants.select(require=["task_scores"])
        self.assertEqual(cohort.participant_ids, ("NDARAA123ABC",))
        cohort.save(cohort_path)
        plan = app.plan_download(self.target, cohort_path=cohort_path)
        self.assertEqual(plan.files[0].locations[0].locator["url"], archive + "/" + relative)
        for file in (relative, companion):
            local = path / "local" / file
            local.parent.mkdir(parents=True, exist_ok=True)
            local.write_text("synthetic", encoding="utf-8")
        app.workspace.register(Input("scores", self.target, str(path / "local"), "files", "test"))
        self.assertEqual(app.workspace.prepare().select(require_types=["task_scores"]), cohort.participant_ids)

    def test_failed_source_retains_last_observation(self):
        previous = self.app.synchronize(self.check())
        failed = self.check(FixtureClient({self.api: OSError('offline')}))
        self.assertIn(self.target, failed.errors)
        self.assertEqual(self.app.synchronize(failed), previous)
        self.assertTrue(self.app.repository.status()[0]['error'])

    def test_stale_preview_cannot_overwrite(self):
        first = self.check()
        other = self.check(client=self.client(version='v1.2.0'))
        self.app.synchronize(other)
        with self.assertRaises(SnapshotConflict):
            self.app.synchronize(first)

    def test_bad_manifest_rejected(self):
        for files in ([{'path': '../bad'}], [{'path': 'same'}, {'path': 'same'}],
                      [{'path': 'a', 'size_bytes': -1}]):
            with self.subTest(files=files):
                report = self.check(self.client(files), inventory=True)
                self.assertIn(self.target + ':files', report.errors)
                self.assertFalse(report.observations)

    def test_portal_candidates(self):
        url = self.app.catalog.section('sources')['imaging']
        page = b'''<table><tr><td>Release 12 (1/1/2027)</td><td><a href="/eeg">EEG (12 subjects)</a></td><td>MRI (11 subjects)</td><td><a href="https://nemar.org/dataset/on123456">EEG (10 subjects)</a></td></tr></table>'''
        report = self.app.check_updates(targets=['portal'], client=FixtureClient({url: page}))
        self.assertFalse(report.errors, report.errors)
        self.assertEqual(report.observations[0].metadata['new_release_candidates'], ['12'])
        self.assertEqual(report.observations[0].metadata['releases']['12']['modalities']['eeg_native']['reported_subjects'], 12)
        self.app.synchronize(report)
        self.assertEqual(self.app.catalog.summary.records, 452)

    def test_transaction_rolls_back_invalid_file(self):
        repo = self.app.repository
        base = repo.active
        good = self.check().observations[0]
        bad = Observation('bad', 'nemar', self.target, 'https://example.org', {'version': 'v1.2.0'},
                          [{'relative_path': '../invalid', 'locator': {'kind': 'http', 'url': 'https://example.org/a'}}])
        with self.assertRaises(ValueError):
            repo.apply(CheckResult(base, self.app.catalog.fingerprint, [good, bad]))
        self.assertEqual(repo.active, base)
        self.assertEqual(repo.observations(), [])

    def test_documentation_links_are_review_candidates(self):
        url = self.app.catalog.section('sources')['pheno_protocol']
        page = b'<a href="File/new.xlsx">Assessment dictionary</a>'
        report = self.app.check_updates(targets=['source:pheno_protocol'], client=FixtureClient({url: page}))
        self.assertFalse(report.errors, report.errors)
        self.assertTrue(report.observations[0].metadata['review_required'])
        self.assertTrue(report.observations[0].metadata['unregistered_links'][0].endswith('new.xlsx'))

    def test_cancelled_check_does_not_commit(self):
        before = self.app.repository.active
        with self.assertRaises(InterruptedError):
            self.app.check_updates(targets=[self.target], client=self.client(), cancelled=lambda: True)
        self.assertEqual(self.app.repository.active, before)

    def test_unsupported_target(self):
        report = self.app.check_updates(targets=['loris'], client=FixtureClient({}))
        self.assertIn('loris', report.errors)


class S3Tests(unittest.TestCase):
    def test_configured_regional_bucket_is_used_for_listing_and_download(self):
        bucket_url = "https://example-hbn.s3.eu-west-1.amazonaws.com/"
        listing = (
            '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
            "<IsTruncated>false</IsTruncated><Contents><Key>release/table.csv</Key>"
            '<Size>5</Size><ETag>"abc"</ETag><LastModified>2026-01-01T00:00:00Z</LastModified>'
            "</Contents></ListBucketResult>"
        ).encode()
        client = FixtureClient({bucket_url + "?list-type=2&prefix=release%2F&encoding-type=url": listing})
        with patch("hbn_dataassistant.providers.urls._provider_settings", return_value={
            "s3": {"public_buckets": {"example-hbn": "eu-west-1"}}
        }):
            _, files = s3.discover(client, "s3://example-hbn/release/", inventory=True)
            self.assertEqual(public_locator_url(files[0]["locator"]), bucket_url + "release/table.csv")
            with self.assertRaisesRegex(ValueError, "Unrecognized HBN S3 bucket"):
                s3.discover(client, "s3://unapproved-bucket/release/", inventory=True)

    def test_pagination_and_etag(self):
        class Client:
            def get(self, url):
                token = parse_qs(urlsplit(url).query).get('continuation-token')
                key = 'b' if token else 'a'
                more = '<IsTruncated>false</IsTruncated>' if token else '<IsTruncated>true</IsTruncated><NextContinuationToken>next</NextContinuationToken>'
                return (f'<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">{more}'
                        f'<Contents><Key>data/HBN/{key}.csv</Key><Size>5</Size><ETag>"abc"</ETag>'
                        '<LastModified>2026-01-01T00:00:00Z</LastModified></Contents></ListBucketResult>').encode()
        metadata, files = s3.discover(Client(), 's3://fcp-indi/data/HBN/', True)
        self.assertEqual(metadata['object_count'], 2)
        self.assertEqual([f['relative_path'] for f in files], ['a.csv', 'b.csv'])
        self.assertNotIn('sha256', files[0])
        with self.assertRaises(ValueError):
            s3.discover(Client(), 's3://fcp-indi/data/HBN/', True, max_pages=1)

    def test_git_tree_scope(self):
        api = 'https://api.github.com/repos/ReproBrainChart/HBN_BIDS'
        sha = 'a' * 40
        client = FixtureClient({api: {'private': False, 'default_branch': 'main'},
                                api + '/commits/main': {'sha': sha},
                                api + '/git/trees/' + sha + '?recursive=1': {'truncated': False, 'tree': [
                                    {'path': 'sub-01', 'type': 'commit', 'sha': 'b'*40},
                                    {'path': 'README', 'type': 'blob', 'size': 100}]}})
        meta, files = repository.discover(client, 'https://github.com/ReproBrainChart/HBN_BIDS.git', True)
        self.assertEqual(meta['submodules'][0]['path'], 'sub-01')
        self.assertNotIn('size_bytes', files[0])
