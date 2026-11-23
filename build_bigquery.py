"""Compile the GoogleSQL cross-check with temporary tables and one result set."""
import json
from pathlib import Path
root=Path(__file__).resolve().parent
views=json.loads((root/'analysis/views.json').read_text())
outputs=json.loads((root/'analysis/outputs.json').read_text())
stamp="TIMESTAMP('2026-10-12 21:01:01.783976+00')"
def temp(name,query):
    return 'CREATE TEMP TABLE '+name+' AS\n'+query+';\n'
study=json.loads((root/'conf/study.json').read_text())
def sql(name):
    return (root/'sql'/f'{name}.sql').read_text().replace('@system',"'PYPI'").replace('@snapshot',stamp).replace('@releases',str(study['study_releases']))
pieces=["-- Fixed snapshot verified against the public Snapshots catalog. GoogleSQL.",
        "ASSERT (SELECT COUNT(*)=1 AND MIN(Time)="+stamp+" FROM `bigquery-public-data.deps_dev_v1.Snapshots` WHERE DATE(Time)='2026-10-12') AS 'Unexpected snapshot';"]
for name in ['versions','annotations','dependencies','advisories','repos']:
    pieces.append(temp(name,sql(name)))
pieces.extend([
"""CREATE TEMP TABLE tokens AS
SELECT DISTINCT source,id,UPPER(token) AS token FROM advisories,
UNNEST(ARRAY_CONCAT([id],IFNULL(aliases,[]))) token WHERE token IS NOT NULL;""",
"""CREATE TEMP TABLE labels AS SELECT DISTINCT token,token AS label FROM tokens;
LOOP
 CREATE OR REPLACE TEMP TABLE next_labels AS
 WITH per_record AS (SELECT source,id,MIN(label) AS label FROM tokens JOIN labels USING(token) GROUP BY source,id)
 SELECT t.token,MIN(g.label) AS label FROM tokens t JOIN per_record g USING(source,id) GROUP BY t.token;
 IF (SELECT COUNT(*)=0 FROM next_labels n JOIN labels l USING(token) WHERE n.label!=l.label) THEN LEAVE; END IF;
 CREATE OR REPLACE TEMP TABLE labels AS SELECT * FROM next_labels;
END LOOP;""",
"""CREATE TEMP TABLE alias_map AS
WITH component_names AS (SELECT label,ARRAY_AGG(token ORDER BY CASE WHEN STARTS_WITH(token,'CVE-') THEN 0 WHEN STARTS_WITH(token,'GHSA-') THEN 1 ELSE 2 END, token LIMIT 1)[OFFSET(0)] AS canonical FROM labels GROUP BY label),
share AS (SELECT DISTINCT source,id,label FROM tokens JOIN labels USING(token))
SELECT a.source,a.id,g.canonical,MAX(a.cvss) OVER(PARTITION BY g.canonical) AS score FROM advisories a JOIN share s USING(source,id) JOIN component_names g USING(label);"""])
cfg=json.loads((root/'conf/study.json').read_text())
def formula(weights):
    return ' + '.join(f'{w}*{col}' for w,col in zip(weights,['scale_degree','exposed','scale_severity','deprecated']))
for name,query in views.items():
    query=query.replace('@N',str(cfg['review_candidates'])).replace('@BASE',formula(cfg['score_weights']['base'])).replace('@ALT',formula(cfg['score_weights']['sensitivity']))
    pieces.append(temp(name,query))
# A row per output table keeps the final download compact. Local presentation sorts rows explicitly.
parts=[f"SELECT '{name}' AS result_table,TO_JSON_STRING(ARRAY(SELECT AS STRUCT * FROM ({query}))) AS records" for name,query in outputs.items()]
pieces.append('\nUNION ALL\n'.join(parts)+'\nORDER BY result_table;')
(root/'sql/full_study.sql').write_text('\n\n'.join(pieces),encoding='utf-8')
