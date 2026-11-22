"""Expand the archived result response into namesake CSV tables."""
import csv,json,re
from pathlib import Path
def unpack():
    root=Path(__file__).resolve().parents[1]/"results"
    csv.field_size_limit(10000000)
    with (root/"bigquery_export.csv").open(encoding="utf-8-sig",newline="") as source:
        for row in csv.DictReader(source):
            name=row["result_table"]
            if not re.fullmatch("[a-z0-9_]+",name):raise ValueError(name)
            records=json.loads(row["records"])
            if records:
                with (root/(name+".csv")).open("w",newline="",encoding="utf-8") as f:
                    w=csv.DictWriter(f,fieldnames=list(records[0]));w.writeheader();w.writerows(records)
if __name__=="__main__":unpack()
