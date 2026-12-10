"""Run the extended analyses (analysis/extended.py) on a five-release download.

  python analysis/run_extended.py data/raw/2026-10-12 --driver-memory 16g

Writes one CSV per table and runtime.json into results/extended/ (or --output), replacing files
of the same name. Check the tables against the study with checks/check_extended.py.
"""
import argparse
import json
import time
from pathlib import Path

from pyspark.sql import SparkSession

from extended import extended_results
from pipeline import load_inputs
from run_spark import write_csv

ROOT = Path(__file__).resolve().parents[1]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('raw', help='extract.py output folder, e.g. data/raw/2026-10-12')
    ap.add_argument('--output', type=Path, default=ROOT/'results/extended', help='folder for the CSVs (default: results/extended)')
    ap.add_argument('--driver-memory', help='Spark driver memory such as 16g, when started with python rather than spark-submit')
    a = ap.parse_args()
    cfg = json.loads((ROOT/'conf/study.json').read_text())
    releases = cfg['download_releases']
    manifest = Path(a.raw)/'manifest.json'
    if manifest.exists() and json.loads(manifest.read_text())['releases'] < releases:
        ap.error(f'{a.raw} has fewer than {releases} releases per package; download with extract.py --releases {releases}')
    a.output.mkdir(parents=True, exist_ok=True)
    builder = (SparkSession.builder.appName('PyPI exposure, extended analyses')
               .config('spark.sql.session.timeZone', 'UTC'))
    if a.driver_memory:
        builder = builder.config('spark.driver.memory', a.driver_memory)
    spark = builder.getOrCreate()
    start = time.perf_counter()
    try:
        def progress(iteration, change):
            print(f'PageRank iteration {iteration}: total change {change:.3e}', flush=True)

        outputs = extended_results(spark, load_inputs(spark, a.raw, releases), cfg, progress)
        prepared = round(time.perf_counter() - start, 2)
        print(f'{"(pagerank etc.)":<20}{prepared:>8.1f}s', flush=True)
        seconds = {}
        for name, df in outputs.items():
            t = time.perf_counter()
            write_csv(df, a.output/f'{name}.csv')
            seconds[name] = round(time.perf_counter() - t, 2)
            print(f'{name:<20}{seconds[name]:>8.1f}s', flush=True)
        runtime = dict(spark=spark.version, cores=spark.sparkContext.defaultParallelism, releases=releases,
                       seconds=round(time.perf_counter() - start, 2), before_writing=prepared, outputs=seconds)
        (a.output/'runtime.json').write_text(json.dumps(runtime, indent=2) + '\n')
        print(json.dumps({k: runtime[k] for k in ['spark', 'cores', 'seconds']}))
    finally:
        spark.stop()


if __name__ == '__main__':
    main()
