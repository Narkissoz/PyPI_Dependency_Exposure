"""Independent Spark SQL replay of a frozen, deliberately chosen nine-package cohort."""
import csv
import json
import sys
import time
from collections import defaultdict
from pathlib import Path
from pyspark.sql import SparkSession
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "analysis"))
from aliases import canonicalize

def literal(value):
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)):
        return str(value)
    return "'" + str(value).replace("\\", "\\\\").replace("'", "\\'") + "'"

def register(spark, name, fields, rows):
    tuples = ",\n".join("(" + ",".join(map(literal,row)) + ")" for row in rows)
    spark.sql(f"SELECT * FROM VALUES {tuples} AS t({','.join(fields)})").createOrReplaceTempView(name)

def main():
    started=time.perf_counter()
    groups=defaultdict(list)
    with (ROOT/"checks"/"pilot_export.csv").open(encoding="utf-8-sig",newline="") as f:
        for row in csv.DictReader(f):
            groups[row["kind"]].append(json.loads(row["payload"]))
    index={(s,i):key for s,i,key,_ in canonicalize(groups["catalog"])}
    tags=set()
    for row in groups["lookup"]+groups["versions"]:
        for adv in row["adv"]:
            src,aid=adv["Source"],adv["SourceID"]
            tags.add((row["name"],row["version"],index.get((src,aid),f"{src}/{aid}")))
    inventory={(r["name"],r["version"]) for r in groups["lookup"]+groups["versions"]}
    for e in groups["edges"]:
        assert (e["dep"],e["dep_version"]) in inventory
    spark=SparkSession.builder.master("local[2]").appName("PyPI fixed-snapshot replay").config("spark.ui.enabled","false").config("spark.sql.shuffle.partitions","4").getOrCreate()
    try:
        keys=["name","version","stable","ordinal","processed","error"]
        register(spark,"v",keys,([r[k] for k in keys] for r in groups["versions"]))
        keys=["name","version","dep","dep_version","depth"]
        register(spark,"d",keys,([r[k] for k in keys] for r in groups["edges"]))
        register(spark,"a",["name","version","advisory"],sorted(tags))
        results=spark.sql("""
        WITH ranked AS (
         SELECT v.*,row_number() OVER(PARTITION BY name ORDER BY ordinal DESC,version) pos
         FROM v WHERE stable AND ordinal IS NOT NULL
        ), roots AS (SELECT * FROM ranked WHERE pos<=2 AND processed AND NOT error),
        hits AS (
         SELECT r.name,r.version,a.advisory FROM roots r JOIN a USING(name,version)
         UNION ALL
         SELECT r.name,r.version,a.advisory FROM roots r JOIN d USING(name,version)
          JOIN a ON d.dep=a.name AND d.dep_version=a.version
        ), summary AS (
         SELECT r.name,r.version,r.pos,collect_set(h.advisory) AS ids
         FROM roots r LEFT JOIN hits h USING(name,version) GROUP BY r.name,r.version,r.pos
        )
        SELECT x.name,x.version AS latest,y.version AS previous,
          size(x.ids) AS latest_count,size(y.ids) AS previous_count,
          size(array_except(x.ids,y.ids)) AS added,size(array_except(y.ids,x.ids)) AS removed
        FROM summary x JOIN summary y ON x.name=y.name AND x.pos=1 AND y.pos=2 ORDER BY x.name
        """).collect()
        rows=[x.asDict() for x in results]
        actual={r["name"]:r for r in rows}
        assert len(rows)==9
        case_names={"0lever-utils","2keys","a2a-acl","3deecelltracker"}
        examples=list(csv.DictReader((ROOT/"results"/"q4_examples.csv").open()))
        for row in (e for e in examples if e["name"] in case_names):
            computed=actual[row["name"]]
            for dst,src in [("added","added"),("removed","removed"),("latest_count","n_advisories"),("previous_count","previous_advisories")]:
                assert computed[dst]==int(row[src]),(row["name"],dst,computed[dst],row[src])
        for row in csv.DictReader((ROOT/"checks"/"stage1"/"snapshot_results.csv").open()):
            assert (actual[row["package"]]["latest"],actual[row["package"]]["previous"])==(row["highest_stable"],row["preceding_stable"])
        with (ROOT/"checks"/"spark_pairs.csv").open("w",newline="") as f:
            w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
        audit={"spark_version":spark.version,"roots_with_pairs":len(rows),"matched_q4_examples":len(case_names),
            "matched_registry_pairs":3,"seconds":round(time.perf_counter()-started,2),
            "input_rows":{k:len(v) for k,v in groups.items()},"unmatched_dependency_keys":0}
        (ROOT/"checks"/"spark_validation.json").write_text(json.dumps(audit,indent=2))
        print(json.dumps(audit))
    finally:
        spark.stop()
if __name__=="__main__":
    main()
