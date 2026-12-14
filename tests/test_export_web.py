"""The exposure chains that analysis/export_web.py traces for the web app.

deps.dev lists each release's resolved dependencies with their versions and depths, but not which
package pulled each one in, so trace_parents infers the parent. This builds the case from the site
where that went wrong: requests-html resolves urllib3 1.26.20 because pyppeteer keeps urllib3
below 2, yet the chain was credited to requests, which ranks higher by PageRank but resolves
urllib3 2.8.0 itself.

Synthetic graph (latest releases only):

    R 1.0  depends on A and B; resolves X 1 at depth 2 (X 1 has an advisory)
    A a1   depends on X; resolves X 2           (A has the better PageRank)
    B b1   depends on X; resolves X 1
    S 1.0  depends on A and B; resolves X 3 at depth 2 (X 3 has an advisory)

R's chain must run through B, the parent that resolves the same X. Neither A nor B resolves X 3,
so S falls back to the PageRank rule and goes through A. Needs PySpark and a Java 17+ JDK;
skipped without PySpark.
"""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'analysis'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_pipeline import HAVE_SPARK  # noqa: E402

LINKS = ('name string, version string, pos int, dep_system string, dep string, dep_version string, depth int', [
    ('R', '1.0', 1, 'PYPI', 'A', 'a1', 1),
    ('R', '1.0', 1, 'PYPI', 'B', 'b1', 1),
    ('R', '1.0', 1, 'PYPI', 'X', '1', 2),
    ('S', '1.0', 1, 'PYPI', 'A', 'a1', 1),
    ('S', '1.0', 1, 'PYPI', 'B', 'b1', 1),
    ('S', '1.0', 1, 'PYPI', 'X', '3', 2),
    ('A', 'a1', 1, 'PYPI', 'X', '2', 1),
    ('B', 'b1', 1, 'PYPI', 'X', '1', 1),
])
HITS = ('name string, version string, pos int, layer string, advisory string, score double, '
        'affected string, affected_version string', [
            ('R', '1.0', 1, 'deep', 'ADV-1', 7.5, 'X', '1'),
            ('B', 'b1', 1, 'direct', 'ADV-1', 7.5, 'X', '1'),
            ('S', '1.0', 1, 'deep', 'ADV-3', 5.0, 'X', '3'),
        ])
EDGES = ('src string, dst string', [('R', 'A'), ('R', 'B'), ('S', 'A'), ('S', 'B'), ('A', 'X'), ('B', 'X')])
# A ranks above B, so the old rule picked A for both releases.
INFLUENCE = ('name string, pagerank_rank long', [('X', 1), ('A', 2), ('B', 3), ('R', 4), ('S', 5)])
LATEST = {'R': '1.0', 'S': '1.0', 'A': 'a1', 'B': 'b1', 'X': '3'}


@unittest.skipUnless(HAVE_SPARK, 'PySpark is not installed')
class ExposureTrace(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from pyspark.sql import SparkSession
        from export_web import exposure_traces, trace_parents, trace_targets
        cls.spark = (SparkSession.builder.master('local[2]').appName('export_web tests')
                     .config('spark.ui.enabled', 'false').config('spark.sql.shuffle.partitions', '2')
                     .getOrCreate())
        cls.tmp = tempfile.TemporaryDirectory()
        staging = Path(cls.tmp.name)
        frame = lambda spec: cls.spark.createDataFrame(spec[1], spec[0])
        s = {'links': frame(LINKS), 'hits': frame(HITS)}
        trace_targets(s).write.parquet(str(staging/'trace_targets'))
        targets = cls.spark.read.parquet(str(staging/'trace_targets'))
        trace_parents(cls.spark, s, targets, frame(EDGES), frame(INFLUENCE), staging)
        cls.up, cls.spread, cls.direct = exposure_traces(staging, LATEST)

    @classmethod
    def tearDownClass(cls):
        cls.spark.stop()
        cls.tmp.cleanup()

    def chain(self, root):
        (trace,) = self.up[root]
        return trace

    def test_parent_resolving_the_same_version_wins(self):
        affected, version, advisories, cvss, hops, complete = self.chain('R')
        self.assertEqual((affected, version, advisories, cvss, complete), ('X', '1', 1, 7.5, True))
        self.assertEqual(hops, [['B', 'b1', 1], ['X', '1', 0]])

    def test_pagerank_breaks_the_tie_when_no_parent_resolves_the_version(self):
        self.assertEqual(self.chain('S')[4], [['A', 'a1', 1], ['X', '3', 1]])

    def test_exposure_is_passed_on_by_the_true_parent(self):
        # B passes X 1 on to R; A passes on only S, whose X 3 neither of them resolves.
        self.assertEqual(dict(self.spread['B']), {'b1': {'R'}})
        self.assertEqual(dict(self.direct['B']), {'b1': {'R'}})
        self.assertEqual(dict(self.spread['A']), {'a1': {'S'}})

    def test_direct_dependency_is_its_own_chain(self):
        affected, version, _, _, hops, complete = self.chain('B')
        self.assertEqual((affected, version, hops, complete), ('X', '1', [['X', '1', 0]], True))


if __name__ == '__main__':
    unittest.main()
