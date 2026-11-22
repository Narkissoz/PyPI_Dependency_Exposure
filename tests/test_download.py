"""Offline tests for the local download path, using fake BigQuery clients and synthetic Arrow data.

  python -m unittest discover -s tests
"""
import csv
import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT/'checks'))
import extract  # noqa: E402
import verify_download  # noqa: E402

STAMP = datetime(2026, 10, 12, 21, 1, 1, 783976, tzinfo=timezone.utc)


def batches(total, size, fail_after=None):
    for start in range(0, total, size):
        if fail_after is not None and start >= fail_after:
            raise ConnectionError('stream dropped')
        n = min(size, total - start)
        yield pa.record_batch({'name': [f'pkg{i}' for i in range(start, start+n)],
                               'version': ['1.0'] * n})


class FakeRows:
    def __init__(self, total, fail_after=None):
        self.total_rows, self.fail_after = total, fail_after

    def to_arrow_iterable(self, bqstorage_client=None):
        return batches(self.total_rows, 700, self.fail_after)


class FakeJob:
    def __init__(self, rows):
        self.rows, self.job_id, self.total_bytes_billed = rows, 'job_fake', 10_485_760

    def result(self):
        return self.rows


class FakeClient:
    """Returns a fixed row count per table, recognised by the SQL text."""
    def __init__(self, counts, fail=None):
        self.counts, self.fail, self.calls = counts, fail or {}, []

    def query(self, text, job_config=None):
        table = next(t for t in extract.TABLES if extract.sql(t) == text)
        self.calls.append(table)
        return FakeJob(FakeRows(self.counts[table], self.fail.get(table)))


class WriteParquetTest(unittest.TestCase):
    def test_shards_and_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            files = extract.write_parquet(batches(5000, 1000), Path(tmp)/'t', rows_per_file=2500)
            self.assertEqual([f['rows'] for f in files], [3000, 2000])
            self.assertEqual(pq.read_table(Path(tmp)/'t').num_rows, 5000)
            self.assertEqual(files[0]['sha256'], extract.sha256(Path(tmp)/'t'/files[0]['file']))


class DownloadTest(unittest.TestCase):
    counts = {'versions': 2300, 'annotations': 900, 'dependencies': 5100, 'advisories': 40, 'repos': 1500}

    def run_download(self, out, client, tables=extract.TABLES, releases=5):
        return extract.download(client, [], STAMP, out, tables, releases, bqs=object())

    def test_download_manifest_and_skip(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            client = FakeClient(self.counts)
            manifest = self.run_download(out, client)
            run = out/'2026-10-12'
            for t, n in self.counts.items():
                self.assertEqual(manifest['tables'][t]['rows'], n)
                self.assertEqual(pq.read_table(run/t).num_rows, n)
            self.assertFalse(list(run.glob('*.partial')))
            client.calls.clear()
            self.run_download(out, client)
            self.assertEqual(client.calls, [], 'finished tables must be skipped')

    def test_interrupted_table_is_retried(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            with self.assertRaises(ConnectionError):
                self.run_download(out, FakeClient(self.counts, fail={'dependencies': 2800}))
            run = out/'2026-10-12'
            manifest = json.loads((run/'manifest.json').read_text())
            self.assertIn('annotations', manifest['tables'])
            self.assertNotIn('dependencies', manifest['tables'])
            self.assertFalse((run/'dependencies').exists())
            client = FakeClient(self.counts)
            self.run_download(out, client)
            self.assertEqual(client.calls, ['dependencies', 'advisories', 'repos'])

    def test_other_snapshot_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            self.run_download(out, FakeClient(self.counts), tables=['advisories'])
            later = datetime(2026, 10, 19, tzinfo=timezone.utc)
            with self.assertRaises(RuntimeError):
                extract.download(FakeClient(self.counts), [], later, out, ['versions'], 5, bqs=object())

    def test_other_release_count_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            self.run_download(out, FakeClient(self.counts), tables=['advisories'], releases=5)
            with self.assertRaises(RuntimeError):
                self.run_download(out, FakeClient(self.counts), tables=['versions'], releases=2)

    def test_only_dependencies_gets_release_parameter(self):
        names = lambda t: [p.name for p in extract.table_params(t, [], 5)]
        self.assertEqual(names('dependencies'), ['releases'])
        self.assertEqual(names('versions'), [])


class VerifyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name)
        extract.download(FakeClient(DownloadTest.counts), [], STAMP, self.out, extract.TABLES, 2, bqs=object())
        self.run = self.out/'2026-10-12'
        self.volume = self.out/'volume.csv'
        with self.volume.open('w', newline='') as f:
            w = csv.writer(f)
            w.writerow([f'{t}_rows' for t in DownloadTest.counts])
            w.writerow(DownloadTest.counts.values())

    def tearDown(self):
        self.tmp.cleanup()

    def test_clean_download_passes(self):
        self.assertEqual(verify_download.verify(self.run, self.volume)[0], [])

    def test_tampered_file_and_count_fail(self):
        target = next((self.run/'repos').glob('*.parquet'))
        pq.write_table(pa.table({'name': ['x'], 'version': ['1']}), target)
        problems = verify_download.verify(self.run, self.volume)[0]
        self.assertTrue(any('does not match the manifest' in p for p in problems))
        self.assertTrue(any(p.startswith('repos:') and 'reference' in p for p in problems))

    def test_five_releases_use_recorded_reference(self):
        out = self.out/'five'
        extract.download(FakeClient(DownloadTest.counts), [], STAMP, out, extract.TABLES, 5, bqs=object())
        run, reference = out/'2026-10-12', self.out/'expected_counts.json'
        problems, counted, releases, expected = verify_download.verify(run, self.volume, reference)
        self.assertEqual((problems, releases, expected['dependencies']), ([], 5, None))
        verify_download.record(releases, counted, reference)
        self.assertEqual(verify_download.verify(run, self.volume, reference)[0], [])
        json_ref = json.loads(reference.read_text())
        json_ref['5']['dependencies'] += 1
        reference.write_text(json.dumps(json_ref))
        problems = verify_download.verify(run, self.volume, reference)[0]
        self.assertTrue(any(p.startswith('dependencies:') for p in problems))

    def test_real_volume_file_matches_study_queries(self):
        with (ROOT/'results/volume.csv').open(encoding='utf-8-sig', newline='') as f:
            row = next(csv.DictReader(f))
        self.assertEqual(int(row['dependencies_rows']), 21_117_656)
        self.assertTrue(set(verify_download.VOLUME_COLUMNS.values()) <= set(row))


if __name__ == '__main__':
    unittest.main()
