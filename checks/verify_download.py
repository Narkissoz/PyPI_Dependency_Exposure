"""Check a local download from extract.py --out against its manifest and reference row counts.

  python checks/verify_download.py data/raw/2026-10-12
  python checks/verify_download.py data/raw/2026-10-12 --record

Exits with status 1 on any mismatch. versions, annotations, advisories and repos must equal
results/volume.csv, the counts of the same queries in the team's full BigQuery run. The
dependencies table depends on the number of releases per package: with the study's 2 it is
also checked against volume.csv; otherwise against checks/expected_counts.json. --record
writes that reference after the other four tables have matched, so later downloads by any
teammate are compared with it.
"""
import argparse
import csv
import hashlib
import json
import sys
from pathlib import Path

import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[1]
EXPECTED_SNAPSHOT = '2026-10-12T21:01:01.783976+00:00'
VOLUME_COLUMNS = {t: f'{t}_rows' for t in ['versions', 'annotations', 'dependencies', 'advisories', 'repos']}
STUDY_RELEASES = json.loads((ROOT/'conf/study.json').read_text())['study_releases']
REFERENCE = ROOT/'checks/expected_counts.json'


def sha256(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def expected_counts(releases, volume_path, reference_path):
    with volume_path.open(encoding='utf-8-sig', newline='') as f:
        volume = next(csv.DictReader(f))
    expected = {t: int(volume[c]) for t, c in VOLUME_COLUMNS.items()}
    if releases != STUDY_RELEASES:
        reference = json.loads(reference_path.read_text()) if reference_path.exists() else {}
        expected['dependencies'] = reference.get(str(releases), {}).get('dependencies')
    return expected


def verify(run_dir, volume_path=ROOT/'results/volume.csv', reference_path=REFERENCE):
    """Return (problems, counted rows per table)."""
    problems, counted = [], {}
    manifest = json.loads((run_dir/'manifest.json').read_text())
    releases = manifest.get('releases', STUDY_RELEASES)
    if manifest['snapshot'] != EXPECTED_SNAPSHOT:
        problems.append(f"snapshot {manifest['snapshot']} differs from the study snapshot {EXPECTED_SNAPSHOT}")
    expected = expected_counts(releases, volume_path, reference_path)
    print(f'{releases} release(s) per package in dependencies')
    for table in VOLUME_COLUMNS:
        entry = manifest['tables'].get(table)
        if entry is None:
            problems.append(f'{table}: not downloaded')
            continue
        rows = 0
        for item in entry['files']:
            path = run_dir/table/item['file']
            if not path.exists():
                problems.append(f'{table}: missing {item["file"]}')
                continue
            n = pq.ParquetFile(path).metadata.num_rows
            rows += n
            if n != item['rows'] or sha256(path) != item['sha256']:
                problems.append(f'{table}: {item["file"]} does not match the manifest')
        extra = {p.name for p in (run_dir/table).glob('*.parquet')} - {i['file'] for i in entry['files']}
        if extra:
            problems.append(f'{table}: unexpected files {sorted(extra)}')
        counted[table] = rows
        want = expected[table]
        if want is None:
            status = 'NO REFERENCE'
        elif rows == want:
            status = 'OK'
        else:
            status = 'MISMATCH'
            problems.append(f'{table}: {rows:,} rows, reference {want:,}')
        shown = f'{want:>13,}' if want is not None else f'{"-":>13}'
        print(f'{table:<13}{rows:>13,} rows  expected {shown}  {status}')
    return problems, counted, releases, expected


def record(releases, counted, reference_path=REFERENCE):
    reference = json.loads(reference_path.read_text()) if reference_path.exists() else {}
    reference[str(releases)] = dict(snapshot=EXPECTED_SNAPSHOT, dependencies=counted['dependencies'])
    reference_path.write_text(json.dumps(reference, indent=2) + '\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('run_dir', type=Path)
    parser.add_argument('--record', action='store_true', help='store the dependencies count as the reference')
    args = parser.parse_args()
    problems, counted, releases, expected = verify(args.run_dir)
    for issue in problems:
        print('PROBLEM:', issue)
    if args.record:
        if problems:
            sys.exit('Not recording: fix the problems above first.')
        if releases == STUDY_RELEASES:
            sys.exit(f'Not recording: {releases} releases is already covered by results/volume.csv.')
        record(releases, counted)
        expected['dependencies'] = counted['dependencies']
        print(f'Recorded {counted["dependencies"]:,} dependency rows for {releases} releases in {REFERENCE.relative_to(ROOT)}.')
    unchecked = [t for t, n in expected.items() if n is None]
    if problems:
        print(f'{len(problems)} problem(s) found.')
        sys.exit(1)
    print('Download verified.' if not unchecked else f'Verified except {", ".join(unchecked)}: no reference count yet (use --record once).')


if __name__ == '__main__':
    main()
