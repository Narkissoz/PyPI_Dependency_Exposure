"""Both Spark engines of analysis/run_spark.py on a small synthetic snapshot.

The cases cover what the study's filters treat specially: pre-releases, missing ordinals or
stability, failed or unprocessed resolutions, self rows (depth 0), non-PyPI and unknown
dependencies, NULL depths, linked advisory aliases, unlinked annotations and packages with
several repositories. Needs PySpark and a Java 17+ JDK; skipped without PySpark.
"""
import importlib.util
import json
import math
import sys
import tempfile
import unittest
from datetime import datetime
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'analysis'))
HAVE_SPARK = importlib.util.find_spec('pyspark') is not None

T = datetime(2026, 1, 1, 12, 0, 0)
DATA = {
    'versions': ('name string, version string, ordinal bigint, stable boolean, processed boolean, error boolean, '
                 'deprecated bigint, licenses string, published timestamp', [
        ('app', '1.0', 1, True, True, False, 0, 'MIT', T),
        ('app', '1.1', 2, True, True, False, 0, 'MIT', T),
        ('app', '2.0', 3, True, True, False, 0, 'MIT', T),
        ('app', '2.1rc1', 4, False, True, False, 0, 'MIT', T),
        ('web', '1', 1, True, True, False, 0, '', None),
        ('web', '2', 2, True, True, False, 1, '', T),
        ('broken', '0.9', 0, True, None, None, 0, None, T),
        ('broken', '1.0', 1, True, True, True, 0, None, T),
        ('toml', '0.10', 1, True, True, False, 0, 'MIT', T),
        ('odd', '1', None, True, True, False, 0, 'MIT', T),
        ('odd', '2', 2, None, True, False, 0, 'MIT', T),
        ('lib', '1.0', 1, True, True, False, 0, 'BSD', T),
        ('lib', '1.1', 2, True, True, False, 0, 'BSD', T),
        ('core', '1.0', 1, True, True, False, 0, 'BSD', T),
        ('alone', '1.0', 1, True, False, False, 0, 'Apache-2.0', T),
    ]),
    'dependencies': ('name string, version string, dep_system string, dep string, dep_version string, depth bigint', [
        ('app', '2.0', 'PYPI', 'app', '2.0', 0),
        ('app', '2.0', 'PYPI', 'lib', '1.1', 1),
        ('app', '2.0', 'PYPI', 'core', '1.0', 2),
        ('app', '1.1', 'PYPI', 'lib', '1.0', 1),
        ('app', '1.1', 'PYPI', 'core', '1.0', 2),
        ('app', '1.0', 'PYPI', 'lib', '1.0', 1),
        ('web', '2', 'PYPI', 'lib', '1.0', 1),
        ('web', '2', 'PYPI', 'lib', '1.0', 1),
        ('web', '2', 'PYPI', 'app', '2.0', 1),
        ('web', '2', 'PYPI', 'core', '1.0', 2),
        ('web', '1', 'PYPI', 'lib', '1.0', 1),
        ('web', '1', 'PYPI', 'ghost', '9.9', 1),
        ('web', '1', 'NPM', 'left-pad', '1.0', 1),
        ('lib', '1.1', 'PYPI', 'core', '1.0', None),
        ('lib', '1.0', 'PYPI', 'core', '1.0', 1),
    ]),
    'annotations': ('name string, version string, source string, id string', [
        ('lib', '1.0', 'GHSA', 'GHSA-aaa'),
        ('lib', '1.0', 'OSV', 'PYSEC-1'),
        ('core', '1.0', 'GHSA', 'GHSA-bbb'),
        ('web', '2', 'GHSA', 'GHSA-zzz'),
    ]),
    'advisories': ('source string, id string, aliases array<string>, cvss double, severity string, '
                   'gh_severity string, disclosed timestamp', [
        ('GHSA', 'GHSA-aaa', ['CVE-2020-1'], 7.5, 'HIGH', 'HIGH', T),
        ('OSV', 'PYSEC-1', ['CVE-2020-1', 'GHSA-aaa'], None, None, None, T),
        ('GHSA', 'GHSA-bbb', [], 9.8, 'CRITICAL', 'CRITICAL', T),
        ('GHSA', 'GHSA-ccc', [], 0.0, 'NONE', None, T),
        ('OSV', 'PYSEC-2', ['GHSA-bbb'], 4.0, 'MEDIUM', None, T),
    ]),
    'repos': ('name string, version string, repo string, stars bigint, forks bigint, issues bigint', [
        ('app', '2.0', 'github.com/x/app', 10, 2, 1),
        ('lib', '1.1', 'github.com/x/lib', 5, 1, 0),
        ('lib', '1.1', 'github.com/y/lib', 7, 1, 0),
        ('core', '1.0', None, None, None, None),
    ]),
}


