"""analysis/cluster_map.py must not depend on the order Spark wrote the staged tables in.

export_web.py stages the package edges and records with Spark, which writes rows in no fixed
order. Louvain and the placement depend on the order of the nodes, so load() sorts the names and
the links; two copies of the same tables in different row orders must load identically. Needs
networkx, scipy and pyarrow (see requirements.txt); skipped without them. No Spark needed.
"""
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'analysis'))
HAVE_DEPENDENCIES = all(importlib.util.find_spec(m) for m in ('networkx', 'scipy', 'pyarrow', 'pandas'))

EDGES = [('app', 'requests'), ('app', 'numpy'), ('cli', 'requests'), ('requests', 'urllib3'),
         ('requests', 'idna'), ('lab', 'numpy'), ('lab', 'pandas'), ('pandas', 'numpy')]
PACKAGES = [('app', 'complete', 0, 1, 0, 0), ('cli', 'complete', 0, 0, 1, 0),
            ('requests', 'complete', 0, 0, 0, 2), ('numpy', 'complete', 0, 0, 0, 3),
            ('pandas', 'incomplete', None, None, None, 1), ('lab', 'complete', 0, 0, 0, 0),
            ('urllib3', 'complete', 1, 0, 0, 2), ('idna', 'complete', 0, 0, 0, 2)]
COLUMNS = ['name', 'status', 'self_hit', 'direct_hit', 'deep_hit', 'transitive_dependents']


@unittest.skipUnless(HAVE_DEPENDENCIES, 'networkx, scipy, pyarrow or pandas is not installed')
class LoadOrder(unittest.TestCase):
    def staged(self, folder, edges, packages):
        """Write the two staged tables cluster_map.py reads, rows in the given order."""
        import pandas as pd
        folder.mkdir()
        pd.DataFrame(edges, columns=['src', 'dst']).to_parquet(folder/'all_edges')
        pd.DataFrame(packages, columns=COLUMNS).to_parquet(folder/'packages')
        return folder

    def load_from(self, folder):
        import cluster_map
        previous, cluster_map.STAGING = cluster_map.STAGING, folder
        try:
            return cluster_map.load()
        finally:
            cluster_map.STAGING = previous

    def test_row_order_does_not_change_what_is_loaded(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = self.load_from(self.staged(Path(tmp)/'first', EDGES, PACKAGES))
            second = self.load_from(self.staged(Path(tmp)/'second', EDGES[::-1], PACKAGES[3:] + PACKAGES[:3]))
        names, src, dst, packages = first
        self.assertEqual(list(names), sorted(names))
        self.assertEqual(list(names), list(second[0]))
        self.assertEqual(src.tolist(), second[1].tolist())
        self.assertEqual(dst.tolist(), second[2].tolist())
        self.assertTrue(packages.equals(second[3]))
        # the links are kept, sorted by (src, dst)
        pairs = [(names[a], names[b]) for a, b in zip(src, dst)]
        self.assertEqual(pairs, sorted(EDGES))


if __name__ == '__main__':
    unittest.main()
