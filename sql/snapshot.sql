SELECT DISTINCT Time AS snapshot_at
FROM `bigquery-public-data.deps_dev_v1.Snapshots`
WHERE DATE(Time)=@day
