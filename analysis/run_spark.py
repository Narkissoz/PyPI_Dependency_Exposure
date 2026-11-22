"""Optional full-cohort replay from the five normalized Parquet exports."""
import argparse,csv,json,time
from pathlib import Path
from pyspark.sql import SparkSession
from aliases import canonicalize
ROOT=Path(__file__).resolve().parents[1]
def main():
    ap=argparse.ArgumentParser();ap.add_argument("raw",help="fresh extract.py output prefix");ap.add_argument("output",type=Path);a=ap.parse_args()
    a.output.mkdir(parents=True,exist_ok=False)
    cfg=json.loads((ROOT/"conf/study.json").read_text())
    spark=SparkSession.builder.appName("PyPI historical exposure").getOrCreate()
    start=time.perf_counter()
    try:
        for n in ["versions","dependencies","annotations","advisories","repos"]:
            spark.read.parquet(a.raw.rstrip("/")+"/"+n).createOrReplaceTempView(n)
        records=spark.table("advisories").select("source","id","aliases","cvss").collect()
        spark.createDataFrame(canonicalize(records),"source string,id string,canonical string,score double").createOrReplaceTempView("alias_map")
        def score(weights):
            return " + ".join(f"{v}*{col}" for v,col in zip(weights,["scale_degree","exposed","scale_severity","deprecated"]))
        views=json.loads((ROOT/"analysis/views.json").read_text())
        for n,query in views.items():
            query=query.replace("@N",str(cfg["review_candidates"])).replace("@BASE",score(cfg["score_weights"]["base"])).replace("@ALT",score(cfg["score_weights"]["sensitivity"]))
            df=spark.sql(query)
            if n in {"roots","links","coverage","tags","hits","flags","pairs","degrees_ranked","review"}:df=df.persist()
            df.createOrReplaceTempView(n)
        for n,q in json.loads((ROOT/"analysis/outputs.json").read_text()).items():
            result=spark.sql(q)
            with (a.output/(n+".csv")).open("w",newline="",encoding="utf-8") as f:
                w=csv.writer(f);w.writerow(result.columns);w.writerows(result.toLocalIterator())
        (a.output/"runtime.json").write_text(json.dumps({"spark":spark.version,"seconds":time.perf_counter()-start}))
    finally:spark.stop()
if __name__=="__main__":main()
