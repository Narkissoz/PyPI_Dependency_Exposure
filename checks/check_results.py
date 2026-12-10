"""Independent check of the full study with plain Python sets, plus reconciliation of its tables.

1. Replay: checks/pilot_export.csv is a frozen BigQuery extract for nine chosen packages (versions,
   dependency edges, advisory annotations and the advisory catalog). For each package the script
   selects the two highest stable releases, builds each release's advisory set (its own advisories
   plus those of every resolved dependency) and compares the added and removed advisories with the
   study's results/q4_examples.csv. The selected pairs must also match the PyPI registry controls
   in checks/stage1/snapshot_results.csv.
2. Reconciliation: the published tables must agree with each other (overlap cells add up to the
   exposure counts, change classes to the pair count, severity groups to the reach table).

Writes checks/pilot_pairs.csv and checks/validation.json. Stops with an AssertionError on a mismatch.
"""
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'analysis'))
from aliases import canonicalize  # noqa: E402

CHANGE_CLASSES = {'introduced', 'unchanged', 'mixed', 'reduced'}
# Columns of pilot_pairs.csv and the q4_examples.csv columns they must equal.
COMPARED = [('added', 'added'), ('removed', 'removed'),
            ('latest_count', 'n_advisories'), ('previous_count', 'previous_advisories')]


def read(path):
    with path.open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def load_pilot():
    """The pilot extract grouped by kind: lookup, versions, edges and catalog."""
    groups = defaultdict(list)
    for row in read(ROOT/'checks/pilot_export.csv'):
        groups[row['kind']].append(json.loads(row['payload']))
    return groups


def advisory_sets(groups):
    """Canonical advisories annotated on each (name, version) of the extract."""
    canonical = {(source, aid): name for source, aid, name, _ in canonicalize(groups['catalog'])}
    return {(r['name'], r['version']): {canonical.get((a['Source'], a['SourceID']), f"{a['Source']}/{a['SourceID']}")
                                       for a in r['adv']}
            for r in groups['lookup'] + groups['versions']}


def replay(groups):
    """Previous and latest stable release of every pilot package with their advisory set sizes and changes."""
    advisories = advisory_sets(groups)
    stable = defaultdict(list)
    for r in groups['versions']:
        if r['stable'] and r['ordinal'] is not None:
            stable[r['name']].append(r)
    dependencies = defaultdict(set)
    for r in groups['edges']:
        target = (r['dep'], r['dep_version'])
        assert target in advisories, f'dependency {target} missing from the extract'
        dependencies[r['name'], r['version']].add(target)
    pairs = {}
    for name, releases in stable.items():
        latest, previous = sorted(releases, key=lambda r: r['ordinal'], reverse=True)[:2]
        sets = []
        for release in [latest, previous]:
            assert release['processed'] and release['error'] is False, (name, release['version'])
            key = (name, release['version'])
            sets.append(set().union(advisories[key], *(advisories[d] for d in dependencies[key])))
        new, old = sets
        pairs[name] = dict(name=name, latest=latest['version'], previous=previous['version'],
                           latest_count=len(new), previous_count=len(old),
                           added=len(new - old), removed=len(old - new))
    return pairs


def check_replay(pairs):
    """The replayed pairs equal the study's examples and the registry controls."""
    compared = []
    for example in read(ROOT/'results/q4_examples.csv'):
        if example['name'] in pairs:
            ours = pairs[example['name']]
            for mine, theirs in COMPARED:
                assert ours[mine] == int(example[theirs]), (example['name'], mine)
            compared.append(example['change_class'])
    assert set(compared) == CHANGE_CLASSES, compared
    for control in read(ROOT/'checks/stage1/snapshot_results.csv'):
        ours = pairs[control['package']]
        assert (ours['latest'], ours['previous']) == (control['highest_stable'], control['preceding_stable'])
    return compared


def reconcile_tables():
    """The published result tables agree with each other."""
    exposure = read(ROOT/'results/q2_exposure.csv')[0]
    cells = read(ROOT/'results/q2_overlap.csv')
    assert sum(int(c['roots']) for c in cells) == int(exposure['denominator'])
    exposed = [c for c in cells if any(int(c[layer]) for layer in ['self_hit', 'direct_hit', 'deep_hit'])]
    assert sum(int(c['roots']) for c in exposed) == int(exposure['any_layer'])
    for layer, total in [('self_hit', 'root_self'), ('direct_hit', 'direct'), ('deep_hit', 'deep')]:
        assert sum(int(c['roots']) * int(c[layer]) for c in cells) == int(exposure[total]), layer
    pairs = sum(int(r['pairs']) for r in read(ROOT/'results/q4_changes.csv'))
    assert pairs == int(read(ROOT/'results/volume.csv')[0]['pairs_rows'])
    assert pairs == sum(int(r['pairs']) for r in read(ROOT/'results/q4_profiles.csv'))
    assert sum(int(r['advisories']) for r in read(ROOT/'results/severity.csv')) == len(read(ROOT/'results/q3_reach.csv'))


def main():
    start = perf_counter()
    groups = load_pilot()
    pairs = replay(groups)
    compared = check_replay(pairs)
    reconcile_tables()
    with (ROOT/'checks/pilot_pairs.csv').open('w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(next(iter(pairs.values()))))
        writer.writeheader()
        writer.writerows(pairs[name] for name in sorted(pairs))
    audit = {'engine': 'Python set operations', 'packages': len(pairs), 'compared_change_classes': sorted(compared),
             'matched_version_pairs': 3, 'lookup_misses': 0, 'input_rows': {k: len(v) for k, v in groups.items()},
             'seconds': round(perf_counter() - start, 3)}
    (ROOT/'checks/validation.json').write_text(json.dumps(audit, indent=2))
    print(audit)


if __name__ == '__main__':
    main()
