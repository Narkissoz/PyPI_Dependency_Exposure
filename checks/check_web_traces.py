"""Count how well the exposure chains in the site data hold up, to compare exports.

Reads every package shard in web/public/data/packages/ (or the folder given) and prints:
the chains, those of one hop, the incomplete ones (and of those, how many stop at an older
version), a check of the last hop of every longer chain, the parents most often wrong, and the
hops per evidence tier.

The last hop runs from a parent P to the vulnerable package X at version V. It is
  verified     P is at its latest version, its record is complete and its advisories list X at V
  wrong        P is at its latest version, its advisory list is not cut short, and X at V is not in it
  truncated    P is at its latest version but its advisory list is cut short, so it cannot tell
  old parent   P is at an older version, whose advisories the site does not have

Run: python checks/check_web_traces.py [packages folder]
"""
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TIER_NAMES = {1: 'tier 1 (shallower, same version)', 2: 'tier 2 (as deep or deeper, same version)',
              3: 'tier 3 (version unknown)', 4: 'tier 4 (other version, by PageRank)',
              None: 'no tier recorded'}


def records(folder):
    for shard in sorted(folder.glob('*.json')):
        if shard.name != 'index.json':
            yield from json.loads(shard.read_text(encoding='utf-8'))


def main():
    folder = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT/'web'/'public'/'data'/'packages'
    packages = {r['n']: r for r in records(folder)}
    advisories = {n: {(row[2], row[3]) for row in r.get('a', [])} for n, r in packages.items()}

    count = Counter()
    wrong_parents, tiers = Counter(), Counter()
    for record in packages.values():
        for affected, version, _, _, hops, complete in record.get('t', []):
            count['chains'] += 1
            for hop in hops:
                tiers[hop[3] if len(hop) > 3 else None] += 1
            if not complete:
                count['incomplete'] += 1
                if not hops[0][2]:
                    count['incomplete, top hop at an older version'] += 1
            if len(hops) == 1:
                count['one hop'] += 1
                continue
            parent, _, parent_latest = hops[-2][:3]
            p = packages.get(parent, {})
            if not parent_latest:
                count['last hop: old parent'] += 1
            elif p.get('s') == 'complete' and (affected, version) in advisories.get(parent, ()):
                count['last hop: verified'] += 1
            elif p.get('more'):
                count['last hop: truncated'] += 1
            else:
                count['last hop: wrong'] += 1
                wrong_parents[parent] += 1

    width = max(map(len, count)) + 2
    for key in ['chains', 'one hop', 'incomplete', 'incomplete, top hop at an older version',
                'last hop: verified', 'last hop: wrong', 'last hop: old parent', 'last hop: truncated']:
        print(f'{key:<{width}}{count[key]:>9,}')
    print('\nmost often wrong parents (last hop):')
    for name, n in wrong_parents.most_common(15):
        print(f'  {name:<{width - 2}}{n:>9,}')
    print('\nhops per tier:')
    for tier in sorted(tiers, key=lambda t: (t is None, t or 0)):
        print(f'  {TIER_NAMES.get(tier, tier):<44}{tiers[tier]:>9,}')


if __name__ == '__main__':
    main()
