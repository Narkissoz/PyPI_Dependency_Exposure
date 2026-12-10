"""Compile the full study into one GoogleSQL script, sql/full_study.sql.

The script (1) asserts the fixed deps.dev snapshot, (2) loads the five input tables with the
queries in sql/, (3) merges advisory aliases into canonical IDs by label propagation, (4) builds
the views of analysis/views.json as temporary tables and (5) returns every table of
analysis/outputs.json as one row of JSON records, which analysis/unpack.py expands into results/.
The Spark engines of analysis/run_spark.py run the same views and outputs.
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SNAPSHOT = "TIMESTAMP('2026-10-12 21:01:01.783976+00')"
INPUTS = ['versions', 'annotations', 'dependencies', 'advisories', 'repos']
SCORE_SIGNALS = ['scale_degree', 'exposed', 'scale_severity', 'deprecated']

SNAPSHOT_CHECK = [
    '-- Fixed snapshot verified against the public Snapshots catalog. GoogleSQL.',
    'ASSERT (SELECT COUNT(*)=1 AND MIN(Time)=' + SNAPSHOT + ' FROM `bigquery-public-data.deps_dev_v1.Snapshots` '
    "WHERE DATE(Time)='2026-10-12') AS 'Unexpected snapshot';",
]

# Alias merging: every identifier starts as its own label; each round, every record takes the
# smallest label among its identifiers and every identifier the smallest label among its records,
# until no label changes. analysis/aliases.py does the same with union-find.
ALIAS_MERGE = [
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
SELECT a.source,a.id,g.canonical,MAX(a.cvss) OVER(PARTITION BY g.canonical) AS score FROM advisories a JOIN share s USING(source,id) JOIN component_names g USING(label);""",
]


def temp_table(name, query):
    return f'CREATE TEMP TABLE {name} AS\n{query};\n'


def input_query(name, cfg):
    """sql/<name>.sql with its query parameters written in as literals."""
    return ((ROOT/'sql'/f'{name}.sql').read_text()
            .replace('@system', "'PYPI'").replace('@snapshot', SNAPSHOT)
            .replace('@releases', str(cfg['study_releases'])))


def score_formula(weights):
    """The review score as SQL, e.g. 0.5*scale_degree + 0.25*exposed + ..."""
    return ' + '.join(f'{w}*{signal}' for w, signal in zip(weights, SCORE_SIGNALS))


def view_query(query, cfg):
    """A view of analysis/views.json with the configured candidate count and score weights."""
    return (query.replace('@N', str(cfg['review_candidates']))
            .replace('@BASE', score_formula(cfg['score_weights']['base']))
            .replace('@ALT', score_formula(cfg['score_weights']['sensitivity'])))


def build():
    cfg = json.loads((ROOT/'conf/study.json').read_text())
    views = json.loads((ROOT/'analysis/views.json').read_text())
    outputs = json.loads((ROOT/'analysis/outputs.json').read_text())
    pieces = list(SNAPSHOT_CHECK)
    pieces += [temp_table(name, input_query(name, cfg)) for name in INPUTS]
    pieces += ALIAS_MERGE
    pieces += [temp_table(name, view_query(query, cfg)) for name, query in views.items()]
    # One row per output table keeps the final download compact; unpack.py restores the tables.
    parts = [f"SELECT '{name}' AS result_table,TO_JSON_STRING(ARRAY(SELECT AS STRUCT * FROM ({query}))) AS records"
             for name, query in outputs.items()]
    pieces.append('\nUNION ALL\n'.join(parts) + '\nORDER BY result_table;')
    (ROOT/'sql/full_study.sql').write_text('\n\n'.join(pieces), encoding='utf-8')


if __name__ == '__main__':
    build()
