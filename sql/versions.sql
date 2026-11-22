SELECT Name AS name, Version AS version, VersionInfo.Ordinal AS ordinal,
  VersionInfo.IsRelease AS stable, DependenciesProcessed AS processed, DependencyError AS error,
  IF(Deprecated IS NULL OR TRIM(Deprecated)='',0,1) AS deprecated,
  ARRAY_TO_STRING(Licenses, ' | ') AS licenses, UpstreamPublishedAt AS published
FROM `bigquery-public-data.deps_dev_v1.PackageVersions`
WHERE System=@system AND SnapshotAt=@snapshot
