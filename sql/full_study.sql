-- Fixed snapshot verified against the public Snapshots catalog. GoogleSQL.

ASSERT (SELECT COUNT(*)=1 AND MIN(Time)=TIMESTAMP('2026-10-12 21:01:01.783976+00') FROM `bigquery-public-data.deps_dev_v1.Snapshots` WHERE DATE(Time)='2026-10-12') AS 'Unexpected snapshot';

CREATE TEMP TABLE versions AS
SELECT Name AS name, Version AS version, VersionInfo.Ordinal AS ordinal,
  VersionInfo.IsRelease AS stable, DependenciesProcessed AS processed, DependencyError AS error,
  IF(Deprecated IS NULL OR TRIM(Deprecated)='',0,1) AS deprecated,
  ARRAY_TO_STRING(Licenses, ' | ') AS licenses, UpstreamPublishedAt AS published
FROM `bigquery-public-data.deps_dev_v1.PackageVersions`
WHERE System='PYPI' AND SnapshotAt=TIMESTAMP('2026-10-12 21:01:01.783976+00')
;


CREATE TEMP TABLE annotations AS
SELECT p.Name AS name, p.Version AS version, a.Source AS source, a.SourceID AS id
FROM `bigquery-public-data.deps_dev_v1.PackageVersions` p, UNNEST(p.Advisories) a
WHERE p.System='PYPI' AND p.SnapshotAt=TIMESTAMP('2026-10-12 21:01:01.783976+00')
;


CREATE TEMP TABLE dependencies AS
-- Constrain the expensive relation to the two stable roots per package before export.
WITH roots AS (
 SELECT Name, Version FROM `bigquery-public-data.deps_dev_v1.PackageVersions`
 WHERE System='PYPI' AND SnapshotAt=TIMESTAMP('2026-10-12 21:01:01.783976+00') AND VersionInfo.IsRelease AND VersionInfo.Ordinal IS NOT NULL
 QUALIFY DENSE_RANK() OVER(PARTITION BY Name ORDER BY VersionInfo.Ordinal DESC)<=2
)
SELECT d.Name AS name, d.Version AS version, d.Dependency.System AS dep_system,
  d.Dependency.Name AS dep, d.Dependency.Version AS dep_version, d.MinimumDepth AS depth
FROM `bigquery-public-data.deps_dev_v1.Dependencies` d JOIN roots r USING(Name,Version)
WHERE d.System='PYPI' AND d.SnapshotAt=TIMESTAMP('2026-10-12 21:01:01.783976+00')
;


CREATE TEMP TABLE advisories AS
SELECT Source AS source, SourceID AS id, Aliases AS aliases,
  CAST(CVSS3Score AS FLOAT64) AS cvss, Severity AS severity, GitHubSeverity AS gh_severity,
  Disclosed AS disclosed
FROM `bigquery-public-data.deps_dev_v1.Advisories`
WHERE SnapshotAt=TIMESTAMP('2026-10-12 21:01:01.783976+00') AND EXISTS (SELECT 1 FROM UNNEST(Packages) p WHERE p.System='PYPI')
;


CREATE TEMP TABLE repos AS
WITH mapping AS (
 SELECT DISTINCT Name, Version, ProjectType, ProjectName
 FROM `bigquery-public-data.deps_dev_v1.PackageVersionToProject`
 WHERE System='PYPI' AND SnapshotAt=TIMESTAMP('2026-10-12 21:01:01.783976+00') AND ProjectType='GITHUB'
)
SELECT m.Name AS name,m.Version AS version,m.ProjectName AS repo,p.StarsCount AS stars,
 p.ForksCount AS forks,p.OpenIssuesCount AS issues
FROM mapping m LEFT JOIN `bigquery-public-data.deps_dev_v1.Projects` p
 ON p.Type=m.ProjectType AND p.Name=m.ProjectName AND p.SnapshotAt=TIMESTAMP('2026-10-12 21:01:01.783976+00')
;


CREATE TEMP TABLE tokens AS
SELECT DISTINCT source,id,UPPER(token) AS token FROM advisories,
UNNEST(ARRAY_CONCAT([id],IFNULL(aliases,[]))) token WHERE token IS NOT NULL;

