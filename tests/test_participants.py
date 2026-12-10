"""Deterministic tests. All GUIDs and file contents below are synthetic."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from hbn_dataassistant.api import Application, SettingsStore
from hbn_dataassistant.core.discovery import CheckResult, Observation
from hbn_dataassistant.participants import database, distribution
from hbn_dataassistant.participants.identity import normalize, path_identity, classify, entities

A = 'NDARAA123ABC'
B = 'NDARBB456DEF'
C = 'NDARCC789GHI'


def path(pid, suffix, folder='eeg'):
    return f'sub-{pid}/ses-01/{folder}/sub-{pid}_ses-01_task-rest_run-01_{suffix}'


def file(relative, size=100):
    return {'relative_path':relative, 'locator':{'kind':'http','url':'https://data.nemar.org/example/' + relative}, 'size_bytes':size}


class IdentityTests(unittest.TestCase):
    def test_normalization_and_conflicts(self):
        self.assertEqual(normalize('sub-' + A), A)
        self.assertIsNone(normalize('P123'))
        self.assertEqual(path_identity(path(A,'eeg.set')),A)
        self.assertIsNone(path_identity(f'sub-{A}/sub-{B}_eeg.set'))
        self.assertIsNone(path_identity(f'prefix{A}suffix'))
        self.assertEqual(entities(path(A,'eeg.set')),{'ses':'01','task':'rest','run':'01'})

    def test_primary_data_not_sidecars(self):
        self.assertEqual(classify(path(A,'eeg.set'),['bids_eeg']),('bids_eeg','data'))
        self.assertEqual(classify(path(A,'eeg.json'),['bids_eeg']),(None,'companion'))
        self.assertEqual(classify('derivatives/'+path(A,'eeg.set'),['bids_eeg']),(None,'unclassified'))
        self.assertEqual(classify(path(A,'bold.nii.gz','func'),['bold']),('bold','data'))
        self.assertEqual(classify(f'{A}/anat_T1w/scan.nii.gz',['t1w']),('t1w','data'))
        self.assertEqual(classify(f'{A}/archive.tar.gz',['t1w']),(None,'archive'))


class ParticipantTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        bundle = patch.object(distribution, 'BUNDLED_INDEX', self.root / 'no-bundle')
        bundle.start()
        self.addCleanup(bundle.stop)
        self.app = Application(SettingsStore(self.root/'settings.json'))
        self.index = self.app.participants

    def commit(self, rid, files, version='v1.0.0', inventory=True):
        record = self.app.catalog.get(rid)
        report = CheckResult(self.app.repository.active,self.app.catalog.fingerprint)
        report.observations.append(Observation(rid+(':files' if inventory else ''),record['provider'],rid,
            record['url'], {'version':version}, files))
        return self.app.synchronize(report)

    def seed(self):
        self.commit('eeg_bids_r6', [file(path(A,'eeg.set')),file(path(A,'eeg.fdt'),200),file(path(B,'eeg.json'))])
        self.commit('pod2_curated',[file(path(A,'T1w.nii.gz','anat')),file(path(C,'T1w.nii.gz','anat'))])
        return self.index.build()

    def test_empty_build_does_not_create_index(self):
        with self.assertRaisesRegex(ValueError,'No participant IDs'):
            self.index.build()
        self.assertEqual(self.index.snapshots(),{})

    def test_availability_intersection_and_companion_membership(self):
        self.seed()
        self.assertEqual(self.index.select().participant_ids,(A,B,C))
        self.assertEqual(self.index.select(require=['bids_eeg']).participant_ids,(A,))
        self.assertEqual(self.index.select(require=['bids_eeg','t1w']).participant_ids,(A,))
        self.assertEqual(self.index.select(records=['eeg_bids_r6']).participant_ids,(A,B))
        self.assertEqual(self.index.select(acquisitions=[{'data_type':'bids_eeg','task':'rest','ses':'01'}]).participant_ids,(A,))
        self.assertEqual(self.index.select(acquisitions=[{'data_type':'bids_eeg','task':'movie'}]).count(),0)
        self.assertEqual(self.index.select(release='6').participant_ids,(A,B))
        self.assertEqual(self.index.participant(B)['availability'],{})
        self.assertEqual(self.index.participant(A)['acquisitions'][0]['entities']['ses'],'01')
        estimate = self.index.select(require=['bids_eeg']).download_size(data_types=['bids_eeg'])
        self.assertEqual(estimate,{'files':1,'known_bytes':100,'unknown_size_files':0})

    def test_old_snapshots_and_stale_manifest_coverage(self):
        first = self.seed()
        self.commit('eeg_bids_r6', [], 'v2.0.0', inventory=False)
        second = self.index.build()
        self.assertNotEqual(first,second)
        coverage = self.index.status()[0]['coverage']
        self.assertTrue(any(r['record_id']=='eeg_bids_r6' and r['status']=='indexed_older_version' for r in coverage))
        old = self.index.select(snapshots={'public_candidate':first})
        self.assertEqual(old.participant_ids,(A,B,C))
        self.index.store.restore('public_candidate',first)
        self.assertEqual(self.index.snapshots()['public_candidate'],first)

    def test_cli_summary_and_count(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from hbn_dataassistant.cli import build_parser
        from hbn_dataassistant.cli.participants import run
        self.seed()
        output = StringIO()
        with redirect_stdout(output):
            args = build_parser().parse_args(['participants','list','--require','bids_eeg','--count'])
            self.assertEqual(run(self.app, args), 0)
        self.assertEqual(output.getvalue().strip(), '1')
        output = StringIO()
        with redirect_stdout(output):
            args = build_parser().parse_args(['participants','status','--summary'])
            self.assertEqual(run(self.app, args), 0)
        row = json.loads(output.getvalue())[0]
        self.assertEqual(row['participants'], 3)
        self.assertNotIn('coverage', row)
        self.assertEqual(row['coverage_counts']['indexed'], 2)

    def test_cancelled_build_preserves_active(self):
        first = self.seed()
        with self.assertRaises(InterruptedError):
            self.index.build(cancelled=lambda: True)
        self.assertEqual(self.index.snapshots()['public_candidate'],first)
        self.assertEqual(self.index.store.history('public_candidate'),[first])

    def test_private_table_and_pinned_cohort(self):
        self.seed()
        table = self.root/'scores.csv'
        table.write_text(f'ID,Age,IQ,Sex,QC\n{A},12,100,F,pass\n{B},11,-999,M,fail\n{C},13,,F,pass\n',encoding='utf-8')
        rid = 'assessment_wechsler_intelligence_scale_for_children_remote_child'
        spec = {'record_id':rid,'path':str(table),'kind':'table','data_type':'phenotype','id_column':'ID',
                'variables':{'IQ':{'description':'Synthetic IQ'}}, 'missing_codes':['-999'],
                'attributes':{'age':'Age','sex':'Sex','quality':'QC'}}
        private = self.index.index_local([spec])
        self.assertNotIn('private',self.index.snapshots())
        self.assertEqual(self.index.select(variables=[(rid,'IQ')]).count(),0)
        cohort = self.index.select(include_private=True,require=['t1w'],variables=[(rid,'IQ')],age=(8,18),age_source=rid,
                                   sex='F',attribute_source=rid,quality='pass',quality_source=rid)
        self.assertEqual(cohort.participant_ids,(A,))
        self.assertEqual(self.index.select(include_private=True,variables=[(rid,'IQ')]).participant_ids,(A,))
        self.assertEqual(self.index.participant(B,snapshots=self.index.snapshots(include_private=True))['variables'][0]['state'],'value_missing')
        with database.connect(self.index.store.path('private',private)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM attributes').fetchone()[0],9)
            self.assertNotIn('100', [r[0] for r in db.execute('SELECT value FROM attributes')])
        save = self.root/'cohort.json'
        cohort.save(save)
        self.assertEqual(self.index.load_cohort(save).participant_ids,(A,))
        self.assertEqual(self.index.load_cohort(save).snapshots,cohort.snapshots)

    def test_missing_codes_and_invalid_header_are_rejected(self):
        table = self.root/'scores.csv'
        table.write_text(f'ID,IQ\n{A},100\n')
        spec = {'record_id':'loris','path':str(table),'kind':'table','data_type':'phenotype','id_column':'ID','variables':{'IQ':{}}}
        with self.assertRaisesRegex(ValueError,'missing_codes'):
            self.index.index_local([spec])
        with self.assertRaisesRegex(ValueError,'headers'):
            self.index.index_local([{**spec,'missing_codes':[],'id_column':'wrong'}])
        self.assertEqual(self.index.snapshots(include_private=True),{})

    def test_archive_headers_without_extraction_and_unsafe_path(self):
        archive = self.root/'mri.zip'
        with zipfile.ZipFile(archive,'w') as stream:
            stream.writestr(path(A,'T1w.nii.gz','anat'),b'not an actual image')
        spec = {'record_id':'pod2_curated','path':str(archive),'kind':'files','archives':True}
        snapshot = self.index.index_local([spec])
        self.assertEqual(self.index.select(include_private=True,require=['t1w']).participant_ids,(A,))
        with zipfile.ZipFile(archive,'a') as stream:
            stream.writestr('../outside.txt','unsafe')
        with self.assertRaises(ValueError):
            self.index.index_local([spec])
        self.assertEqual(self.index.snapshots(include_private=True)['private'],snapshot)
        self.assertFalse((self.root.parent/'outside.txt').exists())

    def test_public_table_membership_not_signal_availability(self):
        payload = f'participant_id\tAge\nsub-{A}\t12\nsub-{B}\t13\n'.encode()
        self.commit('eeg_bids_r6',[file('participants.tsv',len(payload)),file(path(A,'eeg.set'))])
        class Client:
            def get(self,url):
                return payload
        self.index.build(participant_tables=True,client=Client())
        self.assertEqual(self.index.select().participant_ids,(A,B))
        self.assertEqual(self.index.select(require=['bids_eeg']).participant_ids,(A,))
        self.assertEqual(self.index.participant(B)['attributes'],[])
        self.assertTrue(any(s['origin']=='public_table' for s in self.index.sources()))

    def test_distribution_review_and_integrity(self):
        snapshot = self.seed()
        output = self.root/'release'
        with self.assertRaisesRegex(ValueError,'exactly all source IDs'):
            distribution.export_index(self.index,output,{})
        approvals = {s['id']:{'approved':True,'license':'TEST ONLY','reference':'Synthetic fixture',
                              'reviewer':'Fixture reviewer','reviewed_at':'2026-01-01','attribution':'Synthetic test',
                              'commercial_use':'unknown','evidence_id':s['evidence_id']} for s in self.index.sources()}
        manifest = distribution.export_index(self.index,output,approvals)
        other = Application(SettingsStore(self.root/'other'/'settings.json')).participants
        self.assertEqual(distribution.import_index(other,manifest),snapshot)
        self.assertEqual(other.select().participant_ids,(A,B,C))
        self.assertTrue(other.status()[0]['reviewed_release'])
        archive = output/distribution.ARCHIVE_NAME
        with archive.open('ab') as stream:
            stream.write(b'corrupt')
        with self.assertRaisesRegex(ValueError,'checksum'):
            distribution.import_index(other,manifest)
        self.assertEqual(other.snapshots()['public_candidate'],snapshot)

    def test_bundled_index_initializes_fresh_installation_only(self):
        snapshot = self.seed()
        approvals = {s['id']: {'approved': True, 'license': 'TEST ONLY',
                     'reference': 'Fixture', 'reviewer': 'Fixture',
                     'reviewed_at': '2026-01-01', 'attribution': 'Fixture',
                     'commercial_use': 'unknown', 'evidence_id': s['evidence_id']}
                     for s in self.index.sources()}
        output = self.root / 'bundle'
        distribution.export_index(self.index, output, approvals)
        with patch.object(distribution, 'BUNDLED_INDEX', output):
            other = Application(SettingsStore(self.root / 'fresh' / 'settings.json'))
            self.assertEqual(other.participants.snapshots()['public_candidate'], snapshot)
            self.assertEqual(other.participants.select().participant_ids, (A, B, C))
            self.assertTrue(other.participants.status()[0]['reviewed_release'])
            self.assertIsNone(distribution.install_bundled(other.participants))
            # A corrupt packaged archive must not affect an existing index.
            (output / distribution.ARCHIVE_NAME).write_bytes(b'bad')
            self.assertEqual(other.participants.select().count(), 3)
            fresh = Application(SettingsStore(self.root / 'bad' / 'settings.json'))
            with self.assertLogs('hbn_dataassistant.core.application', level='WARNING'):
                self.assertEqual(fresh.participants.snapshots(), {})

    def test_runtime_migration_preserves_public_and_private_snapshots(self):
        from hbn_dataassistant.core.paths import migrate_runtime
        public = self.seed()
        table = self.root / 'scores.csv'
        table.write_text(f'ID,Score\n{A},12\n')
        private = self.index.index_local([{'record_id':'loris','path':str(table),
            'kind':'table','data_type':'phenotype','id_column':'ID',
            'variables':{'Score':{}},'missing_codes':[]}])
        destination = self.root.parent / (self.root.name + '-runtime')
        import shutil
        self.addCleanup(shutil.rmtree, destination, True)
        self.assertTrue(migrate_runtime(self.root, destination))
        migrated = Application(runtime_dir=destination)
        self.assertEqual(migrated.repository.active, self.app.repository.active)
        self.assertEqual(migrated.participants.snapshots(include_private=True),
                         {'public_candidate':public, 'private':private})
        self.assertEqual(migrated.participants.select(require=['t1w','bids_eeg']).participant_ids, (A,))
        self.assertEqual(migrated.participants.select(include_private=True,
            variables=[('loris','Score')]).participant_ids, (A,))
        for scope, snapshot in [('public_candidate', public), ('private', private)]:
            self.assertEqual(database.sha256(migrated.participants.store.path(scope,snapshot)), snapshot)
            self.assertTrue(self.index.store.path(scope,snapshot).exists())

    def test_public_metadata_flag_is_opt_in(self):
        payload = f'Identifier,MRI\n{A},yes\n{B},no\n'.encode()
        class Client:
            def get(self,url):
                return payload
        self.index.build(metadata_tables=[{'record_id':'metadata_r11_1','id_column':'Identifier',
             'availability_columns':{'t1w':{'column':'MRI','positive_values':['yes']}}}],client=Client())
        self.assertEqual(self.index.select().participant_ids,(A,B))
        self.assertEqual(self.index.select(require=['t1w']).count(),0)
        self.assertEqual(self.index.select(require=['t1w'],allow_reported=True).participant_ids,(A,))

    def test_noncommercial_review_cannot_be_weakened(self):
        self.commit('eeg_s3_nc',[file(path(A,'eeg.set'))])
        self.index.build()
        source = self.index.sources()[0]
        approvals = {source['id']:{'approved':True,'license':'fixture','reference':'fixture','reviewer':'fixture',
             'reviewed_at':'2026-01-01','attribution':'fixture','commercial_use':'allowed','evidence_id':source['evidence_id']}}
        with self.assertRaisesRegex(ValueError,'Non-commercial'):
            distribution.export_index(self.index,self.root/'release',approvals)

    def test_explicit_codebook_and_identifier_mapping(self):
        table = self.root/'scores.tsv'
        table.write_text(f'ID\tScore\tVisit\nknown-alias\t3\t1\nunknown-alias\t5\t1\n')
        dictionary = self.root/'dictionary.csv'
        dictionary.write_text('Variable,Label,Unit\nScore,Example score,points\n')
        spec = {'record_id':'loris','kind':'table','path':str(table),'data_type':'phenotype','id_column':'ID',
                'variables':'all','exclude_columns':['Visit'],'missing_codes':[],
                'dictionary':{'path':str(dictionary),'name_column':'Variable','fields':{'description':'Label','unit':'Unit'}},
                'identifier_mapping':{'known-alias':{'participant_id':A,'evidence':'Synthetic approved mapping'}}}
        snapshot = self.index.index_local([spec])
        result = self.index.participant(A,snapshots={'private':snapshot})
        self.assertEqual(result['variables'][0]['definition']['unit'],'points')
        self.assertEqual(result['identifiers'][0]['evidence'],'Synthetic approved mapping')
        with database.connect(self.index.store.path('private',snapshot)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM unresolved_identifiers').fetchone()[0],1)
        with self.assertRaises(FileNotFoundError):
            distribution.export_index(self.index,self.root/'release',{},snapshot=snapshot)

    def test_consent_evidence_remains_separate_from_license(self):
        payload = f'Identifier,Commercial_Use\n{A},Y\n{B},N\n{C},unmapped\n'.encode()
        class Client:
            def get(self,url):
                return payload
        self.index.build(metadata_tables=[{'record_id':'metadata_r11_1','id_column':'Identifier',
             'commercial_use':{'column':'Commercial_Use','values':{'Y':'allowed','N':'prohibited'}}}],client=Client())
        self.assertEqual(self.index.participant(A)['participant_consent'],'allowed')
        self.assertEqual(self.index.participant(B)['participant_consent'],'prohibited')
        self.assertEqual(self.index.participant(C)['participant_consent'],'unknown')
        self.assertEqual(self.index.participant(A)['files'][0]['commercial_use'],'unknown')
        self.assertFalse(any(row['approved'] for row in distribution.review_template(self.index).values()))

    def test_partial_public_table_is_rolled_back(self):
        payload = f'participant_id\tAge\nsub-{B}\t12\nmalformed\n'.encode()
        self.commit('eeg_bids_r6',[file('participants.tsv',len(payload)),file(path(A,'eeg.set'))])
        class Client:
            def get(self,url):
                return payload
        self.index.build(participant_tables=True,client=Client())
        self.assertEqual(self.index.select().participant_ids,(A,))
        self.assertEqual(len(self.index.sources()),1)
        self.assertTrue(any(row['status']=='public_table_failed' for row in self.index.status()[0]['coverage']))

    def test_availability_export_keeps_unknown(self):
        self.seed()
        cohort = self.index.select()
        csv_path = self.root/'availability.csv'
        cohort.export_availability(csv_path)
        import csv
        with csv_path.open() as stream:
            rows = {r['participant_id']:r for r in csv.DictReader(stream)}
        self.assertEqual(rows[A]['bids_eeg'],'file_observed')
        self.assertEqual(rows[B]['bids_eeg'],'unknown')
        file_path = self.root/'files.jsonl'
        cohort.export_files(file_path)
        self.assertTrue(all('locator' in json.loads(line) for line in file_path.read_text().splitlines()))
