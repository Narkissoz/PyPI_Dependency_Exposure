SELECT p.Name AS name, p.Version AS version, a.Source AS source, a.SourceID AS id
FROM `bigquery-public-data.deps_dev_v1.PackageVersions` p, UNNEST(p.Advisories) a
WHERE p.System=@system AND p.SnapshotAt=@snapshot
