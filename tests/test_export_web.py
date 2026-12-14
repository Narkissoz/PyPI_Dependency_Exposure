"""The exposure chains that analysis/export_web.py traces for the web app.

deps.dev lists each release's resolved dependencies with their versions and depths, but not which
package pulled each one in, so trace_parents infers the parent, and records the tier of evidence
it chose it by (see its docstring). Each case below comes from a chain the site got wrong.

Same version (requests-html resolves urllib3 1.26.20 through pyppeteer, not through requests,
which ranks higher by PageRank but resolves urllib3 2.8.0):

    R 1.0  depends on A and B; resolves X 1 at depth 2 (X 1 has an advisory)
    A a1   depends on X; resolves X 2           (A has the better PageRank)
    B b1   depends on X; resolves X 1
    S 1.0  depends on A and B; resolves X 3 at depth 2 (X 3 has an advisory)

R's chain must run through B (tier 1). Neither A nor B resolves X 3, so S falls back to
PageRank and goes through A (tier 4).

A longer path (yahoo-fin resolves urllib3 1.26.20 at depth 2 through requests, but the version
comes from pyppeteer, at depth 2 itself, through requests-html):

    Y 1.0  depends on Q and H; resolves X 1 at depth 2, P at depth 2
    Q q1   depends on X; resolves X 2           (Q has the better PageRank)
    H h1   depends on P; resolves P p1
    P p1   depends on X; resolves X 1

Y's chain must be Y -> H -> P -> X 1, with P chosen at tier 2: three hops for depth 2.

An older parent version (dataget stopped at h11 0.9.0, which depends on what h11's latest no
longer does):

    O 1.0  depends on G; resolves G g2 and X 1 at depth 2
    G g2   depends on X; resolves X 1
    G g3   (latest) depends on Z only

O's chain must reach G through g2's own rows, at tier 1, and be complete.

A parent version that was not downloaded:

    U 1.0  depends on K; resolves K k1 and X 1 at depth 2
    K k9   (latest) depends on X; k1 has no rows

U's chain runs through K at tier 3: the latest release depends on X, the version is unknown.

A loop: M and N depend on each other and each resolves the other at C's version, so each is a
tier-2 parent of the other.

    C 1.0  depends on D; resolves D d1 at depth 1, M m1, N n1 and X 1 at depth 2
    D d1   depends on M, N and X; resolves M m0, N n0, X 2
    M m1   depends on X and N; resolves X 1, N n1
    N n1   depends on M; resolves M m1

X's parent is M, M's is N; N may not take M, which is already on the chain, so it falls back to
D: C -> D -> N -> M -> X 1, and the trace ends.

Needs PySpark and a Java 17+ JDK; skipped without PySpark.
"""
import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'analysis'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_pipeline import HAVE_SPARK  # noqa: E402

