"""Estimate or export the historical analysis inputs into a fresh GCS prefix."""
import argparse
import json
from datetime import date, datetime, timezone
from pathlib import Path
from google.cloud import bigquery, storage

ROOT = Path(__file__).resolve().parent
cfg = json.loads((ROOT/'conf/study.json').read_text())
parser = argparse.ArgumentParser()
parser.add_argument('--write-to', metavar='gs://BUCKET/FRESH_PREFIX', help='omit for dry runs')
args = parser.parse_args()
bq = bigquery.Client(project=cfg['project'], location=cfg['location'])
limit = cfg['per_query_max_bytes']
def sql(name):
    return (ROOT/'sql'/f'{name}.sql').read_text()
def settings(params, dry=False):
    return bigquery.QueryJobConfig(query_parameters=params,dry_run=dry,
            maximum_bytes_billed=limit,use_query_cache=False)
day = bigquery.ScalarQueryParameter('day','DATE',date.fromisoformat(cfg['snapshot_day']))
bq.query(sql('snapshot'), job_config=settings([day], True))
available = list(bq.query(sql('snapshot'), job_config=settings([day])).result())
if len(available) != 1:
    raise RuntimeError(f'Expected one snapshot on configured date, found {len(available)}.')
stamp = available[0].snapshot_at
base_params = [bigquery.ScalarQueryParameter('snapshot','TIMESTAMP',stamp),
               bigquery.ScalarQueryParameter('system','STRING',cfg['system'])]
tables = ['versions','annotations','dependencies','advisories','repos']
audit = dict(snapshot=stamp.isoformat(), project=cfg['project'], tables={})
for table in tables:
    job = bq.query(sql(table), job_config=settings(base_params,True))
    size = job.total_bytes_processed
    print(table, 'estimated bytes', size)
    if size is None or size > limit:
        raise RuntimeError(f'Estimate outside configured budget for {table}')
    audit['tables'][table] = dict(estimated_bytes=size)
if args.write_to:
    import re
    dest = args.write_to.rstrip('/')
    if not re.fullmatch(r'gs://[a-z0-9.-]+/[A-Za-z0-9_/-]+',dest):
        raise ValueError('Expected a bucket and a fresh prefix.')
    bucket_name, prefix = dest[5:].split('/',1)
    gcs = storage.Client(project=cfg['project'])
    if next(iter(gcs.list_blobs(bucket_name,prefix=prefix+'/',max_results=1)),None):
        raise FileExistsError('Destination contains objects. Supply a fresh run prefix.')
    for table in tables:
        uri = f'{dest}/{table}/part-*.parquet'
        statement = f"EXPORT DATA OPTIONS(uri='{uri}',format='PARQUET',overwrite=false) AS "+sql(table)
        job = bq.query(statement,job_config=settings(base_params))
        job.result()
        objects = list(gcs.list_blobs(bucket_name,prefix=f'{prefix}/{table}/'))
        audit['tables'][table].update(job_id=job.job_id,bytes_billed=job.total_bytes_billed,
                parquet_bytes=sum(o.size for o in objects),shards=len(objects),
                seconds=(job.ended-job.started).total_seconds())
    audit['completed_utc'] = datetime.now(timezone.utc).isoformat()
    gcs.bucket(bucket_name).blob(prefix+'/run.json').upload_from_string(
        json.dumps(audit,indent=2),content_type='application/json',if_generation_match=0)
print(json.dumps(audit,indent=2))