CREATE TEMP TABLE labels AS SELECT DISTINCT token,token AS label FROM tokens;
LOOP
 CREATE OR REPLACE TEMP TABLE next_labels AS
 WITH per_record AS (SELECT source,id,MIN(label) AS label FROM tokens JOIN labels USING(token) GROUP BY source,id)
 SELECT t.token,MIN(g.label) AS label FROM tokens t JOIN per_record g USING(source,id) GROUP BY t.token;
 IF (SELECT COUNT(*)=0 FROM next_labels n JOIN labels l USING(token) WHERE n.label!=l.label) THEN LEAVE; END IF;
 CREATE OR REPLACE TEMP TABLE labels AS SELECT * FROM next_labels;
END LOOP;

CREATE TEMP TABLE alias_map AS
WITH component_names AS (SELECT label,ARRAY_AGG(token ORDER BY CASE WHEN STARTS_WITH(token,'CVE-') THEN 0 WHEN STARTS_WITH(token,'GHSA-') THEN 1 ELSE 2 END, token LIMIT 1)[OFFSET(0)] AS canonical FROM labels GROUP BY label),
share AS (SELECT DISTINCT source,id,label FROM tokens JOIN labels USING(token))
SELECT a.source,a.id,g.canonical,MAX(a.cvss) OVER(PARTITION BY g.canonical) AS score FROM advisories a JOIN share s USING(source,id) JOIN component_names g USING(label);

CREATE TEMP TABLE ranked AS
SELECT v.*, ROW_NUMBER() OVER(PARTITION BY name ORDER BY ordinal DESC, version) AS pos FROM versions v WHERE stable AND ordinal IS NOT NULL;


CREATE TEMP TABLE roots AS
SELECT *, CASE WHEN processed AND error=false THEN 1 ELSE 0 END AS resolved FROM ranked WHERE pos<=2;


CREATE TEMP TABLE links AS
SELECT DISTINCT r.name,r.version,r.pos,d.dep_system,d.dep,d.dep_version,d.depth FROM roots r JOIN dependencies d ON r.name=d.name AND r.version=d.version WHERE r.resolved=1 AND (d.depth IS NULL OR d.depth<>0);


CREATE TEMP TABLE matched AS
SELECT l.*,v.name AS matched_name FROM links l LEFT JOIN versions v ON l.dep_system='PYPI' AND l.dep=v.name AND l.dep_version=v.version;


CREATE TEMP TABLE coverage AS
SELECT r.*, COALESCE(m.dep_count,0) AS dep_count, COALESCE(m.bad,0) AS missing FROM roots r LEFT JOIN (SELECT name,version,COUNT(*) AS dep_count,SUM(CASE WHEN matched_name IS NULL OR depth IS NULL OR depth<1 THEN 1 ELSE 0 END) AS bad FROM matched GROUP BY name,version) m ON r.name=m.name AND r.version=m.version;


CREATE TEMP TABLE eligible AS
SELECT * FROM coverage WHERE resolved=1 AND missing=0;


CREATE TEMP TABLE tags AS
SELECT DISTINCT a.name,a.version,COALESCE(m.canonical,concat(a.source,'/',a.id)) AS advisory,m.score FROM annotations a LEFT JOIN alias_map m ON a.source=m.source AND a.id=m.id;


CREATE TEMP TABLE hits AS
SELECT e.name,e.version,e.pos,'self' AS layer,t.advisory,t.score,e.name AS affected,e.version AS affected_version FROM eligible e JOIN tags t ON t.name=e.name AND t.version=e.version UNION ALL SELECT e.name,e.version,e.pos,CASE WHEN d.depth=1 THEN 'direct' ELSE 'deep' END AS layer,t.advisory,t.score,d.dep,d.dep_version FROM eligible e JOIN links d ON d.name=e.name AND d.version=e.version JOIN tags t ON t.name=d.dep AND t.version=d.dep_version;


CREATE TEMP TABLE flags AS
SELECT e.name,e.version,e.pos,e.dep_count,e.deprecated,MAX(CASE WHEN h.layer='self' THEN 1 ELSE 0 END) AS self_hit, MAX(CASE WHEN h.layer='direct' THEN 1 ELSE 0 END) AS direct_hit,MAX(CASE WHEN h.layer='deep' THEN 1 ELSE 0 END) AS deep_hit,COUNT(DISTINCT h.advisory) AS n_advisories,MAX(h.score) AS max_cvss,COUNT(DISTINCT CASE WHEN h.layer IN ('direct','deep') THEN concat(h.affected,'@',h.affected_version) END) AS n_affected_deps FROM eligible e LEFT JOIN hits h ON h.name=e.name AND h.version=e.version GROUP BY e.name,e.version,e.pos,e.dep_count,e.deprecated;


