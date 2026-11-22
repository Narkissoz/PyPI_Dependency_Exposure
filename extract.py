"""Estimate, download or export the historical analysis inputs.

  python extract.py                       snapshot lookup and dry-run estimates only
  python extract.py --out data/raw        download the five tables as local Parquet
  python extract.py --write-to gs://B/P   export the five tables into a fresh GCS prefix
"""
import argparse
import hashlib
import json
import os
import re
import shutil
from datetime import date, datetime, timezone
from pathlib import Path

from google.cloud import bigquery

ROOT = Path(__file__).resolve().parent
TABLES = ['versions', 'annotations', 'dependencies', 'advisories', 'repos']
ROWS_PER_FILE = 2_000_000
cfg = json.loads((ROOT/'conf/study.json').read_text())


def sql(name):
    return (ROOT/'sql'/f'{name}.sql').read_text()


def table_params(table, params, releases):
    """Only the dependencies query takes @releases."""
    if table != 'dependencies':
        return params
    return params + [bigquery.ScalarQueryParameter('releases', 'INT64', releases)]


def settings(params, dry=False):
    return bigquery.QueryJobConfig(query_parameters=params, dry_run=dry,
            maximum_bytes_billed=cfg['per_query_max_bytes'], use_query_cache=False)


def sha256(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def write_parquet(batches, folder, rows_per_file=ROWS_PER_FILE):
    """Write Arrow record batches into part-NNNNN.parquet files of about rows_per_file rows."""
    import pyarrow.parquet as pq
    folder.mkdir(parents=True)
    files, writer, in_file = [], None, 0
    try:
        for batch in batches:
            if batch.num_rows == 0:
                continue
            if writer is None or in_file >= rows_per_file:
                if writer:
                    writer.close()
                files.append(folder/f'part-{len(files):05d}.parquet')
                writer = pq.ParquetWriter(files[-1], batch.schema, compression='snappy')
                in_file = 0
            writer.write_batch(batch)
            in_file += batch.num_rows
    finally:
        if writer:
            writer.close()
    out = []
    for f in files:
        meta = pq.ParquetFile(f).metadata
        out.append(dict(file=f.name, rows=meta.num_rows, bytes=f.stat().st_size, sha256=sha256(f)))
    return out


def download(bq, params, stamp, out_root, tables, releases, bqs=None):
    """Run each query and stream its result into out_root/<day>/<table>/. Finished tables are skipped."""
    if bqs is None:
        from google.cloud import bigquery_storage
        bqs = bigquery_storage.BigQueryReadClient()
    run_dir = out_root/cfg['snapshot_day']
    run_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = run_dir/'manifest.json'
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else dict(
        project=cfg['project'], system=cfg['system'], snapshot=stamp.isoformat(), releases=releases, tables={})
    if manifest['snapshot'] != stamp.isoformat():
        raise RuntimeError(f"{run_dir} holds snapshot {manifest['snapshot']}, not {stamp.isoformat()}")
    if manifest['releases'] != releases:
        raise RuntimeError(f"{run_dir} was downloaded with {manifest['releases']} releases per package, not {releases}")
    for table in tables:
        final, partial = run_dir/table, run_dir/f'{table}.partial'
        if table in manifest['tables'] and final.exists():
            print(table, 'already downloaded, skipping')
            continue
        if final.exists():
            raise FileExistsError(f'{final} exists but is not in the manifest; remove it and rerun.')
        shutil.rmtree(partial, ignore_errors=True)
        job = bq.query(sql(table), job_config=settings(table_params(table, params, releases)))
        rows = job.result()
        files = write_parquet(rows.to_arrow_iterable(bqstorage_client=bqs), partial)
        written = sum(f['rows'] for f in files)
        if written != rows.total_rows:
            raise RuntimeError(f'{table}: wrote {written} rows, query returned {rows.total_rows}')
        os.replace(partial, final)
        manifest['tables'][table] = dict(rows=written, files=files, job_id=job.job_id,
                bytes_billed=job.total_bytes_billed, query_sha256=hashlib.sha256(sql(table).encode()).hexdigest(),
                downloaded_utc=datetime.now(timezone.utc).isoformat())
        manifest_path.write_text(json.dumps(manifest, indent=2))
        print(table, f'{written:,} rows in {len(files)} file(s)')
    return manifest


def export_gcs(bq, params, dest, audit, releases):
    """Original path: EXPORT DATA into a fresh gs:// prefix."""
    from google.cloud import storage
    dest = dest.rstrip('/')
    if not re.fullmatch(r'gs://[a-z0-9.-]+/[A-Za-z0-9_/-]+', dest):
        raise ValueError('Expected a bucket and a fresh prefix.')
    bucket_name, prefix = dest[5:].split('/', 1)
    gcs = storage.Client(project=cfg['project'])
    if next(iter(gcs.list_blobs(bucket_name, prefix=prefix+'/', max_results=1)), None):
        raise FileExistsError('Destination contains objects. Supply a fresh run prefix.')
    for table in audit['tables']:
        uri = f'{dest}/{table}/part-*.parquet'
        statement = f"EXPORT DATA OPTIONS(uri='{uri}',format='PARQUET',overwrite=false) AS "+sql(table)
        job = bq.query(statement, job_config=settings(table_params(table, params, releases)))
        job.result()
        objects = list(gcs.list_blobs(bucket_name, prefix=f'{prefix}/{table}/'))
        audit['tables'][table].update(job_id=job.job_id, bytes_billed=job.total_bytes_billed,
                parquet_bytes=sum(o.size for o in objects), shards=len(objects),
                seconds=(job.ended-job.started).total_seconds())
    audit['completed_utc'] = datetime.now(timezone.utc).isoformat()
    gcs.bucket(bucket_name).blob(prefix+'/run.json').upload_from_string(
        json.dumps(audit, indent=2), content_type='application/json', if_generation_match=0)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    target = parser.add_mutually_exclusive_group()
    target.add_argument('--out', type=Path, metavar='DIR', help='download Parquet files under DIR/<snapshot day>/')
    target.add_argument('--write-to', metavar='gs://BUCKET/FRESH_PREFIX', help='export into GCS instead')
    parser.add_argument('--tables', nargs='+', choices=TABLES, default=TABLES, help='subset to download (default: all)')
    parser.add_argument('--releases', type=int, default=cfg['download_releases'],
                        help=f"highest stable releases per package in the dependencies table (default: {cfg['download_releases']}; the full study used {cfg['study_releases']})")
    args = parser.parse_args()
    if args.releases < cfg['study_releases']:
        parser.error(f"--releases must be at least {cfg['study_releases']} to cover the study's paired releases")

    bq = bigquery.Client(project=cfg['project'], location=cfg['location'])
    day = bigquery.ScalarQueryParameter('day', 'DATE', date.fromisoformat(cfg['snapshot_day']))
    available = list(bq.query(sql('snapshot'), job_config=settings([day])).result())
    if len(available) != 1:
        raise RuntimeError(f'Expected one snapshot on configured date, found {len(available)}.')
    stamp = available[0].snapshot_at
    params = [bigquery.ScalarQueryParameter('snapshot', 'TIMESTAMP', stamp),
              bigquery.ScalarQueryParameter('system', 'STRING', cfg['system'])]
    audit = dict(snapshot=stamp.isoformat(), project=cfg['project'], releases=args.releases, tables={})
    for table in args.tables:
        size = bq.query(sql(table), job_config=settings(table_params(table, params, args.releases), True)).total_bytes_processed
        print(table, 'estimated bytes', size)
        if size is None or size > cfg['per_query_max_bytes']:
            raise RuntimeError(f'Estimate outside configured budget for {table}')
        audit['tables'][table] = dict(estimated_bytes=size)
    if args.out:
        download(bq, params, stamp, args.out, args.tables, args.releases)
        print('Done. Check it with: python checks/verify_download.py', args.out/cfg['snapshot_day'])
    elif args.write_to:
        export_gcs(bq, params, args.write_to, audit, args.releases)
        print(json.dumps(audit, indent=2))
    else:
        print(json.dumps(audit, indent=2))


if __name__ == '__main__':
    main()
