-- Constrain the expensive relation to the @releases highest stable roots per package before export.
-- The full study uses 2 (study_releases); local downloads use download_releases.
WITH roots AS (
 SELECT Name, Version FROM `bigquery-public-data.deps_dev_v1.PackageVersions`
 WHERE System=@system AND SnapshotAt=@snapshot AND VersionInfo.IsRelease AND VersionInfo.Ordinal IS NOT NULL
 QUALIFY DENSE_RANK() OVER(PARTITION BY Name ORDER BY VersionInfo.Ordinal DESC)<=@releases
)
SELECT d.Name AS name, d.Version AS version, d.Dependency.System AS dep_system,
  d.Dependency.Name AS dep, d.Dependency.Version AS dep_version, d.MinimumDepth AS depth
FROM `bigquery-public-data.deps_dev_v1.Dependencies` d JOIN roots r USING(Name,Version)
WHERE d.System=@system AND d.SnapshotAt=@snapshot
