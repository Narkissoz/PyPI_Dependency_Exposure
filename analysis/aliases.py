"""Group advisory records that describe the same vulnerability under different identifiers.

deps.dev lists an advisory once per source (GHSA, OSV, ...), with the other identifiers it is
known by in `aliases`. Records that share any identifier, directly or through a chain of
aliases, form one component. Each component gets one canonical identifier, preferring a CVE ID,
then a GHSA ID, then the alphabetically first ID, and the highest CVSS v3 score of its records.
The BigQuery script computes the same components with an iterative label propagation.
"""


class DisjointSets:
    """Union-find over hashable keys, with path halving."""

    def __init__(self):
        self.parent = {}

    def find(self, key):
        self.parent.setdefault(key, key)
        while self.parent[key] != key:
            self.parent[key] = self.parent[self.parent[key]]
            key = self.parent[key]
        return key

    def union(self, a, b):
        self.parent[self.find(a)] = self.find(b)


def identifiers(record):
    """The record's own ID and its aliases, upper-cased, skipping empty values."""
    return [token.upper() for token in [record['id'], *(record['aliases'] or [])] if token]


def canonical_order(identifier):
    """Sort key for choosing a component's name: CVE first, then GHSA, then anything else."""
    kind = 0 if identifier.startswith('CVE-') else 1 if identifier.startswith('GHSA-') else 2
    return kind, identifier


def canonicalize(records):
    """Assign every advisory record to its component.

    records: rows with 'source', 'id', 'aliases' (a list or None) and 'cvss' (a number or None),
    such as Spark Rows or dicts. Returns one (source, id, canonical_id, max_cvss) tuple per record,
    in input order. max_cvss is a float, or None when no record of the component has a score.
    """
    records = list(records)
    sets = DisjointSets()
    for r in records:
        for token in identifiers(r):
            sets.union(('identifier', token), (r['source'], r['id']))
    names, scores = {}, {}
    for r in records:
        component = sets.find((r['source'], r['id']))
        names.setdefault(component, set()).update(identifiers(r))
        if r['cvss'] is not None:
            scores[component] = max(scores.get(component, float(r['cvss'])), float(r['cvss']))
    canonical = {component: min(ids, key=canonical_order) for component, ids in names.items()}
    result = []
    for r in records:
        component = sets.find((r['source'], r['id']))
        result.append((r['source'], r['id'], canonical[component], scores.get(component)))
    return result
