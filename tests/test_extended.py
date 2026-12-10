"""The extended analyses (analysis/extended.py) on the synthetic snapshot of test_pipeline.py.

The extended tables must agree with the study where they overlap (the latest pair, the latest
exposure, direct dependents, the review ranking), PageRank must match a plain-Python power
iteration, malicious-package reports must be found through aliases, and the ecosystem tables must
add up. The synthetic snapshot gets one extra advisory here: GHSA-mmm on core 1.0, an alias of the
malicious-package report MAL-2026-1. Needs PySpark and a Java 17+ JDK; skipped without PySpark.
"""
import copy
import json
import math
import sys
import tempfile
import unittest
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'analysis'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_pipeline import DATA as STUDY_DATA, HAVE_SPARK, T  # noqa: E402

DATA = copy.deepcopy(STUDY_DATA)
DATA['annotations'][1].append(('core', '1.0', 'GHSA', 'GHSA-mmm'))
DATA['advisories'][1].append(('GHSA', 'GHSA-mmm', ['MAL-2026-1'], None, None, None, T))

RELEASES = 3  # app has three stable releases in the synthetic data


def reference_pagerank(edges, damping, iterations=500):
    """Plain-Python PageRank with the same dangling-node rule as extended.pagerank."""
    nodes = sorted({v for edge in edges for v in edge})
    n = len(nodes)
    targets = defaultdict(list)
    for src, dst in edges:
        targets[src].append(dst)
    rank = {v: 1 / n for v in nodes}
    for _ in range(iterations):
        dangling = sum(rank[v] for v in nodes if not targets[v])
        updated = {v: (1 - damping) / n + damping * dangling / n for v in nodes}
        for src, dsts in targets.items():
            for dst in dsts:
                updated[dst] += damping * rank[src] / len(dsts)
        rank = updated
    return rank


def table(df):
    return [r.asDict() for r in df.collect()]