# The study's links: the resolved graph of each traced release (pos 1, its latest).
LINKS = ('name string, version string, pos int, dep_system string, dep string, dep_version string, depth int', [
    ('R', '1.0', 1, 'PYPI', 'A', 'a1', 1),
    ('R', '1.0', 1, 'PYPI', 'B', 'b1', 1),
    ('R', '1.0', 1, 'PYPI', 'X', '1', 2),
    ('S', '1.0', 1, 'PYPI', 'A', 'a1', 1),
    ('S', '1.0', 1, 'PYPI', 'B', 'b1', 1),
    ('S', '1.0', 1, 'PYPI', 'X', '3', 2),
    ('A', 'a1', 1, 'PYPI', 'X', '2', 1),
    ('B', 'b1', 1, 'PYPI', 'X', '1', 1),
    ('Y', '1.0', 1, 'PYPI', 'Q', 'q1', 1),
    ('Y', '1.0', 1, 'PYPI', 'H', 'h1', 1),
    ('Y', '1.0', 1, 'PYPI', 'X', '1', 2),
    ('Y', '1.0', 1, 'PYPI', 'P', 'p1', 2),
    ('O', '1.0', 1, 'PYPI', 'G', 'g2', 1),
    ('O', '1.0', 1, 'PYPI', 'X', '1', 2),
    ('U', '1.0', 1, 'PYPI', 'K', 'k1', 1),
    ('U', '1.0', 1, 'PYPI', 'X', '1', 2),
    ('C', '1.0', 1, 'PYPI', 'D', 'd1', 1),
    ('C', '1.0', 1, 'PYPI', 'M', 'm1', 2),
    ('C', '1.0', 1, 'PYPI', 'N', 'n1', 2),
    ('C', '1.0', 1, 'PYPI', 'X', '1', 2),
])
# Every downloaded release's dependency rows, as in the dependencies table.
RELEASE_DEPS = ('name string, version string, dep_system string, dep string, dep_version string, depth int', [
    *[(n, v, system, dep, dv, depth) for n, v, _, system, dep, dv, depth in LINKS[1]],
    ('Q', 'q1', 'PYPI', 'X', '2', 1),
    ('H', 'h1', 'PYPI', 'P', 'p1', 1),
    ('H', 'h1', 'PYPI', 'X', '1', 2),
    ('P', 'p1', 'PYPI', 'X', '1', 1),
    ('G', 'g2', 'PYPI', 'X', '1', 1),
    ('G', 'g3', 'PYPI', 'Z', 'z1', 1),
    ('K', 'k9', 'PYPI', 'X', '1', 1),
    ('D', 'd1', 'PYPI', 'M', 'm0', 1),
    ('D', 'd1', 'PYPI', 'N', 'n0', 1),
    ('D', 'd1', 'PYPI', 'X', '2', 1),
    ('M', 'm1', 'PYPI', 'X', '1', 1),
    ('M', 'm1', 'PYPI', 'N', 'n1', 1),
    ('N', 'n1', 'PYPI', 'M', 'm1', 1),
])
HITS = ('name string, version string, pos int, layer string, advisory string, score double, '
        'affected string, affected_version string', [
            ('R', '1.0', 1, 'deep', 'ADV-1', 7.5, 'X', '1'),
            ('B', 'b1', 1, 'direct', 'ADV-1', 7.5, 'X', '1'),
            ('S', '1.0', 1, 'deep', 'ADV-3', 5.0, 'X', '3'),
            ('Y', '1.0', 1, 'deep', 'ADV-1', 7.5, 'X', '1'),
            ('O', '1.0', 1, 'deep', 'ADV-1', 7.5, 'X', '1'),
            ('U', '1.0', 1, 'deep', 'ADV-1', 7.5, 'X', '1'),
            ('C', '1.0', 1, 'deep', 'ADV-1', 7.5, 'X', '1'),
        ])
# Direct dependencies of latest releases (G g3 no longer depends on X).
EDGES = ('src string, dst string', [('R', 'A'), ('R', 'B'), ('S', 'A'), ('S', 'B'), ('A', 'X'), ('B', 'X'),
                                    ('Y', 'Q'), ('Y', 'H'), ('Q', 'X'), ('H', 'P'), ('P', 'X'),
                                    ('O', 'G'), ('G', 'Z'), ('U', 'K'), ('K', 'X'),
                                    ('C', 'D'), ('D', 'M'), ('D', 'N'), ('D', 'X'), ('M', 'X'),
                                    ('M', 'N'), ('N', 'M')])
# A ranks above B and Q above P, so PageRank alone picks A and Q.
INFLUENCE = ('name string, pagerank_rank long', [
    ('X', 1), ('A', 2), ('Q', 3), ('B', 4), ('D', 5), ('M', 6), ('N', 7), ('H', 8), ('P', 9),
    ('G', 10), ('K', 11), ('Z', 12), ('R', 13), ('S', 14), ('Y', 15), ('C', 16), ('O', 17), ('U', 18)])
