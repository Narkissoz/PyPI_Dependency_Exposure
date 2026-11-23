"""Compare the CSVs of a run_spark.py run with the BigQuery results in results/.

  python checks/compare_results.py OUTPUT_DIR
  python checks/compare_results.py OUTPUT_DIR --expected OTHER_OUTPUT_DIR

Every table named in analysis/outputs.json must have the same columns and the same rows in
both folders. Row order is ignored. Numbers are compared with a relative tolerance (BigQuery
and Spark may sum floating-point values in a different order), timestamps as instants and
booleans regardless of case. Exits with status 1 on any difference.
"""
import argparse
import csv
import json
import math
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TIMESTAMP = re.compile(r'\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}')


def value(cell):
    """Typed form of a CSV cell: None, bool, float, aware datetime or the original string."""
    if cell == '':
        return None
    if cell.lower() in ('true', 'false'):
        return cell.lower() == 'true'
    try:
        return float(cell)
    except ValueError:
        pass
    if TIMESTAMP.match(cell):
        stamp = datetime.fromisoformat(cell.replace('Z', '+00:00'))
        return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)
    return cell


def sort_key(row):
    """Order rows identically in both files despite tiny float differences."""
    key = []
    for cell in row:
        v = value(cell)
        if v is None:
            key.append((0, ''))
        elif isinstance(v, float):
            key.append((1, float(f'{v:.9g}')))
        else:
            key.append((2, str(v)))
    return key


def same(a, b, rel_tol):
    if a == b:
        return True
    x, y = value(a), value(b)
    if isinstance(x, float) and isinstance(y, float):
        return math.isclose(x, y, rel_tol=rel_tol, abs_tol=1e-12)
    return x == y


def read(path):
    with path.open(encoding='utf-8-sig', newline='') as f:
        reader = csv.reader(f)
        header = next(reader)
        return header, sorted(reader, key=sort_key)


def compare(expected_path, actual_path, rel_tol, shown=5):
    """Return a list of difference descriptions for one table (empty if they match)."""
    if not actual_path.exists():
        return [f'{actual_path} is missing']
    header, expected = read(expected_path)
    actual_header, actual = read(actual_path)
    if header != actual_header:
        return [f'columns differ: expected {header}, got {actual_header}']
    if len(expected) != len(actual):
        return [f'{len(expected)} rows expected, got {len(actual)}']
    problems = []
    for e, a in zip(expected, actual):
        diff = [f'{c}: {x!r} vs {y!r}' for c, x, y in zip(header, e, a) if not same(x, y, rel_tol)]
        if diff:
            problems.append('; '.join(diff))
    return problems[:shown] + ([f'... {len(problems) - shown} more rows'] if len(problems) > shown else [])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('actual', type=Path, help='folder written by analysis/run_spark.py')
    ap.add_argument('--expected', type=Path, default=ROOT/'results', help='reference folder (default: results/)')
    ap.add_argument('--rel-tol', type=float, default=1e-9, help='relative tolerance for numbers (default: 1e-9)')
    a = ap.parse_args()
    failed = 0
    for name in json.loads((ROOT/'analysis/outputs.json').read_text()):
        problems = compare(a.expected/f'{name}.csv', a.actual/f'{name}.csv', a.rel_tol)
        failed += bool(problems)
        print(f'{name:<17}{"DIFFERENT" if problems else "same"}')
        for p in problems:
            print('    ' + p)
    print(f'{failed} table(s) differ.' if failed else 'All tables match.')
    sys.exit(1 if failed else 0)


if __name__ == '__main__':
    main()
