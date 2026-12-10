"""Check results/extended/ against the published study in results/ and for internal consistency.

  python checks/check_extended.py [EXTENDED_DIR]

The extended run recomputes some study quantities from a five-release download, so they must
equal the study: the latest release pair (Q4), the latest exposure (Q2), direct dependents (Q1)
and the review ranking (Q5). PageRank must have converged and sum to 1, exposure split by
advisory kind must be consistent with the total, and the ecosystem tables must add up to the
inventory. Exits with status 1 on any failure.
"""
import argparse
import csv
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def read(path):
    with path.open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('extended', type=Path, nargs='?', default=ROOT/'results/extended')
    a = ap.parse_args()
    study = {name: read(ROOT/'results'/f'{name}.csv')
             for name in ['q1_top', 'q1_concentration', 'q2_exposure', 'q4_changes', 'q5_candidates', 'inventory']}
    ext = {p.stem: read(p) for p in a.extended.glob('*.csv')}
    checks = []

    def check(label, ok, detail=''):
        checks.append(ok)
        print(f'{"ok  " if ok else "FAIL"} {label}' + (f'  ({detail})' if detail else ''))

    step = next(r for r in ext['trend_changes'] if r['cohort'] == 'all' and r['newer'] == '1')
    for r in study['q4_changes']:
        check(f'latest pair, {r["change_class"]}', step[r['change_class']] == r['pairs'],
              f'{step[r["change_class"]]} vs {r["pairs"]}')

    latest = next(r for r in ext['trend_exposure'] if r['cohort'] == 'all' and r['pos'] == '1')
    q2 = study['q2_exposure'][0]
    for ours, theirs in [('roots', 'denominator'), ('exposed', 'any_layer'), ('root_self', 'root_self'),
                         ('direct', 'direct'), ('deep', 'deep')]:
        check(f'latest exposure, {theirs}', latest[ours] == q2[theirs], f'{latest[ours]} vs {q2[theirs]}')

    influence = {r['name']: r for r in ext['influence_top']}
    shared = [r for r in study['q1_top'] if r['name'] in influence]
    check('direct dependents of Q1 top packages',
          all(influence[r['name']]['dependents'] == r['dependents'] and
              influence[r['name']]['direct_rank'] == r['degree_rank'] for r in shared),
          f'{len(shared)} of {len(study["q1_top"])} Q1 packages listed')

    pr = ext['pagerank_summary'][0]
    check('PageRank converged', pr['converged'].lower() == 'true', f'{pr["iterations"]} iterations, change {pr["last_change"]}')
    check('PageRank sums to 1', math.isclose(float(pr['pagerank_total']), 1.0, abs_tol=1e-9), pr['pagerank_total'])
    check('PageRank graph is the Q1 graph', pr['edges'] == study['q1_concentration'][0]['edges'],
          f'{pr["edges"]} edges')

    q5 = {r['name']: r for r in study['q5_candidates']}
    direct = {r['name']: r for r in ext['review_by_measure'] if r['measure'] == 'direct'}
    check('review by direct dependents is Q5',
          set(direct) == set(q5) and all(
              float(direct[n]['influence']) == float(q5[n]['dependents'])
              and direct[n]['review_rank'] == q5[n]['review_rank']
              and direct[n]['alternate_rank'] == q5[n]['alternate_rank'] for n in q5),
          f'{len(direct)} candidates')

    changes = {r['kind']: r for r in ext['changes_by_kind']}
    check('all-advisory changes are Q4',
          all(changes['all'][r['change_class']] == r['pairs'] for r in study['q4_changes']))
    check('vulnerability-only changes cover the same pairs', changes['vulnerability']['pairs'] == changes['all']['pairs'])
    kinds = {r['kind']: r for r in ext['exposure_by_kind']}
    check('all-advisory exposure is Q2', (kinds['all']['roots'], kinds['all']['exposed']) == (q2['denominator'], q2['any_layer']))
    exposed = {k: int(r['exposed']) for k, r in kinds.items()}
    check('exposure by kind adds up',
          max(exposed['vulnerability'], exposed['malicious']) <= exposed['all'] <= exposed['vulnerability'] + exposed['malicious'],
          ', '.join(f'{k} {v}' for k, v in exposed.items()))

    eco = ext['ecosystem_summary'][0]
    check('versions as in the inventory', eco['versions'] == study['inventory'][0]['versions'], eco['versions'])
    check('monthly versions add up', sum(int(r['versions']) for r in ext['releases_by_month']) == int(eco['versions_with_date']))
    check('advisories by year add up', sum(int(r['advisories']) for r in ext['advisories_by_year']) == int(eco['advisory_components']))
    check('malicious reports by year add up',
          sum(int(r['malicious']) for r in ext['advisories_by_year']) == int(eco['malicious_advisories']))
    check('exposure by age covers the latest complete releases',
          sum(int(r['roots']) for r in ext['exposure_by_age']) == int(q2['denominator']))

    failed = checks.count(False)
    print(f'{len(checks) - failed} of {len(checks)} checks passed.')
    sys.exit(1 if failed else 0)


if __name__ == '__main__':
    main()
