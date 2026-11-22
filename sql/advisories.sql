SELECT Source AS source, SourceID AS id, Aliases AS aliases,
  CAST(CVSS3Score AS FLOAT64) AS cvss, Severity AS severity, GitHubSeverity AS gh_severity,
  Disclosed AS disclosed
FROM `bigquery-public-data.deps_dev_v1.Advisories`
WHERE SnapshotAt=@snapshot AND EXISTS (SELECT 1 FROM UNNEST(Packages) p WHERE p.System=@system)