def plain(row):
    return tuple(float(v) if isinstance(v, Decimal) else v for v in row)


def sortable(row):
    return [(0, '') if v is None else (1, float(f'{v:.9g}')) if isinstance(v, float) else (2, str(v)) for v in row]


def rows_equal(a, b):
    return len(a) == len(b) and all(
        x == y or (isinstance(x, float) and isinstance(y, float) and math.isclose(x, y, rel_tol=1e-9))
        for r, s in zip(a, b) for x, y in zip(r, s))


@unittest.skipUnless(HAVE_SPARK, 'PySpark is not installed')
class EnginesAgree(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from pyspark.sql import SparkSession
        from pipeline import load_inputs
        from run_spark import ENGINES
        cls.spark = (SparkSession.builder.master('local[2]').appName('pipeline tests')
                     .config('spark.ui.enabled', 'false').config('spark.sql.shuffle.partitions', '2')
                     .config('spark.sql.session.timeZone', 'UTC').getOrCreate())
        cls.tmp = tempfile.TemporaryDirectory()
        for name, (schema, rows) in DATA.items():
            cls.spark.createDataFrame(rows, schema).write.parquet(f'{cls.tmp.name}/{name}')
        cfg = json.loads((ROOT/'conf/study.json').read_text())
        cls.tables = load_inputs(cls.spark, cls.tmp.name, cfg['study_releases'])
        cls.results = {engine: {name: (df.columns, [plain(r) for r in df.collect()])
                                for name, df in run(cls.spark, cls.tables, cfg).items()}
                       for engine, run in ENGINES.items()}

    @classmethod
    def tearDownClass(cls):
        cls.spark.stop()
        cls.tmp.cleanup()

    def test_same_tables_as_outputs_json(self):
        names = list(json.loads((ROOT/'analysis/outputs.json').read_text()))
        self.assertEqual(list(self.results['dataframe']), names)
        self.assertEqual(list(self.results['sql']), names)

    def test_engines_agree(self):
        for name, (columns, rows) in self.results['sql'].items():
            with self.subTest(table=name):
                df_columns, df_rows = self.results['dataframe'][name]
                self.assertEqual(df_columns, columns)
                self.assertTrue(rows_equal(sorted(df_rows, key=sortable), sorted(rows, key=sortable)),
                                f'\nsql:       {rows}\ndataframe: {df_rows}')

    def test_dependencies_cut_to_study_releases(self):
        # app 1.0 is the third stable release, so its dependency row is dropped.
        roots = {(r['name'], r['version']) for r in self.tables['dependencies'].collect()}
        self.assertNotIn(('app', '1.0'), roots)
        self.assertIn(('app', '1.1'), roots)

    def test_expected_values(self):
        out = {name: rows for name, (_, rows) in self.results['dataframe'].items()}
        # app 1.1 -> 2.0 drops lib 1.0 (CVE-2020-1) and keeps core 1.0 (GHSA-bbb).
        self.assertEqual(out['q4_changes'], [('reduced', 1)])
        # GHSA-aaa and PYSEC-1 merge into CVE-2020-1, GHSA-bbb and PYSEC-2 into GHSA-BBB (IDs are uppercased);
        # GHSA-zzz has no advisory record.
        self.assertEqual(out['advisory_join'], [(4, 1)])
        reach = {r[0]: r[1:] for r in out['q3_reach']}
        self.assertEqual(reach['GHSA-BBB'], (2, 9.8))
        self.assertNotIn('PYSEC-1', reach)
        # Of the control packages only toml exists here, with a single stable release.
        self.assertEqual(out['controls'], [('toml', '0.10', 1, True, False)])


if __name__ == '__main__':
    unittest.main()
