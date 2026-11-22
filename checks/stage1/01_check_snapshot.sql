-- Stage 1: compare three independent registry controls with the fixed snapshot.
-- Paste the entire statement into BigQuery Studio (GoogleSQL) and run it.
-- Read only. Produces three rows, including missing packages. No export required.
WITH snapshot_check AS (
  SELECT COUNT(DISTINCT Time) AS snapshot_count,
         IF(COUNT(DISTINCT Time) = 1, MIN(Time), NULL) AS snapshot_at
  FROM `bigquery-public-data.deps_dev_v1.Snapshots`
  WHERE Time >= TIMESTAMP('2026-10-12') AND Time < TIMESTAMP('2026-10-13')
),
controls AS (
  SELECT 'defusedxml' AS name, '0.7.1' AS expected_highest, '0.7.0' AS expected_preceding
  UNION ALL SELECT 'pytz-deprecation-shim', '0.1.0.post0', '0.1.0'
  UNION ALL SELECT 'toml', '0.10.2', '0.10.1'
),
inventory AS (
  SELECT p.Name AS name, p.Version AS version,
         p.VersionInfo.IsRelease AS is_release,
         p.VersionInfo.Ordinal AS ordinal
  FROM `bigquery-public-data.deps_dev_v1.PackageVersions` AS p
  CROSS JOIN snapshot_check AS s
  WHERE p.SnapshotAt >= TIMESTAMP('2026-10-12') AND p.SnapshotAt < TIMESTAMP('2026-10-13')
    AND p.SnapshotAt = s.snapshot_at AND p.System = 'PYPI'
    AND p.Name IN ('defusedxml', 'pytz-deprecation-shim', 'toml')
),
quality AS (
  SELECT name, COUNT(*) AS inventory_rows,
         COUNT(*) - COUNT(DISTINCT version) AS duplicate_version_rows,
         COUNTIF(is_release IS NULL OR (is_release AND ordinal IS NULL)) AS missing_selection_fields,
         COUNT(DISTINCT IF(is_release, version, NULL)) AS stable_versions
  FROM inventory
  GROUP BY name
),
ranked AS (
  SELECT name, version,
         ROW_NUMBER() OVER (PARTITION BY name ORDER BY ordinal DESC, version) AS position,
         COUNT(*) OVER (PARTITION BY name, ordinal) AS rows_at_ordinal
  FROM inventory
  WHERE is_release AND ordinal IS NOT NULL
),
pairs AS (
  SELECT name, MAX(IF(position = 1, version, NULL)) AS highest_stable,
         MAX(IF(position = 2, version, NULL)) AS preceding_stable,
         LOGICAL_OR(rows_at_ordinal > 1) AS tied_selected_ordinal
  FROM ranked
  WHERE position <= 2
  GROUP BY name
)
SELECT s.snapshot_count, s.snapshot_at, c.name AS package,
       COALESCE(q.inventory_rows, 0) AS inventory_rows,
       q.stable_versions, q.duplicate_version_rows, q.missing_selection_fields,
       p.tied_selected_ordinal, c.expected_highest, p.highest_stable,
       c.expected_preceding, p.preceding_stable,
       CASE
         WHEN s.snapshot_count = 0 THEN 'SNAPSHOT_MISSING'
         WHEN s.snapshot_count > 1 THEN 'MULTIPLE_SNAPSHOTS_ON_DATE'
         WHEN q.inventory_rows IS NULL THEN 'PACKAGE_MISSING'
         WHEN q.duplicate_version_rows > 0 THEN 'DUPLICATE_VERSION_KEY'
         WHEN q.missing_selection_fields > 0 THEN 'MISSING_SELECTION_FIELDS'
         WHEN p.tied_selected_ordinal THEN 'AMBIGUOUS_ORDINAL'
         WHEN q.stable_versions = 0 THEN 'NO_STABLE_VERSION'
         WHEN p.highest_stable = c.expected_highest
           AND p.preceding_stable = c.expected_preceding THEN 'MATCH'
         ELSE 'CHECK_VERSION_PAIR'
       END AS check_status
FROM controls AS c
CROSS JOIN snapshot_check AS s
LEFT JOIN quality AS q ON q.name = c.name
LEFT JOIN pairs AS p ON p.name = c.name
ORDER BY c.name;