@unittest.skipUnless(HAVE_SPARK, 'PySpark is not installed')
class ExtendedAnalyses(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from pyspark.sql import SparkSession
        from extended import extended_results
        from pipeline import load_inputs, results
        cls.spark = (SparkSession.builder.master('local[2]').appName('extended tests')
                     .config('spark.ui.enabled', 'false').config('spark.sql.shuffle.partitions', '2')
                     .config('spark.sql.session.timeZone', 'UTC').getOrCreate())
        cls.tmp = tempfile.TemporaryDirectory()
        for name, (schema, rows) in DATA.items():
            cls.spark.createDataFrame(rows, schema).write.parquet(f'{cls.tmp.name}/{name}')
        cfg = json.loads((ROOT/'conf/study.json').read_text())
        cfg['download_releases'] = RELEASES
        cls.study = {name: table(df) for name, df in
                     results(cls.spark, load_inputs(cls.spark, cls.tmp.name, cfg['study_releases']), cfg).items()}
        cls.ext = {name: table(df) for name, df in
                   extended_results(cls.spark, load_inputs(cls.spark, cls.tmp.name, RELEASES), cfg).items()}

    @classmethod
    def tearDownClass(cls):
        cls.spark.stop()
        cls.tmp.cleanup()

    def test_latest_pair_is_the_study_q4(self):
        step = next(r for r in self.ext['trend_changes'] if r['cohort'] == 'all' and r['newer'] == 1)
        q4 = {r['change_class']: r['pairs'] for r in self.study['q4_changes']}
        self.assertEqual(step['pairs'], sum(q4.values()))
        for change_class in ['unchanged', 'reduced', 'introduced', 'mixed']:
            self.assertEqual(step[change_class], q4.get(change_class, 0), change_class)

    def test_trend_steps_and_cohorts(self):
        steps = {(r['cohort'], r['older'], r['newer']): r['pairs'] for r in self.ext['trend_changes']}
        # app 1.0 -> 1.1 is the only complete older pair; app is the only balanced package.
        self.assertEqual(steps[('all', 3, 2)], 1)
        self.assertEqual(steps[('balanced', 2, 1)], 1)
        self.assertEqual(self.ext['ecosystem_summary'][0]['balanced_packages'], 1)

    def test_latest_exposure_is_the_study_q2(self):
        latest = next(r for r in self.ext['trend_exposure'] if r['cohort'] == 'all' and r['pos'] == 1)
        q2 = self.study['q2_exposure'][0]
        self.assertEqual((latest['roots'], latest['exposed'], latest['root_self'], latest['direct'], latest['deep']),
                         (q2['denominator'], q2['any_layer'], q2['root_self'], q2['direct'], q2['deep']))

    def test_direct_dependents_match_q1(self):
        q1 = {r['name']: r['dependents'] for r in self.study['q1_top']}
        for r in self.ext['influence_top']:
            self.assertEqual(r['dependents'], q1.get(r['name'], 0), r['name'])

    def test_pagerank_matches_plain_python(self):
        from extended import pagerank
        edges = [('a', 'b'), ('a', 'c'), ('b', 'c'), ('c', 'a'), ('d', 'c'), ('d', 'e')]
        ranks, summary = pagerank(self.spark.createDataFrame(edges, 'src string, dst string'), 0.85, 500, 1e-12)
        expected = reference_pagerank(edges, 0.85)
        got = {r['name']: r['pagerank'] for r in ranks.collect()}
        self.assertEqual(set(got), set(expected))
        for v in expected:
            self.assertTrue(math.isclose(got[v], expected[v], rel_tol=1e-9), (v, got[v], expected[v]))
        self.assertTrue(summary['converged'])
        self.assertAlmostEqual(summary['pagerank_total'], 1.0, places=12)
        self.assertEqual((summary['nodes'], summary['edges'], summary['dangling']), (5, 6, 1))

    def test_pagerank_on_the_snapshot(self):
        summary = self.ext['pagerank_summary'][0]
        self.assertTrue(summary['converged'])
        self.assertAlmostEqual(summary['pagerank_total'], 1.0, places=9)
        self.assertEqual(summary['edges'], self.study['q1_concentration'][0]['edges'])
        pairs = {(r['measure_a'], r['measure_b']) for r in self.ext['influence_agreement']}
        self.assertEqual(pairs, {('direct', 'pagerank'), ('direct', 'transitive'), ('transitive', 'pagerank')})

    def test_transitive_dependents(self):
        by_name = {r['name']: r for r in self.ext['influence_top']}
        # core 1.0 is reached by app 2.0 (depth 2) and web 2 (depth 2); lib 1.1 reaches it with a NULL depth.
        self.assertEqual(by_name['core']['transitive_dependents'], 2)
        self.assertEqual(by_name['core']['dependents'], 0)

    def test_review_by_direct_measure_is_the_study_q5(self):
        q5 = {r['name']: r for r in self.study['q5_candidates']}
        direct = [r for r in self.ext['review_by_measure'] if r['measure'] == 'direct']
        self.assertEqual({r['name'] for r in direct}, set(q5))
        for r in direct:
            expected = q5[r['name']]
            self.assertEqual((r['influence'], r['review_rank'], r['alternate_rank']),
                             (expected['dependents'], expected['review_rank'], expected['alternate_rank']), r['name'])
            self.assertEqual(r['review_score'] is None, expected['review_score'] is None, r['name'])
        self.assertEqual({r['measure'] for r in self.ext['review_by_measure']}, {'direct', 'transitive', 'pagerank'})

    def test_malicious_reports_found_through_aliases(self):
        self.assertEqual(self.ext['ecosystem_summary'][0]['malicious_advisories'], 1)
        self.assertEqual(sum(r['malicious'] for r in self.ext['advisories_by_year']), 1)
        kinds = {r['kind']: r for r in self.ext['exposure_by_kind']}
        q2 = self.study['q2_exposure'][0]
        self.assertEqual((kinds['all']['roots'], kinds['all']['exposed']), (q2['denominator'], q2['any_layer']))
        # core 1.0 also carries GHSA-bbb, so the malicious report adds exposure but no exposed root.
        self.assertGreater(kinds['malicious']['exposed'], 0)
        self.assertEqual(kinds['vulnerability']['exposed'], kinds['all']['exposed'])

    def test_changes_by_kind(self):
        changes = {r['kind']: r for r in self.ext['changes_by_kind']}
        q4 = {r['change_class']: r['pairs'] for r in self.study['q4_changes']}
        for change_class in ['unchanged', 'reduced', 'introduced', 'mixed']:
            self.assertEqual(changes['all'][change_class], q4.get(change_class, 0), change_class)
        self.assertEqual(changes['vulnerability']['pairs'], changes['all']['pairs'])

    def test_ecosystem_tables_add_up(self):
        summary = self.ext['ecosystem_summary'][0]
        self.assertEqual(sum(r['versions'] for r in self.ext['releases_by_month']), summary['versions_with_date'])
        self.assertEqual(summary['versions'], len(DATA['versions'][1]))
        self.assertEqual(sum(r['advisories'] for r in self.ext['advisories_by_year']), summary['advisory_components'])
        self.assertEqual(sum(r['roots'] for r in self.ext['exposure_by_age']),
                         self.study['q2_exposure'][0]['denominator'])


if __name__ == '__main__':
    unittest.main()
