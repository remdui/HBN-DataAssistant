"""Research workflow tests with synthetic participants and files."""
import csv
import hashlib
from dataclasses import replace
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.error import URLError
import tarfile

from hbn_dataassistant.api import Application, Catalog, Input, Filter, export
from hbn_dataassistant.core.distributions import preferred_sources
from hbn_dataassistant.core.discovery import CheckResult, Observation
from hbn_dataassistant.core.source_plan import partition_listing, s3_groups
from hbn_dataassistant.research.downloads import Downloader, DownloadFile, DownloadPlan, Location, direct_file_plan, is_public_file, plan, table_plan
from hbn_dataassistant.research.freesurfer import parse_stats, read_freesurfer
from hbn_dataassistant.research.rbc import read_rbc
from hbn_dataassistant.research.tables import read_table

A = 'NDARAA123ABC'
B = 'NDARBB456DEF'
C = 'NDARCC789GHI'
ASEG = '''# Measure EstimatedTotalIntraCranialVol, eTIV, Estimated Total Intracranial Volume, 1200000, mm^3
# ColHeaders Index SegId NVoxels Volume_mm3 StructName
1 17 100 120.5 Left-Hippocampus
2 53 101 121.5 Right-Hippocampus
'''
APARC = '''# ColHeaders StructName NumVert SurfArea GrayVol ThickAvg
bankssts 10 20 30 2.5
'''


class ResearchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.app = Application(runtime_dir=self.root / 'runtime')
        self.workspace = self.app.workspace

    def file(self, relative, content):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')
        return path

    def test_workspace_merge_and_raw_export(self):
        demographic = self.file('demographics.csv', f'ID,Age,Sex,IQ\n{A},12,F,110\n{B},15,M,-999\n{C},7,F,90\n')
        self.file(f'fs/sub-{A}/stats/aseg.stats', ASEG)
        self.file(f'fs/sub-{B}/stats/aseg.stats', ASEG)
        self.file(f'mri/sub-{A}/anat/sub-{A}_T1w.nii.gz', 'synthetic image')
        self.file(f'mri/sub-{B}/anat/sub-{B}_T1w.json', 'sidecar only')
        self.workspace.register(Input('demo', 'loris', str(demographic), 'table', 'r11', 'ID', ('-999',)))
        self.workspace.register(Input('fs', 'rbc_freesurfer', str(self.root / 'fs'), 'freesurfer', 'v6'))
        self.workspace.register(Input('mri', 'pod2_curated', str(self.root / 'mri'), 'files', 'v1'))
        data = self.workspace.prepare()
        self.assertEqual(data.select(), (A, B, C))
        self.assertEqual(data.select(require_types=['t1w']), (A,))
        ids = data.select(require=['fs', 'mri'], filters=[Filter('demo', 'IQ', 'present'), Filter('demo', 'Age', '>=', '8')])
        self.assertEqual(ids, (A,))
        destination = export(data, ids, self.root / 'output', merge=True)
        with (destination / 'measurements.csv').open() as stream:
            row = next(csv.DictReader(stream))
        self.assertEqual(row['participant_id'], A)
        self.assertEqual(row['demo.IQ'], '110')
        self.assertEqual(row['fs.aseg.Left-Hippocampus.volume_mm3'], '120.5')
        self.assertEqual(row['fs.aseg.global.eTIV.volume_mm3'], '1200000.0')
        self.assertEqual(len(list((destination / 'files').rglob('*.nii.gz'))), 1)
        self.assertFalse(any(B in str(path) for path in destination.rglob('*')))
        self.assertIn('sha256', json.loads((destination / 'provenance.json').read_text())['table_provenance']['demo'])
        self.assertEqual(self.workspace.prepare(['demo']).select(), (A,B,C))

    def test_repeated_rows_filter_and_join(self):
        path = self.file('visits.csv', f'ID,Age,IQ\n{A},9,110\n{A},15,90\n{B},15,110\n')
        self.workspace.register(Input('visits', 'loris', str(path), 'table', 'r11', 'ID'))
        data = self.workspace.prepare()
        self.assertEqual(data.select(filters=[Filter('visits','Age','>=','10'), Filter('visits','IQ','>=','100')]), (B,))
        with self.assertRaisesRegex(ValueError, 'repeated rows'):
            export(data, (A,), self.root / 'invalid', merge=True)
        self.assertFalse((self.root / 'invalid').exists())
        export(data, (A,), self.root / 'separate')
        with (self.root / 'separate' / 'visits.csv').open() as stream:
            self.assertEqual(len(list(csv.DictReader(stream))), 2)

    def test_missing_and_cancellation(self):
        path = self.file('demo.csv', f'ID,Age\n{A},-999\n{B},12\n')
        self.workspace.register(Input('demo', 'loris', str(path), 'table', 'r11', 'ID', ('-999',)))
        data = self.workspace.prepare()
        self.assertEqual(data.select(filters=[Filter('demo','Age','missing')]), (A,))
        self.assertEqual(data.select(filters=[Filter('demo','Age','!=','12')]), ())
        with self.assertRaises(InterruptedError):
            export(data, (A,), self.root / 'cancelled', cancelled=lambda: True)
        self.assertFalse((self.root / 'cancelled').exists())
        with self.assertRaises(InterruptedError):
            self.workspace.prepare(cancelled=lambda: True)

    def test_editing_table_setup_preserves_the_original_csv(self):
        source = self.file("scores.csv", f"ID,Score\n{A},-999\n{B},12\n")
        original = source.read_bytes()
        item = Input("scores", "loris", str(source), "table", "r11", "ID")
        self.workspace.register(item)
        with self.assertRaisesRegex(ValueError, "ID column"):
            self.workspace.update_table(replace(item, id_column="wrong"))
        self.assertEqual(self.workspace.inputs(), [item])
        self.workspace.update_table(replace(item, missing_codes=("-999",)))
        self.assertEqual(self.workspace.prepare().select(filters=[Filter("scores", "Score", "missing")]), (A,))
        self.assertEqual(source.read_bytes(), original)

    def test_bad_ids_and_reserved_names(self):
        path = self.file('wrong.csv','ID,Age\nP1,12\n')
        with self.assertRaises(ValueError):
            read_table(path,'ID')
        with self.assertRaises(ValueError):
            Input('participants','loris',str(path),'table','r11','ID')

    def test_public_availability_table_documents_unresolved_rows(self):
        path = self.file("availability.csv", f"Identifier,Age\n{A},12\nNDARAB123CD,13\n")
        self.workspace.register(Input("availability", "metadata_r11_1", str(path), "table", "11.1", "Identifier"))
        with self.assertRaisesRegex(ValueError, "unresolved identifier"):
            self.workspace.register(Input("clinical", "loris", str(path), "table", "11.1", "Identifier"))

        data = self.workspace.prepare()
        self.assertEqual(data.select(), (A,))
        self.assertEqual(data.tables["availability"].provenance["rows_without_hbn_id"], 1)

    def test_published_diffusion_qc_documents_unresolved_rows(self):
        table = self.file("participants.tsv", f"subject_id\texpert_qc_score\nsub-{A}\t0.85\nsub-unknown\t0.2\n")
        self.workspace.register(Input("diffusion_qc", "pod2_qc_table", str(table), "table", "published", "subject_id"))
        with self.assertRaisesRegex(ValueError, "unresolved identifier"):
            self.workspace.register(Input("clinical_qc", "loris", str(table), "table", "reviewed", "subject_id"))
        prepared = self.workspace.prepare().tables["diffusion_qc"]
        self.assertEqual(prepared.participants, {A})
        self.assertEqual(prepared.provenance["rows_without_hbn_id"], 1)

    def test_freesurfer_archive_and_repeated_outputs(self):
        folder = self.root / 'fs'
        folder.mkdir()
        for session in ('01','02'):
            path = folder / f'sub-{A}_ses-{session}_freesurfer.tar.xz'
            with tarfile.open(path,'w:xz') as archive:
                for name, text in [('aseg.stats',ASEG),('lh.aparc.stats',APARC)]:
                    raw = text.encode()
                    info = tarfile.TarInfo(f'sub-{A}_ses-{session}/stats/{name}')
                    info.size = len(raw)
                    archive.addfile(info,io.BytesIO(raw))
        table = read_freesurfer(folder)
        self.assertEqual(len(table.rows), 2)
        self.assertEqual(table.rows[0]['lh.aparc.bankssts.thickness_mm'], 2.5)
        self.assertFalse(any(folder.rglob('*.stats')))
        with self.assertRaises(ValueError):
            parse_stats('# ColHeaders StructName GrayVol\nbankssts nan','lh.aparc.stats')

    def test_rbc_precomputed_tables(self):
        folder = f'rbc/sub-{A}_ses-01'
        self.file(f'{folder}/sub-{A}_ses-01_brainmeasures.tsv', f'subject_id\tsession_id\teTIV\nsub-{A}\tses-01\t1200000\n')
        self.file(
            'rbc/sub-123/sub-123_brainmeasures.tsv', 'subject_id\tsession_id\teTIV\nsub-123\tses-01\t1200000\n',
        )
        self.file(f'{folder}/sub-{A}_ses-01_regionsurfacestats.tsv', f'subject_id\tsession_id\tatlas\themisphere\tStructName\tGrayVol\tSurfArea\tThickAvg\nsub-{A}\tses-01\taparc\tlh\tbankssts\t30\t20\t2.5\n')
        table = read_rbc(self.root / 'rbc')
        self.assertEqual(len(table.rows), 1)
        self.assertEqual(table.rows[0]['aparc.lh.bankssts.volume_mm3'], 30)
        self.assertEqual(table.rows[0]['brain.eTIV'], '1200000')
        self.assertEqual(table.rows[0]['session_id'], 'ses-01')
        self.assertEqual(table.provenance['files_without_hbn_id'], 1)

    def test_rbc_surface_measures_and_repeated_runs_are_retained(self):
        folder = f"rbc/sub-{A}/ses-01"
        for run, area in (("01", 20), ("02", 25)):
            stem = f"sub-{A}_ses-01_run-{run}"
            self.file(
                f"{folder}/{stem}_regionsurfacestats.tsv",
                "subject_id\tsession_id\tatlas\themisphere\tStructName\tGrayVol\tSurfArea"
                "\tThickAvg\tThickStd\tFoldInd\tMean_piallgi\tSegId\n"
                f"sub-{A}\t\taparc\tlh\tbankssts\t30\t{area}\t2.5\t0.4\t0\t1.7\t4\n",
            )
            self.file(
                f"{folder}/{stem}_brainmeasures.tsv",
                f"subject_id\tsession_id\teTIV\nsub-{A}\tses-01\t1200000\n",
            )
        table = read_rbc(self.root / "rbc")
        self.assertEqual([row["aparc.lh.bankssts.area_mm2"] for row in table.rows], [20, 25])
        self.assertEqual({row["session_id"] for row in table.rows}, {"ses-01"})
        self.assertEqual({row["brain.eTIV"] for row in table.rows}, {"1200000"})
        self.assertEqual(len({row["scan_label"] for row in table.rows}), 2)
        self.assertEqual(table.rows[0]["aparc.lh.bankssts.ThickStd"], 0.4)
        self.assertEqual(table.rows[0]["aparc.lh.bankssts.FoldInd"], 0)
        self.assertEqual(table.rows[0]["aparc.lh.bankssts.Mean_piallgi"], 1.7)
        self.assertNotIn("aparc.lh.bankssts.SegId", table.columns)

    def test_surface_example_joins_acquisition_site_and_age_by_scan(self):
        from examples.export_surface_metrics import _regional_rows

        measure = {"aparc.lh.region.variant.area_mm2": 18.0}
        scans = {
            A: [{"participant_id": A, "scan_label": "si-1", "session_id": "ses-HBNsiteSI", **measure},
                {"participant_id": A, "scan_label": "ru-1", "session_id": "HBNsiteRU", **measure}],
            B: [{"participant_id": B, "scan_label": "one", "session_id": None, **measure}],
            C: [{"participant_id": C, "scan_label": "one", "session_id": "HBNsiteCBIC", **measure}],
        }
        demographics = {
            A: [{"session_id": "HBNsiteRU", "age": "13", "sex": "Female"},
                {"session_id": "HBNsiteSI", "age": "12", "sex": "Female"}],
            B: [{"session_id": "HBNsiteRU", "age": "9", "sex": "Male", "study_site": "HBNsiteSI"}],
            C: [{"session_id": "HBNsiteRU", "age": "8", "sex": "Male"}],
        }
        rows = list(_regional_rows(scans, demographics))
        self.assertEqual(
            [(row["scan_number"], row["acquisition_site"], row["age"]) for row in rows],
            [(1, "SI", "12"), (2, "RU", "13"), (1, "RU", "9"), (1, "CBIC", None)],
        )
        self.assertTrue(all(row["region"] == "region.variant" for row in rows))

    def test_plan_mirrors_and_companions(self):
        path = f'sub-{A}/eeg/sub-{A}_task-rest_eeg.set'
        companion = path.replace('.set','.fdt')
        checksum = hashlib.sha256(b'abc').hexdigest()
        base = {'relative_path': path, 'size_bytes': 3, 'sha256': checksum,
                'locator': {'kind':'http','url':'https://data.nemar.org/example/' + path}}
        for rid, files in [('eeg_bids_r6',[base, {**base, 'relative_path':companion,
                 'locator':{'kind':'http','url':'https://data.nemar.org/example/' + companion}}]),
                 ('eeg_s3_r6',[{**base,'locator':{'kind':'s3','bucket':'fcp-indi','key':path}}])]:
            record = self.app.catalog.get(rid)
            obs = Observation(rid+':files',record['provider'],rid,record['url'],{'version':'v1'},files)
            self.app.synchronize(CheckResult(self.app.repository.active,self.app.catalog.fingerprint,[obs]))
        index = self.app.participants
        index.build()
        cohort = index.select(require=['bids_eeg'])
        request = plan(index,cohort,'eeg_bids_r6')
        self.assertEqual(request.summary()['files'], 2)
        self.assertEqual(request.summary()['verified_alternatives'], 1)
        cohort_file = self.root / 'cohort.json'
        cohort.save(cohort_file)
        self.assertEqual(self.app.plan_download('eeg_bids_r6', cohort_path=cohort_file), request)
        with self.assertRaisesRegex(ValueError, 'participant cohort'):
            self.app.plan_download('eeg_bids_r6')
        self.assertEqual(preferred_sources(self.app.catalog,'eeg_s3_r6')[0],'eeg_bids_r6')
        table = self.app.plan_download('nemar_r6_participants', table_only=True)
        self.assertEqual(table, table_plan(self.app.catalog, 'nemar_r6_participants'))
        self.assertEqual(table.files[0].path, 'participants.tsv')

    def test_collection_plan_includes_shared_files_and_counts_only_selected_suffixes(self):
        rid = "eeg_bids_r6"
        record = self.app.catalog.get(rid)
        paths = ["dataset_description.json", f"sub-{A}/test_eeg.set", f"sub-{B}/test_eeg.edf"]
        rows = [
            {"relative_path": path, "size_bytes": 1,
             "locator": {"kind": "http", "url": "https://data.nemar.org/example/" + path}}
            for path in paths
        ]
        archive = self.app.archive
        repo = archive.index.repository
        repo.apply(CheckResult(repo.active, self.app.catalog.fingerprint, [
            Observation(rid + ":files", record["provider"], rid, record["url"], {"version": "v1"}, rows),
        ]))
        archive.rebuild()
        plan = self.app.plan_download(rid, full_collection=True)
        self.assertEqual([item.path for item in plan.files], paths)
        self.assertEqual(plan.participants, (A, B))
        filtered = self.app.plan_download(rid, full_collection=True, suffixes=(".set",))
        self.assertEqual(filtered.participants, (A,))
        self.assertEqual([item.path for item in filtered.files], [paths[1]])
        self.assertEqual(archive.select(records=(rid,)).participant_ids, (A, B))

    def test_repository_review_distinguishes_listed_files_from_linked_datasets(self):
        rid = "rbc_freesurfer"
        revision = "a" * 40
        paths = ["README.md", f"freesurfer/sub-{A}/sub-{A}_freesurfer.tar.xz"]
        rows = [
            {"relative_path": path, "size_bytes": 1, "locator": {"kind": "repository", "commit": revision}}
            for path in paths
        ]
        metadata = {"submodules": [{"path": "inputs/data", "commit": "b" * 40}]}
        with patch("hbn_dataassistant.research.download_plan.public_listing", return_value=(revision, metadata, rows)):
            with self.assertRaisesRegex(ValueError, "separate datasets"):
                self.app.study.plan_download(rid, full_collection=True)
            plan = self.app.study.plan_download(rid, full_collection=True, repository_files_only=True)
            self.assertEqual([file.path for file in plan.files], paths)
            self.assertEqual(plan.participants, (A,))
            packages = self.app.study.plan_download(rid, full_collection=True, suffixes=("_freesurfer.tar.xz",))
            self.assertEqual([file.path for file in packages.files], [paths[1]])

    def test_cohort_from_live_public_listing_checks_its_version_on_download(self):
        rid = "actigraphy_raw"
        row = {
            "relative_path": f"{A}.tar.gz", "size_bytes": 4,
            "locator": {"kind": "s3", "bucket": "fcp-indi", "key": f"actigraphy/{A}.tar.gz"},
        }
        archive = self.app.archive
        archive.initialize()
        original = (archive.root / "active-archive.json").read_bytes()
        with patch("hbn_dataassistant.participant_archive.service.public_listing", return_value=("v1", {}, [row])):
            cohort = archive.select(records=(rid,), check_listings=True)
        self.assertEqual(cohort.participant_ids, (A,))
        self.assertEqual(cohort.criteria["live_resource_versions"], {rid: "v1"})
        self.assertEqual((archive.root / "active-archive.json").read_bytes(), original)
        with patch("hbn_dataassistant.research.download_plan.public_listing", return_value=("v2", {}, [row])):
            with self.assertRaisesRegex(ValueError, "listing changed"):
                self.app.study.plan_download(rid, cohort=cohort)

    def test_availability_uses_measurements_in_explicit_live_listing(self):
        rows = [
            {"relative_path": f"sub-{A}/sub-{A}_regionsurfacestats.tsv"},
            {"relative_path": f"sub-{B}/notes.txt"},
        ]
        archive = self.app.archive
        archive.initialize()
        with patch("hbn_dataassistant.participant_archive.service.public_listing", return_value=("v1", {}, rows)):
            cohort = archive.select(
                records=("rbc_freesurfer",), require=("freesurfer_stats",),
                check_listings=True, include_reported=False,
            )
        self.assertEqual(cohort.participant_ids, (A,))
        self.assertEqual(cohort.criteria["require"], ["freesurfer_stats"])

    def test_s3_partition_assigns_objects_once(self):
        group = s3_groups(self.app.catalog.search())['raw_s3']
        root = self.app.catalog.get('raw_s3')['url']
        keys = ['data/Projects/HBN/'+A+'/anat_T1w/a.nii.gz',
                'data/Projects/HBN/BIDS_EEG/cmi_bids_R6/sub-'+A+'/a.set',
                'data/Projects/HBN/BIDS_curated/derivatives/qsiprep/derivatives/dlqc/sub-'+A+'/qc.tsv']
        rows = [{'relative_path':key.removeprefix('data/Projects/HBN/'),
                 'locator':{'kind':'s3','bucket':'fcp-indi','key':key}} for key in keys]
        obs = Observation('raw_s3:files','s3','raw_s3',root,{'listing':'recursive','object_count':3},rows)
        partitions = partition_listing(obs,group)
        self.assertEqual(sum(len(x.files) for x in partitions),3)
        by_id = {x.record_id:x for x in partitions}
        self.assertEqual(len(by_id['raw_s3'].files),1)
        self.assertEqual(len(by_id['eeg_s3_r6'].files),1)
        self.assertEqual(len(by_id['pod2_dlqc'].files),1)
        self.assertEqual(len(by_id['pod2_qsiprep'].files),0)
        self.app.synchronize(CheckResult(self.app.repository.active,self.app.catalog.fingerprint,partitions))
        self.assertEqual(len(list(self.app.repository.files('eeg_s3_r6:files'))),1)


