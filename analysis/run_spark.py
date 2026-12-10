"""Full-cohort replay from the five normalized Parquet tables written by extract.py.

  spark-submit analysis/run_spark.py data/raw/2026-10-12 OUTPUT_DIR
  python analysis/run_spark.py data/raw/2026-10-12 OUTPUT_DIR --engine sql --driver-memory 16g

--engine dataframe (default) runs analysis/pipeline.py, written with the DataFrame API.
--engine sql runs analysis/views.json and outputs.json, the Spark SQL that build_bigquery.py
also compiles into sql/full_study.sql. Both write one CSV per result table, named and laid
out as in results/, plus runtime.json; compare them with checks/compare_results.py.
"""
import argparse
import csv
import json
import time
from pathlib import Path

from pyspark.sql import SparkSession, functions as F
from pyspark.sql.types import TimestampType

from pipeline import alias_map, load_inputs, results

ROOT = Path(__file__).resolve().parents[1]


def score_formula(weights):
    return ' + '.join(f'{w}*{col}' for w, col in zip(weights, ['scale_degree', 'exposed', 'scale_severity', 'deprecated']))


def sql_engine(spark, tables, cfg):
    for name, df in tables.items():
        df.createOrReplaceTempView(name)
    alias_map(spark, tables['advisories']).createOrReplaceTempView('alias_map')
    for name, query in json.loads((ROOT/'analysis/views.json').read_text()).items():
        query = (query.replace('@N', str(cfg['review_candidates']))
                 .replace('@BASE', score_formula(cfg['score_weights']['base']))
                 .replace('@ALT', score_formula(cfg['score_weights']['sensitivity'])))
        df = spark.sql(query)
        if name in {'roots', 'links', 'coverage', 'tags', 'hits', 'flags', 'pairs', 'degrees_ranked', 'review'}:
            df = df.persist()
        df.createOrReplaceTempView(name)
    return {name: spark.sql(query) for name, query in json.loads((ROOT/'analysis/outputs.json').read_text()).items()}


ENGINES = {'dataframe': results, 'sql': sql_engine}


def write_csv(df, path):
    """Write a result table as CSV; timestamps in UTC as 2026-10-13T02:42:36Z, like the BigQuery export."""
    df = df.select([F.concat(F.regexp_replace(F.col(f.name).cast('string'), ' ', 'T'), F.lit('Z')).alias(f.name)
                    if isinstance(f.dataType, TimestampType) else F.col(f.name) for f in df.schema.fields])
    with path.open('w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(df.columns)
        w.writerows(df.toLocalIterator())


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('raw', help='extract.py output folder, e.g. data/raw/2026-10-12')
    ap.add_argument('output', type=Path, help='new folder for the result CSVs')
    ap.add_argument('--engine', choices=ENGINES, default='dataframe', help='implementation to run (default: dataframe)')
    ap.add_argument('--driver-memory', help='Spark driver memory such as 16g, when started with python rather than spark-submit')
    ap.add_argument('--master', help='Spark master such as local[8], when started with python rather than spark-submit')
    a = ap.parse_args()
    cfg = json.loads((ROOT/'conf/study.json').read_text())
    manifest = Path(a.raw)/'manifest.json'
    if manifest.exists() and json.loads(manifest.read_text())['releases'] < cfg['study_releases']:
        ap.error(f"{a.raw} has fewer than the study's {cfg['study_releases']} releases per package")
    a.output.mkdir(parents=True, exist_ok=False)
    builder = SparkSession.builder.appName(f'PyPI historical exposure ({a.engine})').config('spark.sql.session.timeZone', 'UTC')
    if a.driver_memory:
        builder = builder.config('spark.driver.memory', a.driver_memory)
    if a.master:
        builder = builder.master(a.master)
    spark = builder.getOrCreate()
    start = time.perf_counter()
    try:
        outputs = ENGINES[a.engine](spark, load_inputs(spark, a.raw, cfg['study_releases']), cfg)
        seconds = {}
        for name, df in outputs.items():
            t = time.perf_counter()
            write_csv(df, a.output/f'{name}.csv')
            seconds[name] = round(time.perf_counter() - t, 2)
            print(f'{name:<17}{seconds[name]:>8.1f}s', flush=True)
        runtime = dict(engine=a.engine, spark=spark.version, cores=spark.sparkContext.defaultParallelism,
                       seconds=round(time.perf_counter() - start, 2), outputs=seconds)
        (a.output/'runtime.json').write_text(json.dumps(runtime, indent=2))
        print(json.dumps({k: runtime[k] for k in ['engine', 'spark', 'cores', 'seconds']}))
    finally:
        spark.stop()


if __name__ == '__main__':
    main()
