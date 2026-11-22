-- Actual snapshot rows for an independent Spark replay on nine named packages.
WITH inventory AS (
 SELECT Name AS name,Version AS version,VersionInfo.IsRelease AS stable,VersionInfo.Ordinal AS ordinal,
 DependenciesProcessed AS processed,DependencyError AS error,Advisories AS adv
 FROM `bigquery-public-data.deps_dev_v1.PackageVersions`
 WHERE System='PYPI' AND SnapshotAt=TIMESTAMP('2026-10-12 21:01:01.783976+00')
), chosen AS (
 SELECT * FROM inventory WHERE name IN ('toml','defusedxml','pytz-deprecation-shim','0lever-utils','2keys','a2a-acl','3deecelltracker','requests','numpy')
), roots AS (
 SELECT * FROM chosen WHERE stable AND ordinal IS NOT NULL
 QUALIFY ROW_NUMBER() OVER(PARTITION BY name ORDER BY ordinal DESC,version)<=2
), edges AS (
 SELECT d.Name AS name,d.Version AS version,d.Dependency.Name AS dep,d.Dependency.Version AS dep_version,d.MinimumDepth AS depth
 FROM `bigquery-public-data.deps_dev_v1.Dependencies` d JOIN roots r ON d.Name=r.name AND d.Version=r.version
 WHERE d.System='PYPI' AND d.Dependency.System='PYPI' AND d.SnapshotAt=TIMESTAMP('2026-10-12 21:01:01.783976+00') AND d.MinimumDepth>0
), referenced_versions AS (
 SELECT DISTINCT v.name,v.version,v.adv FROM inventory v JOIN (SELECT DISTINCT dep,dep_version FROM edges) e ON e.dep=v.name AND e.dep_version=v.version
), catalog AS (
 SELECT Source AS source,SourceID AS id, Aliases AS aliases,CAST(CVSS3Score AS FLOAT64) AS cvss
 FROM `bigquery-public-data.deps_dev_v1.Advisories`
 WHERE SnapshotAt=TIMESTAMP('2026-10-12 21:01:01.783976+00') AND EXISTS(SELECT 1 FROM UNNEST(Packages) p WHERE p.System='PYPI')
)
SELECT 'versions' AS kind,TO_JSON_STRING(t) AS payload FROM chosen t
UNION ALL SELECT 'edges',TO_JSON_STRING(t) FROM edges t
UNION ALL SELECT 'lookup',TO_JSON_STRING(t) FROM referenced_versions t
UNION ALL SELECT 'catalog',TO_JSON_STRING(t) FROM catalog t