class DownloadTests(unittest.TestCase):
    def test_all_cataloged_public_direct_files_can_be_planned(self):
        catalog = Catalog()
        for record in catalog.search():
            if is_public_file(record):
                rid = record['id']
                with self.subTest(record=rid):
                    file, = direct_file_plan(catalog, rid).files
                    location, = file.locations
                    if record['route'] == 's3_object':
                        locator = location.locator
                        actual = f"s3://{locator['bucket']}/{locator['key']}"
                    else:
                        actual = location.locator['url']
                    if rid.startswith("nemar_") and rid.endswith("_readme"):
                        self.assertEqual(actual, record['url'] + ".md")
                    else:
                        self.assertEqual(actual, record['url'])

        self.assertFalse(is_public_file(catalog.get("nemar_r7_changes")))
        self.assertFalse(is_public_file(catalog.get("nemar_nc_changes")))

    def test_verified_fallback_and_resume(self):
        class Response(io.BytesIO):
            headers = {'Content-Length':'3','Content-Type':'application/octet-stream'}
            def geturl(self):
                return 'https://backup.example/file'
        class Opener:
            def __init__(self):
                self.calls = []
            def open(self, request, timeout):
                self.calls.append(request.full_url)
                if 'primary' in request.full_url:
                    raise URLError('offline')
                return Response(b'abc')
        locations = (Location('primary','v1',{'kind':'http','url':'https://primary.example/file'}),
                     Location('backup','v1',{'kind':'http','url':'https://backup.example/file'}))
        checksum = hashlib.sha256(b'abc').hexdigest()
        request = DownloadPlan('primary','v1',(DownloadFile('file',3,checksum,locations),),{},())
        with tempfile.TemporaryDirectory() as temp:
            destination = Path(temp)
            opener = Opener()
            downloader = Downloader(opener)
            progress = []
            downloader.execute(request, destination, progress=progress.append)
            self.assertEqual((destination/'file').read_bytes(),b'abc')
            self.assertEqual(len(opener.calls),2)
            downloader.execute(request, destination, progress=progress.append)
            self.assertEqual(len(opener.calls),2)
            self.assertEqual(progress, [
                "Downloading file 1 of 1 · file",
                "Reused verified file 1 of 1 · file",
            ])
            with self.assertRaises(ValueError):
                downloader.fetch(DownloadFile('other',3,None,locations),destination/'other')
            bad = DownloadFile('other',3,'0'*64,locations)
            with self.assertRaises(OSError):
                downloader.fetch(bad,destination/'other')
            self.assertFalse((destination/'other').exists())

    def test_downloads_and_registers_a_verified_table_from_a_pinned_repository(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        body = (
            f"participant_id\tsession_id\tage\tsex\nsub-{A}\tses-01\t11\tMale\n"
            "legacy-unknown\tses-01\t9\tFemale\n"
        ).encode()
        oid = hashlib.sha1(f"blob {len(body)}\0".encode() + body, usedforsecurity=False).hexdigest()
        commit = "1" * 40
        member = "study-HBN_desc-participants.tsv"
        client = Mock()
        client.json.side_effect = [
            {"private": False, "default_branch": "main"}, {"sha": commit},
            {"truncated": False, "tree": [{"path": member, "type": "blob", "mode": "100644",
                                           "size": len(body), "sha": oid}]},
        ]
        study = Application(runtime_dir=root / "runtime").study
        with patch("hbn_dataassistant.research.download_plan.HTTPClient", return_value=client):
            request = study.plan_download("rbc_participants", table_only=True)
        client.get.assert_not_called()
        self.assertEqual((request.version, request.files[0].size), (commit, len(body)))
        url = request.files[0].locations[0].locator["url"]
        self.assertTrue(url.endswith(f"/{commit}/{member}"))

        class Response(io.BytesIO):
            headers = {"Content-Length": str(len(body)), "Content-Type": "text/plain"}

            def geturl(self):
                return url

        opener = Mock()
        opener.open.return_value = Response(body)
        destination = study.transfer(
            request, root / "shared", authorized=True, downloader=Downloader(opener)
        )
        item = study.register_download(request, destination)
        self.assertEqual(item.id_column, "participant_id")
        table = study.prepare(inputs=[item]).tables[item.name]
        self.assertEqual(table.provenance["rows_without_hbn_id"], 1)
        study.transfer(request, destination, authorized=True, downloader=Downloader(opener))
        opener.open.assert_called_once()

        opener.open.return_value = Response(body.replace(b"Male", b"none"))
        with self.assertRaisesRegex(OSError, "differ from the pinned Git object"):
            study.transfer(request, root / "altered", authorized=True, downloader=Downloader(opener))
        self.assertFalse((root / "altered" / member).exists())

    def test_existing_bids_download_only_fetches_added_context(self):
        class LocalDownloader(Downloader):
            def __init__(self):
                super().__init__()
                self.transfers = []

            def fetch(self, file, target, cancelled):
                self.transfers.append(file.path)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(b'abc')
                return {"sha256": hashlib.sha256(b'abc').hexdigest(), "size_bytes": 3}

        location = Location("eeg", "r11", {"kind": "http", "url": "https://data.example/file"})
        recording = DownloadFile(f"sub-{A}/eeg/sub-{A}_task-rest_eeg.edf", 3, None, (location,))
        description = DownloadFile("dataset_description.json", 3, None, (location,))
        sidecar = DownloadFile("task-rest_eeg.json", 3, None, (location,))
        previous = DownloadPlan("eeg", "r11", (recording,), {"source": "pinned"}, (A,), 1)
        expanded = replace(previous, files=(description, recording, sidecar))

        with tempfile.TemporaryDirectory() as destination:
            downloader = LocalDownloader()
            downloader.execute(previous, destination)
            self.assertEqual(downloader.estimate(expanded, destination)["known_download_bytes"], 6)
            changed = replace(expanded, snapshots={"source": "other"})
            with self.assertRaisesRegex(ValueError, "different download plan"):
                downloader.execute(changed, destination)
            downloader.execute(expanded, destination)
            downloader.execute(expanded, destination)
            self.assertEqual(downloader.transfers, [recording.path, description.path, sidecar.path])


if __name__ == '__main__':
    unittest.main()