LATEST = {'R': '1.0', 'S': '1.0', 'A': 'a1', 'B': 'b1', 'X': '3', 'Y': '1.0', 'Q': 'q1', 'H': 'h1',
          'P': 'p1', 'C': '1.0', 'D': 'd1', 'M': 'm1', 'N': 'n1', 'O': '1.0', 'G': 'g3',
          'U': '1.0', 'K': 'k9', 'Z': 'z1'}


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
        trace_parents(cls.spark, s, targets, frame(EDGES), frame(INFLUENCE), frame(RELEASE_DEPS), staging)
        cls.up, cls.spread, cls.direct = exposure_traces(staging, LATEST)

    @classmethod
    def tearDownClass(cls):
        cls.spark.stop()
        cls.tmp.cleanup()

    def chain(self, root):
        (trace,) = self.up[root]
        return trace

    # Hops are [name, version the release resolves, 1 if latest, tier].

    def test_parent_resolving_the_same_version_wins(self):
        affected, version, advisories, cvss, hops, complete = self.chain('R')
        self.assertEqual((affected, version, advisories, cvss, complete), ('X', '1', 1, 7.5, True))
        self.assertEqual(hops, [['B', 'b1', 1, 1], ['X', '1', 0, 1]])

    def test_pagerank_breaks_the_tie_when_no_parent_resolves_the_version(self):
        self.assertEqual(self.chain('S')[4], [['A', 'a1', 1, 4], ['X', '3', 1, 1]])

    def test_exposure_is_passed_on_by_the_true_parent(self):
        # B passes X 1 on to R; A passes on only S, whose X 3 neither of them resolves.
        self.assertEqual(dict(self.spread['B']), {'b1': {'R'}})
        self.assertEqual(dict(self.direct['B']), {'b1': {'R'}})
        self.assertEqual(dict(self.spread['A']), {'a1': {'S'}})

    def test_direct_dependency_is_its_own_chain(self):
        affected, version, _, _, hops, complete = self.chain('B')
        self.assertEqual((affected, version, hops, complete), ('X', '1', [['X', '1', 0, 1]], True))

    def test_same_version_parent_on_a_longer_path_wins(self):
        affected, version, advisories, cvss, hops, complete = self.chain('Y')
        self.assertEqual((affected, version, advisories, cvss, complete), ('X', '1', 1, 7.5, True))
        self.assertEqual(hops, [['H', 'h1', 1, 1], ['P', 'p1', 1, 2], ['X', '1', 0, 1]])
        self.assertEqual(dict(self.spread['P']), {'p1': {'Y'}})
        self.assertEqual(dict(self.direct['H']), {'h1': {'Y'}})
        self.assertNotIn('Q', self.spread)

    def test_older_parent_version_is_read_from_its_own_release(self):
        affected, version, _, _, hops, complete = self.chain('O')
        self.assertEqual(hops, [['G', 'g2', 0, 1], ['X', '1', 0, 1]])
        self.assertTrue(complete)

    def test_parent_version_not_downloaded_is_tier_3(self):
        affected, version, _, _, hops, complete = self.chain('U')
        self.assertEqual(hops, [['K', 'k1', 0, 3], ['X', '1', 0, 1]])
        self.assertTrue(complete)

    def test_a_loop_of_same_version_parents_ends(self):
        affected, version, _, _, hops, complete = self.chain('C')
        names = [n for n, *_ in hops]
        self.assertEqual(names, ['D', 'N', 'M', 'X'])
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual([t for *_, t in hops], [4, 2, 2, 1])
        self.assertTrue(complete)


class ExposureTraceLoop(unittest.TestCase):
    """exposure_traces on its own (no Spark): a cycle in the staged parents stops the walk."""

    def test_a_cycle_in_the_parents_stops_the_chain(self):
        from export_web import exposure_traces
        with tempfile.TemporaryDirectory() as tmp:
            staging = Path(tmp)
            pd.DataFrame([('C', 'X', '1', 1, 7.5, 3)], columns=[
                'name', 'affected', 'affected_version', 'advisories', 'max_score', 'depth',
            ]).to_parquet(staging/'trace_targets')
            # X's parent is M, M's is N, N's is M again: no chain to depth 1.
            pd.DataFrame([('C', 'X', '1', 'M', 2, 'm1', 2), ('C', 'M', 'm1', 'N', 2, 'n1', 2),
                          ('C', 'N', 'n1', 'M', 2, 'm1', 2)], columns=[
                'name', 'node', 'version', 'parent', 'parent_depth', 'parent_version', 'tier',
            ]).to_parquet(staging/'trace_parents')
            up, spread, direct = exposure_traces(staging, {})
        (trace,) = up['C']
        self.assertEqual([n for n, *_ in trace[4]], ['N', 'M', 'X'])
        self.assertFalse(trace[5])
        self.assertEqual(dict(direct), {})


if __name__ == '__main__':
    unittest.main()