CREATE TEMP TABLE degrees AS
SELECT dep AS name,COUNT(DISTINCT name) AS dependents FROM links WHERE pos=1 AND depth=1 AND dep_system='PYPI' AND name<>dep GROUP BY dep;


CREATE TEMP TABLE degrees_ranked AS
SELECT *,ROW_NUMBER() OVER(ORDER BY dependents DESC,name) AS degree_rank,COUNT(*) OVER() AS n_targets FROM degrees;


CREATE TEMP TABLE reach AS
SELECT advisory,COUNT(DISTINCT name) AS reached,MAX(score) AS cvss FROM hits WHERE pos=1 AND layer IN ('direct','deep') GROUP BY advisory;


CREATE TEMP TABLE pair_ids AS
SELECT name,advisory,MAX(CASE WHEN pos=1 THEN 1 ELSE 0 END) AS latest,MAX(CASE WHEN pos=2 THEN 1 ELSE 0 END) AS previous FROM hits GROUP BY name,advisory;


CREATE TEMP TABLE changes AS
SELECT name,SUM(CASE WHEN latest>previous THEN 1 ELSE 0 END) AS added,SUM(CASE WHEN previous>latest THEN 1 ELSE 0 END) AS removed FROM pair_ids GROUP BY name;


CREATE TEMP TABLE pairs AS
SELECT a.name,a.version AS latest,b.version AS previous,a.dep_count,b.dep_count AS previous_dep_count,a.n_advisories,b.n_advisories AS previous_advisories,a.n_affected_deps,b.n_affected_deps AS previous_affected_deps,a.max_cvss,b.max_cvss AS previous_max_cvss,COALESCE(c.added,0) AS added,COALESCE(c.removed,0) AS removed,CASE WHEN c.added>0 AND c.removed>0 THEN 'mixed' WHEN c.added>0 THEN 'introduced' WHEN c.removed>0 THEN 'reduced' ELSE 'unchanged' END AS change_class FROM flags a JOIN flags b ON a.name=b.name AND a.pos=1 AND b.pos=2 LEFT JOIN changes c ON c.name=a.name;


CREATE TEMP TABLE repo_stats AS
SELECT name,version,COUNT(DISTINCT repo) AS repo_count,CASE WHEN COUNT(DISTINCT repo)=1 THEN MAX(stars) END AS stars,CASE WHEN COUNT(DISTINCT repo)=1 THEN MAX(forks) END AS forks,CASE WHEN COUNT(DISTINCT repo)=1 THEN MAX(issues) END AS issues FROM repos GROUP BY name,version;


CREATE TEMP TABLE candidate_signals AS
SELECT d.*,e.version,e.n_advisories,e.max_cvss,e.deprecated,s.repo_count,s.stars,s.forks,s.issues FROM degrees_ranked d LEFT JOIN flags e ON d.name=e.name AND e.pos=1 LEFT JOIN repo_stats s ON e.name=s.name AND e.version=s.version WHERE d.degree_rank<=100;


CREATE TEMP TABLE scaled AS
SELECT *,1.0*dependents/MAX(dependents) OVER() AS scale_degree,CASE WHEN n_advisories=0 THEN 0.0 ELSE max_cvss/10.0 END AS scale_severity,CASE WHEN n_advisories>0 THEN 1.0 WHEN n_advisories=0 THEN 0.0 END AS exposed FROM candidate_signals;


CREATE TEMP TABLE review AS
SELECT *,0.5*scale_degree + 0.25*exposed + 0.15*scale_severity + 0.1*deprecated AS review_score,0.35*scale_degree + 0.35*exposed + 0.2*scale_severity + 0.1*deprecated AS alternate_score FROM scaled;


CREATE TEMP TABLE review_ranked AS
SELECT *,RANK() OVER(ORDER BY review_score DESC) AS review_rank,RANK() OVER(ORDER BY alternate_score DESC) AS alternate_rank FROM review WHERE review_score IS NOT NULL;


