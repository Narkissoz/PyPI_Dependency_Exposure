"""Replay a real nine-package slice using sets; reconcile aggregate tables independently."""
from pathlib import Path
import csv, json, sys
from collections import defaultdict
from time import perf_counter
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"analysis"))
from aliases import canonicalize
def read(path):
    with path.open(encoding="utf-8-sig",newline="") as f:
        return list(csv.DictReader(f))
def main():
    start=perf_counter()
    g=defaultdict(list)
    for row in read(ROOT/"checks/pilot_export.csv"):
        g[row["kind"]].append(json.loads(row["payload"]))
    alias={(s,i):c for s,i,c,_ in canonicalize(g["catalog"])}
    versions=defaultdict(list)
    meta={}
    for r in g["lookup"]+g["versions"]:
        meta[r["name"],r["version"]]={alias.get((h["Source"],h["SourceID"]),h["Source"]+"/"+h["SourceID"]) for h in r["adv"]}
    for r in g["versions"]:
        if r["stable"] and r["ordinal"] is not None:
            versions[r["name"]].append(r)
    deps=defaultdict(set)
    for r in g["edges"]:
        key=(r["dep"],r["dep_version"])
        assert key in meta
        deps[r["name"],r["version"]].add(key)
    selected={}
    for n,vs in versions.items():
        new,old=sorted(vs,key=lambda x:x["ordinal"],reverse=True)[:2]
        sets=[]
        for v in [new,old]:
            assert v["processed"] and v["error"] is False
            key=n,v["version"]
            sets.append(set().union(meta[key],*(meta[d] for d in deps[key])))
        a,b=sets
        selected[n]=dict(name=n,latest=new["version"],previous=old["version"],latest_count=len(a),previous_count=len(b),added=len(a-b),removed=len(b-a))
    compared=[]
    for e in read(ROOT/"results/q4_examples.csv"):
        if e["name"] in selected:
            s=selected[e["name"]]
            for a,b in [("added","added"),("removed","removed"),("latest_count","n_advisories"),("previous_count","previous_advisories")]:
                assert s[a]==int(e[b]),(e["name"],a)
            compared.append(e["change_class"])
    assert set(compared)=={"introduced","unchanged","mixed","reduced"}
    for r in read(ROOT/"checks/stage1/snapshot_results.csv"):
        s=selected[r["package"]]
        assert (s["latest"],s["previous"])==(r["highest_stable"],r["preceding_stable"])
    q=read(ROOT/"results/q2_exposure.csv")[0]; cells=read(ROOT/"results/q2_overlap.csv")
    assert sum(int(x["roots"]) for x in cells)==int(q["denominator"])
    assert sum(int(x["roots"]) for x in cells if any(int(x[z]) for z in ["self_hit","direct_hit","deep_hit"]))==int(q["any_layer"])
    for f,gname in [("self_hit","root_self"),("direct_hit","direct"),("deep_hit","deep")]:
        assert sum(int(x["roots"])*int(x[f]) for x in cells)==int(q[gname])
    pairs=sum(int(x["pairs"]) for x in read(ROOT/"results/q4_changes.csv"))
    assert pairs==int(read(ROOT/"results/volume.csv")[0]["pairs_rows"])
    assert pairs==sum(int(x["pairs"]) for x in read(ROOT/"results/q4_profiles.csv"))
    assert sum(int(x["advisories"]) for x in read(ROOT/"results/severity.csv"))==len(read(ROOT/"results/q3_reach.csv"))
    out=ROOT/"checks/pilot_pairs.csv"
    with out.open("w",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(next(iter(selected.values()))));w.writeheader();w.writerows(selected[k] for k in sorted(selected))
    audit={"engine":"Python set operations","packages":len(selected),"compared_change_classes":sorted(compared),"matched_version_pairs":3,"lookup_misses":0,"input_rows":{k:len(v) for k,v in g.items()},"seconds":round(perf_counter()-start,3)}
    (ROOT/"checks/validation.json").write_text(json.dumps(audit,indent=2))
    print(audit)
if __name__=="__main__":
    main()
