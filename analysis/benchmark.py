"""Time the study's Spark run on different numbers of local cores.

  python analysis/benchmark.py data/raw/2026-10-12 --cores 1 2 4 8 16 32 --driver-memory 12g

Each run is a separate run_spark.py process with master local[N], so nothing cached carries over
between runs. Its tables are checked against results/ with checks/compare_results.py and then
deleted. Writes results/benchmark/scaling.csv, one row per engine, core count and repeat, and
results/benchmark/environment.json describing the machine.
"""
import argparse
import csv
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COLUMNS = ['engine', 'cores', 'repeat', 'spark_seconds', 'wall_seconds', 'speedup', 'efficiency', 'tables_match']


def total_memory_gb():
    """Physical memory seen by this process, where /proc/meminfo exists (Linux and WSL)."""
    try:
        line = next(l for l in Path('/proc/meminfo').read_text().splitlines() if l.startswith('MemTotal'))
        return round(int(line.split()[1]) / 1024 ** 2, 1)
    except (OSError, StopIteration):
        return None


def run_once(raw, engine, cores, driver_memory, scratch):
    """One run_spark.py process; returns (Spark seconds, wall seconds, whether all tables match)."""
    if scratch.exists():
        shutil.rmtree(scratch)
    command = [sys.executable, str(ROOT/'analysis/run_spark.py'), str(raw), str(scratch),
               '--engine', engine, '--master', f'local[{cores}]']
    if driver_memory:
        command += ['--driver-memory', driver_memory]
    start = time.perf_counter()
    run = subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    wall = round(time.perf_counter() - start, 2)
    if run.returncode:
        sys.exit(f'run_spark.py failed with {cores} cores:\n' + '\n'.join(run.stderr.splitlines()[-30:]))
    spark_seconds = json.loads((scratch/'runtime.json').read_text())['seconds']
    compared = subprocess.run([sys.executable, str(ROOT/'checks/compare_results.py'), str(scratch)],
                              stdout=subprocess.DEVNULL)
    shutil.rmtree(scratch)
    return spark_seconds, wall, compared.returncode == 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('raw', type=Path, help='extract.py output folder, e.g. data/raw/2026-10-12')
    ap.add_argument('--cores', type=int, nargs='+', default=[1, 2, 4, 8, 16, 32])
    ap.add_argument('--engines', nargs='+', choices=['dataframe', 'sql'], default=['dataframe'])
    ap.add_argument('--repeat', type=int, default=1, help='runs per engine and core count (default: 1)')
    ap.add_argument('--driver-memory', help='Spark driver memory such as 12g')
    ap.add_argument('--output', type=Path, default=ROOT/'results/benchmark')
    a = ap.parse_args()
    a.output.mkdir(parents=True, exist_ok=True)
    scratch = ROOT/'data/benchmark'
    rows = []
    for engine in a.engines:
        for cores in sorted(a.cores):
            for repeat in range(1, a.repeat + 1):
                spark_seconds, wall, match = run_once(a.raw, engine, cores, a.driver_memory, scratch)
                rows.append(dict(engine=engine, cores=cores, repeat=repeat, spark_seconds=spark_seconds,
                                 wall_seconds=wall, tables_match=match))
                print(f'{engine:<10}{cores:>3} cores  run {repeat}  {spark_seconds:>8.1f}s  '
                      f'{"tables match" if match else "TABLES DIFFER"}', flush=True)
    # Speedup and efficiency against the mean time of the fewest cores, per engine.
    for engine in a.engines:
        runs = [r for r in rows if r['engine'] == engine]
        fewest = min(r['cores'] for r in runs)
        base = [r['spark_seconds'] for r in runs if r['cores'] == fewest]
        base = sum(base) / len(base)
        for r in runs:
            r['speedup'] = round(base / r['spark_seconds'], 3)
            r['efficiency'] = round(r['speedup'] * fewest / r['cores'], 3)
    with (a.output/'scaling.csv').open('w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, COLUMNS)
        w.writeheader()
        w.writerows(rows)
    import pyspark
    environment = dict(date=date.today().isoformat(), spark=pyspark.__version__, python=platform.python_version(),
                       platform=platform.platform(), logical_cpus=os.cpu_count(), memory_gb=total_memory_gb(),
                       driver_memory=a.driver_memory, raw=str(a.raw))
    (a.output/'environment.json').write_text(json.dumps(environment, indent=2))
    print(f'Wrote {a.output/"scaling.csv"}')
    sys.exit(0 if all(r['tables_match'] for r in rows) else 1)


if __name__ == '__main__':
    main()