SELECT 'audit' AS result_table,TO_JSON_STRING(ARRAY(SELECT AS STRUCT * FROM (SELECT pos, COUNT(*) AS selected,SUM(resolved) AS resolved,SUM(CASE WHEN resolved=1 AND missing=0 THEN 1 ELSE 0 END) AS complete,SUM(CASE WHEN resolved=1 AND missing>0 THEN 1 ELSE 0 END) AS incomplete_lookup,SUM(CASE WHEN processed AND error THEN 1 ELSE 0 END) AS failed,SUM(CASE WHEN resolved=1 AND dep_count=0 THEN 1 ELSE 0 END) AS zero_deps,SUM(CASE WHEN processed IS NULL OR error IS NULL THEN 1 ELSE 0 END) AS unknown_status FROM coverage GROUP BY pos ORDER BY pos))) AS records
UNION ALL
SELECT 'inventory' AS result_table,TO_JSON_STRING(ARRAY(SELECT AS STRUCT * FROM (SELECT COUNT(*) AS versions,COUNT(DISTINCT name) AS packages,SUM(CASE WHEN stable THEN 1 ELSE 0 END) AS stable_versions,SUM(CASE WHEN stable IS NULL OR (stable AND ordinal IS NULL) THEN 1 ELSE 0 END) AS missing_selection FROM versions))) AS records
UNION ALL
SELECT 'licenses' AS result_table,TO_JSON_STRING(ARRAY(SELECT AS STRUCT * FROM (SELECT COALESCE(NULLIF(licenses,''),'Missing') AS license_expression,COUNT(*) AS roots FROM roots WHERE pos=1 GROUP BY COALESCE(NULLIF(licenses,''),'Missing') ORDER BY roots DESC,license_expression LIMIT 20))) AS records
UNION ALL
SELECT 'profile' AS result_table,TO_JSON_STRING(ARRAY(SELECT AS STRUCT * FROM (SELECT COUNT(*) AS roots,SUM(deprecated) AS deprecated,SUM(CASE WHEN published IS NULL THEN 1 ELSE 0 END) AS missing_publication_date,MIN(published) AS earliest_publication,MAX(published) AS latest_publication FROM roots WHERE pos=1))) AS records
UNION ALL
SELECT 'advisory_join' AS result_table,TO_JSON_STRING(ARRAY(SELECT AS STRUCT * FROM (SELECT COUNT(*) AS annotation_rows,SUM(CASE WHEN m.canonical IS NULL THEN 1 ELSE 0 END) AS unlinked_rows FROM annotations a LEFT JOIN alias_map m ON a.source=m.source AND a.id=m.id))) AS records
UNION ALL
SELECT 'q1_top' AS result_table,TO_JSON_STRING(ARRAY(SELECT AS STRUCT * FROM (SELECT name,dependents,degree_rank FROM degrees_ranked ORDER BY degree_rank LIMIT 100))) AS records
UNION ALL
SELECT 'q1_concentration' AS result_table,TO_JSON_STRING(ARRAY(SELECT AS STRUCT * FROM (SELECT COUNT(*) AS targets, SUM(dependents) AS edges,SUM(CASE WHEN (degree_rank-1)*100<n_targets THEN 1 ELSE 0 END) AS top_targets,SUM(CASE WHEN (degree_rank-1)*100<n_targets THEN dependents ELSE 0 END) AS top_edges FROM degrees_ranked))) AS records
UNION ALL
SELECT 'q2_exposure' AS result_table,TO_JSON_STRING(ARRAY(SELECT AS STRUCT * FROM (SELECT COUNT(*) AS denominator,SUM(self_hit) AS root_self,SUM(direct_hit) AS direct,SUM(deep_hit) AS deep,SUM(CASE WHEN n_advisories>0 THEN 1 ELSE 0 END) AS any_layer FROM flags WHERE pos=1))) AS records
UNION ALL
SELECT 'q2_overlap' AS result_table,TO_JSON_STRING(ARRAY(SELECT AS STRUCT * FROM (SELECT self_hit,direct_hit,deep_hit,COUNT(*) AS roots FROM flags WHERE pos=1 GROUP BY self_hit,direct_hit,deep_hit ORDER BY self_hit,direct_hit,deep_hit))) AS records
UNION ALL
SELECT 'q3_reach' AS result_table,TO_JSON_STRING(ARRAY(SELECT AS STRUCT * FROM (SELECT * FROM reach ORDER BY reached DESC,advisory))) AS records
UNION ALL
SELECT 'q4_changes' AS result_table,TO_JSON_STRING(ARRAY(SELECT AS STRUCT * FROM (SELECT change_class,COUNT(*) AS pairs FROM pairs GROUP BY change_class ORDER BY change_class))) AS records
UNION ALL
SELECT 'q4_profiles' AS result_table,TO_JSON_STRING(ARRAY(SELECT AS STRUCT * FROM (SELECT CASE WHEN previous_dep_count=0 THEN '0' WHEN previous_dep_count<=5 THEN '1-5' WHEN previous_dep_count<=20 THEN '6-20' ELSE '21+' END AS previous_dependencies,change_class,COUNT(*) AS pairs FROM pairs GROUP BY CASE WHEN previous_dep_count=0 THEN '0' WHEN previous_dep_count<=5 THEN '1-5' WHEN previous_dep_count<=20 THEN '6-20' ELSE '21+' END,change_class))) AS records
UNION ALL
SELECT 'q4_examples' AS result_table,TO_JSON_STRING(ARRAY(SELECT AS STRUCT * FROM (SELECT * FROM (SELECT p.*,ROW_NUMBER() OVER(PARTITION BY change_class ORDER BY CASE WHEN previous_advisories+n_advisories>0 THEN 0 ELSE 1 END,name) AS example_index FROM pairs p) t WHERE example_index<=3 ORDER BY change_class,example_index))) AS records
UNION ALL
SELECT 'q5_candidates' AS result_table,TO_JSON_STRING(ARRAY(SELECT AS STRUCT * FROM (SELECT c.*,r.review_rank,r.alternate_rank FROM review c LEFT JOIN review_ranked r ON c.name=r.name ORDER BY CASE WHEN r.review_rank IS NULL THEN 1 ELSE 0 END,r.review_rank,c.name))) AS records
UNION ALL
SELECT 'key_checks' AS result_table,TO_JSON_STRING(ARRAY(SELECT AS STRUCT * FROM (SELECT (SELECT COUNT(*) FROM (SELECT name,version FROM versions GROUP BY name,version HAVING COUNT(*)>1)) AS duplicate_version_keys, (SELECT COUNT(*) FROM (SELECT name,ordinal FROM ranked WHERE pos<=2 GROUP BY name,ordinal HAVING COUNT(*)>1)) AS tied_top_ordinals,(SELECT COUNT(*) FROM matched WHERE matched_name IS NULL) AS unmatched_links,(SELECT COUNT(*) FROM links) AS observed_links,(SELECT COUNT(*) FROM tags) AS version_advisory_pairs))) AS records
UNION ALL
SELECT 'controls' AS result_table,TO_JSON_STRING(ARRAY(SELECT AS STRUCT * FROM (SELECT name,version,pos,processed,error FROM roots WHERE name IN ('toml','defusedxml','pytz-deprecation-shim') ORDER BY name,pos))) AS records
UNION ALL
SELECT 'severity' AS result_table,TO_JSON_STRING(ARRAY(SELECT AS STRUCT * FROM (SELECT CASE WHEN cvss IS NULL THEN 'Missing' WHEN cvss>=9 THEN 'Critical' WHEN cvss>=7 THEN 'High' WHEN cvss>=4 THEN 'Medium' WHEN cvss>0 THEN 'Low' ELSE 'None' END AS severity, COUNT(*) AS advisories,AVG(reached) AS mean_reach FROM reach GROUP BY severity))) AS records
UNION ALL
SELECT 'volume' AS result_table,TO_JSON_STRING(ARRAY(SELECT AS STRUCT * FROM (SELECT (SELECT COUNT(*) FROM versions) AS versions_rows, (SELECT COUNT(*) FROM dependencies) AS dependencies_rows, (SELECT COUNT(*) FROM annotations) AS annotations_rows, (SELECT COUNT(*) FROM advisories) AS advisories_rows, (SELECT COUNT(*) FROM repos) AS repos_rows, (SELECT COUNT(*) FROM roots) AS roots_rows, (SELECT COUNT(*) FROM hits) AS hits_rows, (SELECT COUNT(*) FROM pairs) AS pairs_rows))) AS records
ORDER BY result_table;