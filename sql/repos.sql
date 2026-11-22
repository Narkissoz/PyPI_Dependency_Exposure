WITH mapping AS (
 SELECT DISTINCT Name, Version, ProjectType, ProjectName
 FROM `bigquery-public-data.deps_dev_v1.PackageVersionToProject`
 WHERE System=@system AND SnapshotAt=@snapshot AND ProjectType='GITHUB'
)
SELECT m.Name AS name,m.Version AS version,m.ProjectName AS repo,p.StarsCount AS stars,
 p.ForksCount AS forks,p.OpenIssuesCount AS issues
FROM mapping m LEFT JOIN `bigquery-public-data.deps_dev_v1.Projects` p
 ON p.Type=m.ProjectType AND p.Name=m.ProjectName AND p.SnapshotAt=@snapshot
